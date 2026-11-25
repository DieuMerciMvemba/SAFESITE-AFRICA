"""
SafeSite Africa — Pôle IA
Conservation locale et synchronisation (contrat §9) :

  1. chaque objet produit (détection, incident, alerte) est d'abord ÉCRIT sur disque
     dans outbox/pending/<type>/ — rien n'est perdu en cas de coupure ;
  2. puis il est envoyé au backend ; en cas de succès il passe dans outbox/synced/<type>/
     avec synchronization.state = "synced" ;
  3. sans réseau, il reste « pending » et un fil de fond réessaie régulièrement ;
  4. les identifiants ne changent jamais : un renvoi est idempotent (pas de doublon).
"""

from __future__ import annotations

import json
import logging
import queue
import threading
import time
from pathlib import Path
from typing import Dict, List, Optional

from pole_ia.core.contracts import utc_now_iso
from pole_ia.service.backend_client import OFFLINE, REJECTED, SENT, BackendClient

log = logging.getLogger("safesite.delivery")

#: ordre d'envoi : une alerte référence un incident, qui référence une détection
KINDS = ("detections", "incidents", "alerts")
ENDPOINTS = {"detections": "/detections", "incidents": "/incidents", "alerts": "/alerts"}
ID_FIELDS = {"detections": "detection_id", "incidents": "incident_id", "alerts": "alert_id"}


class DeliveryManager:
    def __init__(self, outbox_dir, client: Optional[BackendClient], async_mode: bool = True,
                 retry_interval: float = 15.0):
        self.root = Path(outbox_dir)
        self.client = client
        self.async_mode = async_mode
        self.retry_interval = retry_interval
        self._lock = threading.Lock()
        self._queue: "queue.Queue[Optional[str]]" = queue.Queue()
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self.last_error: Optional[str] = None
        self.backend_online: Optional[bool] = None
        for state in ("pending", "synced", "rejected"):
            for kind in KINDS:
                (self.root / state / kind).mkdir(parents=True, exist_ok=True)

    # ------------------------------------------------------------------ stockage
    def _path(self, state: str, kind: str, object_id: str) -> Path:
        return self.root / state / kind / f"{object_id}.json"

    @staticmethod
    def _write(path: Path, payload: dict) -> None:
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(path)

    def store(self, kind: str, payload: dict) -> Path:
        """Conserve localement un objet (incident mis à jour : on remplace la version en attente)."""
        oid = payload[ID_FIELDS[kind]]
        with self._lock:
            path = self._path("pending", kind, oid)
            self._write(path, payload)
            return path

    def counts(self) -> Dict[str, Dict[str, int]]:
        return {state: {k: len(list((self.root / state / k).glob("*.json"))) for k in KINDS}
                for state in ("pending", "synced", "rejected")}

    def pending(self, kind: str) -> List[Path]:
        return sorted((self.root / "pending" / kind).glob("*.json"), key=lambda p: p.stat().st_mtime)

    # ------------------------------------------------------------------ envoi
    def submit(self, detection: Optional[dict], incidents: List[dict], alerts: List[dict]) -> None:
        if detection is not None:
            self.store("detections", detection)
        for inc in incidents:
            self.store("incidents", inc)
        for al in alerts:
            self.store("alerts", al)
        if self.client is None:
            return
        if self.async_mode:
            self._ensure_thread()
            self._queue.put("flush")
        else:
            self.flush()

    def flush(self) -> Dict[str, int]:
        """Envoie tout ce qui est en attente, dans l'ordre détections → incidents → alertes."""
        result = {"sent": 0, "rejected": 0, "pending": 0}
        if self.client is None:
            return result
        with self._lock:
            for kind in KINDS:
                for path in self.pending(kind):
                    try:
                        payload = json.loads(path.read_text(encoding="utf-8"))
                    except (OSError, ValueError):
                        continue
                    res = self.client.post(ENDPOINTS[kind], payload)
                    if res.outcome == SENT:
                        self.backend_online = True
                        if kind == "incidents":
                            payload["synchronization"] = {"state": "synced", "last_synced_at": utc_now_iso()}
                        self._write(self._path("synced", kind, path.stem), payload)
                        path.unlink(missing_ok=True)
                        result["sent"] += 1
                    elif res.outcome == REJECTED:
                        # Erreur de format : on isole l'objet pour diagnostic au lieu de boucler.
                        payload["_rejection"] = {"status": res.status, "body": res.body, "at": utc_now_iso()}
                        if kind == "incidents":
                            payload["synchronization"] = {"state": "failed", "last_synced_at": None}
                        self._write(self._path("rejected", kind, path.stem), payload)
                        path.unlink(missing_ok=True)
                        result["rejected"] += 1
                        log.error("Objet %s %s refusé par le backend : %s", kind, path.stem, res.body)
                    else:
                        self.backend_online = False
                        self.last_error = res.error
                        result["pending"] = sum(len(self.pending(k)) for k in KINDS)
                        return result          # backend indisponible : on réessaiera plus tard
        return result

    # ------------------------------------------------------------------ fil de fond
    def _ensure_thread(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="safesite-delivery", daemon=True)
        self._thread.start()

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                self._queue.get(timeout=self.retry_interval)
            except queue.Empty:
                pass
            if self._stop.is_set():
                break
            try:
                self.flush()
            except Exception as exc:  # le fil ne doit jamais mourir
                log.exception("Erreur de synchronisation : %s", exc)

    def start(self) -> None:
        if self.client is not None:
            self._ensure_thread()

    def stop(self, timeout: float = 2.0) -> None:
        self._stop.set()
        self._queue.put(None)
        if self._thread:
            self._thread.join(timeout)

    def wait_idle(self, timeout: float = 5.0) -> None:
        """Pour les tests : attend que la file soit vide et qu'un flush ait eu lieu."""
        end = time.time() + timeout
        while time.time() < end and not self._queue.empty():
            time.sleep(0.02)
        with self._lock:
            pass
