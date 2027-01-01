"""Liaison du Raspberry Pi avec la console « Pi » du Backend.

  * POST /devices/heartbeat          présence, température, file d'attente, canaux disponibles
  * GET  /devices/self/config        caméra activée ou non depuis le Dashboard
  * POST /devices/camera/frames      dernière image annotée (JPEG)
  * GET  /devices/commands/pending   PING, TEST_ALERT, ALERT, SOP_ACTION
  * POST /devices/commands/<id>/ack

Démarre avec le service IA dès que les identifiants de l'appareil sont configurés
(SAFESITE_DEVICE_ID et SAFESITE_DEVICE_SECRET).
"""
from __future__ import annotations

import logging
import threading
import time
from typing import Dict, List, Optional, Tuple

from pole_ia.core.contracts import utc_now_iso
from pole_ia.service.backend_client import SENT
from pole_ia.sop.engine import SUPERVISOR, Actor
from pole_ia.sop.manager import SessionError
from pole_ia.tools import system_monitor as sm

log = logging.getLogger("safesite.agent")

HEARTBEAT_SECONDS = 30.0
COMMAND_POLL_SECONDS = 3.0
CONFIG_POLL_SECONDS = 30.0
SOP_ACTIONS = ("approve", "reject", "waive", "abort")


class DeviceAgent:
    def __init__(self, service):
        self.service = service
        self.client = service.delivery.client
        self.device_id = getattr(self.client, "device_id", None)
        self.enabled = bool(self.device_id and getattr(self.client, "device_secret", None))
        self.camera_requested = False
        self.started_camera = False
        self._done: Dict[str, Tuple[str, Optional[str]]] = {}   # commande → résultat (évite de rejouer)
        self._last_frame: Optional[str] = None
        self._next = {"heartbeat": 0.0, "config": 0.0, "commands": 0.0}
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def capabilities(self) -> List[str]:
        found = []
        if self.service.buzzer.enabled:
            found.append("local_sound")
        if self.service.iot.enabled and self.service.iot.url:
            found.append("local_vibration")
        return found

    # ------------------------------------------------------------------
    def heartbeat(self) -> bool:
        counts = self.service.delivery.counts()["pending"]
        camera = self.service.camera
        body = {"device_id": self.device_id, "status": "online", "timestamp": utc_now_iso(),
                "firmware_version": "safesite-ia-1.0", "uptime_seconds": int(time.time() - self.service.started_at),
                "queued_incidents": counts["incidents"], "capabilities": self.capabilities(),
                "camera_status": "streaming" if camera.running else "ready" if self.camera_requested else "disabled"}
        temperature, free = sm.cpu_temperature_c(), sm.disk_free_mb(str(self.service.delivery.root))
        if temperature is not None:
            body["cpu_temp"] = temperature
        if free is not None:
            body["storage_free_mb"] = free
        if self.service.delivery.last_error:
            body["last_error"] = str(self.service.delivery.last_error)[:500]
        ok = self.client.post("/devices/heartbeat", body).outcome == SENT
        if ok:
            self.service.delivery.declared_channels = self.capabilities()
        return ok

    def poll_config(self) -> None:
        res = self.client.get("/devices/self/config")
        if res.outcome != SENT or not isinstance(res.body, dict):
            return
        self.camera_requested = bool((res.body.get("camera") or {}).get("enabled"))
        camera = self.service.camera
        if self.camera_requested and not camera.running:
            try:
                camera.start(device_id=self.device_id)
                self.started_camera = True
            except (ValueError, ConnectionError, OSError) as exc:
                log.warning("Caméra demandée par le Dashboard mais indisponible : %s", exc)
        elif not self.camera_requested and camera.running and self.started_camera:
            camera.stop()                 # on n'arrête que ce que le Dashboard a démarré
            self.started_camera = False

    def push_frame(self) -> bool:
        record = self.service.camera.latest()
        if not (self.camera_requested and record and record.jpeg) or record.frame_id == self._last_frame:
            return False
        if len(record.jpeg) > 1048576:
            return False
        self._last_frame = record.frame_id
        return self.client.post_file("/devices/camera/frames", "frame", record.jpeg, "frame.jpg",
                                     "image/jpeg").outcome == SENT

    # ------------------------------------------------------------------ commandes
    def poll_commands(self) -> None:
        res = self.client.get("/devices/commands/pending")
        if res.outcome != SENT or not isinstance(res.body, dict):
            return
        for command in res.body.get("commands", []):
            cid = command["id"]
            if cid not in self._done:
                try:
                    self._done[cid] = self.execute(command)
                except Exception as exc:           # une commande invalide ne doit pas tuer la liaison
                    log.exception("Commande %s en échec", cid)
                    self._done[cid] = ("FAILED", str(exc)[:500])
            status, error = self._done[cid]
            body = {"status": status}
            if error:
                body["error"] = error[:500]
            self.client.post(f"/devices/commands/{cid}/ack", body)

    def execute(self, command: dict) -> Tuple[str, Optional[str]]:
        kind, payload = command.get("type"), command.get("payload") or {}
        if kind == "PING":
            return "SUCCEEDED", None
        if kind in ("ALERT", "TEST_ALERT"):
            return self._alert(command["id"], kind, payload)
        if kind == "SOP_ACTION":
            return self._sop(payload)
        return "FAILED", f"Type de commande inconnu : {kind}"

    def _alert(self, command_id: str, kind: str, payload: dict):
        # Un essai manuel doit sonner quel que soit le seuil configuré.
        alert = {**payload, "alert_id": command_id,
                 "priority": "CRITICAL" if kind == "TEST_ALERT" else payload.get("priority", "HIGH")}
        done = self.service.triggered_channels.get(command_id, set())
        failed = []
        for channel in payload.get("channels", []):
            if channel == "dashboard" or channel in done:
                continue                           # déjà déclenché localement à la détection
            if channel == "local_sound":
                status = self.service.buzzer.trigger(alert)
            elif channel == "local_vibration":
                status = self.service.iot.send(alert)
            else:
                status = None
            if status != "sent":
                failed.append(channel)
        return ("FAILED", "Canal non déclenché : " + ", ".join(failed)) if failed else ("SUCCEEDED", None)

    def _sop(self, payload: dict):
        """Décision d'un superviseur authentifié par le Backend."""
        action, actor = payload.get("action"), payload.get("actor_id")
        if action not in SOP_ACTIONS or not actor:
            return "FAILED", "Décision SOP incomplète."
        try:
            session = self.service.sop.get(payload.get("session_id"))
            if session.device_id != self.device_id:
                return "FAILED", "Session d'un autre appareil."
            result = self.service.sop.act(session.session_id, action, Actor(actor, SUPERVISOR),
                                          payload.get("step_id"), reason=payload.get("reason"))
        except SessionError as exc:
            return "FAILED", str(exc)
        return ("SUCCEEDED", None) if result.accepted else ("FAILED", result.reason)

    # ------------------------------------------------------------------ boucle
    def tick(self, now: Optional[float] = None) -> None:
        now = time.time() if now is None else now
        for name, period, call in (("heartbeat", HEARTBEAT_SECONDS, self.heartbeat),
                                   ("config", CONFIG_POLL_SECONDS, self.poll_config),
                                   ("commands", COMMAND_POLL_SECONDS, self.poll_commands)):
            if now >= self._next[name]:
                self._next[name] = now + period
                call()
        self.push_frame()

    def start(self) -> None:
        if not self.enabled or (self._thread and self._thread.is_alive()):
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="safesite-agent", daemon=True)
        self._thread.start()

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                self.tick()
            except Exception:
                log.exception("Liaison Dashboard : erreur ignorée")
            self._stop.wait(1.0)

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=5)
