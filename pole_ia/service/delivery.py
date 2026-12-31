"""
SafeSite Africa — Pôle IA
Conservation locale et synchronisation (contrat §9) :

  1. chaque objet produit (détection, incident, alerte) est d'abord ÉCRIT sur disque
     dans outbox/pending/<type>/ — rien n'est perdu en cas de coupure ;
  2. puis il est envoyé au backend ; en cas de succès il passe dans outbox/synced/<type>/
     avec synchronization.state = "synced" ;
  3. sans réseau, il reste « pending » et un fil de fond réessaie régulièrement ;
  4. les identifiants ne changent jamais : un renvoi est idempotent (pas de doublon).

Images (contrat §6.3, §7 et §12) : quand l'IA capture elle-même l'image (caméra branchée sur le
service, sans pôle IoT devant), le fichier est d'abord enregistré localement puis envoyé par
POST /images AVANT la détection qui le référence. La ``storage_uri`` renvoyée par le backend
remplace la référence locale dans la détection et l'incident encore en attente. Les JSON ne
contiennent jamais l'image elle-même, seulement ``image_id`` + ``storage_uri``.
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

#: ordre d'envoi : image → détection (réf. image) → incident (réf. détection) → alerte (réf. incident)
KINDS = ("images", "detections", "incidents", "alerts", "sop_events")
ENDPOINTS = {"images": "/images", "detections": "/detections", "incidents": "/incidents", "alerts": "/alerts",
             "sop_events": "/sop/events"}
ID_FIELDS = {"images": "image_id", "detections": "detection_id", "incidents": "incident_id", "alerts": "alert_id",
             "sop_events": "event_id"}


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
        #: canaux physiques annoncés au backend par le battement de cœur
        self.declared_channels: List[str] = []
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
    def submit(self, detection: Optional[dict], incidents: List[dict], alerts: List[dict],
               image: Optional[dict] = None) -> None:
        """``image`` : {image_id, device_id, captured_at, path, mime_type, storage_uri} à envoyer d'abord."""
        if image is not None:
            self.store("images", image)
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

    def submit_sop(self, events: List[dict]) -> None:
        """Événements du moteur de séquence (POST /sop/events)."""
        for event in events:
            self.store("sop_events", event)
        if self.client is None:
            return
        if self.async_mode:
            self._ensure_thread()
            self._queue.put("flush")
        else:
            self.flush()

    def flush(self) -> Dict[str, int]:
        """Envoie tout ce qui est en attente, dans l'ordre détections → incidents → alertes → événements SOP."""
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
                    if kind == "images":
                        res = self._send_image(payload)
                    else:
                        res = self.client.post(ENDPOINTS[kind], payload)
                        if kind == "alerts" and res.outcome == REJECTED and res.status == 400:
                            res = self._retry_alert(payload, res)
                        if kind == "incidents" and res.outcome == REJECTED and res.status == 400:
                            res = self._retry_incident(payload, res)
                    if res.outcome == SENT:
                        self.backend_online = True
                        if kind == "images":
                            remote = (res.body or {}).get("storage_uri") if isinstance(res.body, dict) else None
                            payload["remote_storage_uri"] = remote or payload.get("storage_uri")
                            payload["received_at"] = (res.body or {}).get("received_at") \
                                if isinstance(res.body, dict) else None
                            if remote:
                                self._relink_image(payload["image_id"], remote)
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
                        if kind == "images":
                            # contrat §7.5 : ne pas annoncer au backend une image qu'il n'a pas enregistrée
                            self._relink_image(payload["image_id"], None)
                        self._write(self._path("rejected", kind, path.stem), payload)
                        path.unlink(missing_ok=True)
                        result["rejected"] += 1
                        log.error("Objet %s %s refusé par le backend : %s", kind, path.stem, res.body)
                        if "INVALID_EVIDENCE_REFERENCE" in str(res.body):
                            log.error("Vérifier SAFESITE_SITE_ID : il doit valoir l'identifiant (UUID) "
                                      "du chantier auquel ce Pi est rattaché dans le backend.")
                    elif kind == "sop_events" and res.status in (404, 405):
                        # Backend sans le module SOP : on garde les événements, il n'est pas hors ligne.
                        result["pending"] = sum(len(self.pending(k)) for k in KINDS)
                        return result
                    else:
                        self.backend_online = False
                        self.last_error = res.error
                        result["pending"] = sum(len(self.pending(k)) for k in KINDS)
                        return result          # backend indisponible : on réessaiera plus tard
        return result

    def _retry_incident(self, payload: dict, refused):
        """Le backend reçu refuse ``evidence.storage_uri: null`` (permis par le contrat) :
        l'incident est renvoyé sans ce champ."""
        evidence = payload.get("evidence") or {}
        if evidence.get("storage_uri", "") is not None:
            return refused
        trimmed = {k: v for k, v in evidence.items() if k != "storage_uri"}
        return self.client.post(ENDPOINTS["incidents"], {**payload, "evidence": trimmed})

    def _retry_alert(self, payload: dict, refused):
        """Le backend refuse les canaux qu'il ne sait pas servir (ex. supervisor_notification, ou
        un canal physique que ce Pi n'a pas annoncé). L'alerte est renvoyée avec les autres."""
        channels = payload.get("channels", [])
        accepted = [c for c in channels if c in self.declared_channels] + ["dashboard"]
        if sorted(accepted) == sorted(channels):
            return refused
        res = self.client.post(ENDPOINTS["alerts"], {**payload, "channels": accepted})
        if res.outcome == SENT:
            payload["_sent_channels"] = accepted
        return res

    def _send_image(self, item: dict):
        from pole_ia.service.backend_client import SendResult
        path = Path(item.get("path") or "")
        if not path.is_file():                 # contrat INT-13 : image manquante → erreur enregistrée
            return SendResult(REJECTED, None, {"error": {"code": "IMAGE_MISSING",
                                                         "message": f"Fichier local absent : {path.name}"}})
        fields = {"image_id": item["image_id"], "device_id": item["device_id"], "captured_at": item["captured_at"]}
        return self.client.post_image(ENDPOINTS["images"], fields, path, path.name,
                                      item.get("mime_type", "image/jpeg"))

    def _relink_image(self, image_id: str, storage_uri: Optional[str]) -> None:
        """Remplace la référence d'image dans les détections / incidents encore en attente."""
        for kind, getter in (("detections", lambda d: d.get("image")), ("incidents", lambda d: d.get("evidence"))):
            for path in self.pending(kind):
                try:
                    payload = json.loads(path.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    continue
                ref = getter(payload)
                if ref and ref.get("image_id") == image_id and ref.get("storage_uri") != storage_uri:
                    ref["storage_uri"] = storage_uri
                    self._write(path, payload)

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
