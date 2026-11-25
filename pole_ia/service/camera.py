"""
SafeSite Africa — Pôle IA
Flux caméra continu : activation / désactivation à la demande et suivi image par image.

Sources acceptées (champ ``source``) :
  * ``0``, ``1``…                      webcam USB ou caméra du Raspberry Pi (index OpenCV)
  * ``http://…`` / ``rtsp://…``        flux réseau (ex. ESP32-CAM : http://<ip>:81/stream)
  * ``chemin/video.mp4``               fichier vidéo (rejoué en boucle si loop=true)
  * ``chemin/dossier``                 dossier d'images (simulation, rejoué en boucle)

Chaque image analysée passe par le même pipeline que /analyze (règles, risque,
incidents, alertes, envoi au backend, file hors ligne). Les ``history_size``
dernières images annotées restent consultables (API + page /camera/viewer).

Les images qui déclenchent un incident sont conservées comme preuve dans
``storage_dir/images/AAAA/MM/JJ/<image_id>.jpg`` (organisation du contrat §7.2) ;
les autres sont supprimées sauf si ``save_all_frames`` est activé.
"""

from __future__ import annotations

import logging
import platform
import threading
import time
from collections import OrderedDict, deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Deque, Dict, List, Optional, Union

import cv2
import numpy as np

from pole_ia.core.contracts import new_uuid, to_iso

log = logging.getLogger("safesite.camera")
IMAGE_EXT = (".jpg", ".jpeg", ".png", ".bmp")
VIDEO_EXT = (".mp4", ".avi", ".mov", ".mkv", ".mjpeg", ".mjpg")


# ---------------------------------------------------------------------------
# Sources d'images
# ---------------------------------------------------------------------------

class FolderSource:
    kind = "folder"
    live = False

    def __init__(self, folder: Path, loop: bool = True):
        self.files = sorted(p for p in folder.iterdir() if p.suffix.lower() in IMAGE_EXT
                            and not p.stem.endswith(("_resultat", "_pipeline")))
        if not self.files:
            raise ValueError(f"Aucune image dans le dossier {folder}")
        self.loop = loop
        self.i = 0

    def read(self) -> Optional[np.ndarray]:
        if self.i >= len(self.files):
            if not self.loop:
                return None
            self.i = 0
        path = self.files[self.i]
        self.i += 1
        return cv2.imdecode(np.fromfile(str(path), dtype=np.uint8), cv2.IMREAD_COLOR)

    def close(self) -> None:
        pass


class CaptureSource:
    """Webcam, flux réseau ou fichier vidéo via OpenCV.

    Pour une source en direct, un fil lit en continu et ne garde que la dernière image :
    l'analyse porte toujours sur ce que la caméra voit maintenant, pas sur une image en retard.
    """

    def __init__(self, source: Union[int, str], live: bool, loop: bool = True, interval: float = 1.0):
        self.source = source
        self.live = live
        self.kind = "webcam" if isinstance(source, int) else ("stream" if live else "video")
        self.loop = loop
        self.cap = self._open()
        self._latest: Optional[np.ndarray] = None
        self._latest_at = 0.0
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._skip = 1
        if not live:
            fps = self.cap.get(cv2.CAP_PROP_FPS) or 0
            self._skip = max(1, int(round(fps * interval))) if fps > 0 else 1
        if live:
            self._thread = threading.Thread(target=self._reader, daemon=True, name="safesite-cam-reader")
            self._thread.start()

    def _open(self):
        if isinstance(self.source, int) and platform.system() == "Windows":
            cap = cv2.VideoCapture(self.source, cv2.CAP_DSHOW)   # ouverture rapide sous Windows
        else:
            cap = cv2.VideoCapture(self.source)
        if not cap.isOpened():
            raise ConnectionError(f"Impossible d'ouvrir la source caméra : {self.source}")
        return cap

    def _reader(self) -> None:
        while not self._stop.is_set():
            ok, frame = self.cap.read()
            if ok:
                with self._lock:
                    self._latest, self._latest_at = frame, time.time()
            else:
                time.sleep(0.05)

    def read(self) -> Optional[np.ndarray]:
        if self.live:
            deadline = time.time() + 3.0
            while time.time() < deadline:
                with self._lock:
                    if self._latest is not None and time.time() - self._latest_at < 3.0:
                        frame, self._latest = self._latest, None
                        return frame
                time.sleep(0.02)
            return None                               # plus d'image depuis 3 s : flux perdu
        for _ in range(self._skip - 1):
            self.cap.grab()
        ok, frame = self.cap.read()
        if not ok and self.loop:
            self.cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
            ok, frame = self.cap.read()
        return frame if ok else None

    def close(self) -> None:
        self._stop.set()
        try:
            self.cap.release()
        except Exception:
            pass


def open_source(source: Union[int, str], loop: bool = True, interval: float = 1.0):
    if isinstance(source, int) or (isinstance(source, str) and source.strip().isdigit()):
        return CaptureSource(int(source), live=True)
    s = str(source).strip()
    if s.lower().startswith(("http://", "https://", "rtsp://", "rtmp://", "udp://", "tcp://")):
        return CaptureSource(s, live=True)
    p = Path(s)
    if p.is_dir():
        return FolderSource(p, loop)
    if p.is_file() and p.suffix.lower() in VIDEO_EXT:
        return CaptureSource(str(p), live=False, loop=loop, interval=interval)
    raise ValueError(f"Source caméra inconnue ou introuvable : {source}")


# ---------------------------------------------------------------------------
# Flux caméra
# ---------------------------------------------------------------------------

@dataclass
class FrameRecord:
    frame_id: str
    index: int
    captured_at: str
    device_id: str
    processing_status: str
    inference_time_ms: int
    processing_time_ms: int
    objects: Dict[str, int]
    persons: List[Dict[str, str]]
    incidents: List[Dict[str, Any]]
    alerts: List[Dict[str, Any]]
    local_alert: Dict[str, Any]
    warnings: List[str]
    evidence_uri: Optional[str]
    detection_id: str
    jpeg: bytes = field(repr=False, default=b"")

    def summary(self) -> Dict[str, Any]:
        d = {k: v for k, v in self.__dict__.items() if k != "jpeg"}
        d["image_url"] = f"/api/v1/ia/camera/frames/{self.frame_id}.jpg"
        return d


class CameraStream:
    def __init__(self, service, cfg: Optional[dict] = None, storage_dir: Optional[Path] = None):
        cfg = cfg or {}
        self.service = service
        self.cfg = cfg
        self.default_source = cfg.get("source", 0)
        self.default_device = cfg.get("device_id", "safesite-device-001")
        self.default_interval = float(cfg.get("interval_seconds", 1.0))
        self.history_size = int(cfg.get("history_size", 50))
        self.save_all = bool(cfg.get("save_all_frames", False))
        self.jpeg_quality = int(cfg.get("jpeg_quality", 80))
        self.storage_dir = Path(storage_dir) if storage_dir else None
        self._history: "OrderedDict[str, FrameRecord]" = OrderedDict()
        self._lock = threading.Lock()
        self._new_frame = threading.Condition(self._lock)
        self._thread: Optional[threading.Thread] = None
        self._stop = threading.Event()
        self._source = None
        self.state = "stopped"          # stopped / starting / running / reconnecting / error / finished
        self.error: Optional[str] = None
        self.params: Dict[str, Any] = {}
        self.started_at: Optional[float] = None
        self.frames_processed = 0
        self.frames_failed = 0
        self.incidents_created = 0
        self.alerts_sent = 0
        self.reconnects = 0
        self._latency: Deque[float] = deque(maxlen=30)

    # ------------------------------------------------------------------ pilotage
    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self, source=None, device_id: Optional[str] = None, interval_seconds: Optional[float] = None,
              zone_id: Optional[str] = None, loop: bool = True) -> Dict[str, Any]:
        if self.running:
            self.stop()
        source = self.default_source if source is None or source == "" else source
        interval = max(0.05, float(interval_seconds if interval_seconds is not None else self.default_interval))
        self.params = {"source": source, "device_id": device_id or self.default_device,
                       "interval_seconds": interval, "zone_id": zone_id, "loop": loop}
        self._source = open_source(source, loop, interval)    # lève une erreur claire si la source est invalide
        self.service.pipeline.reset()
        self._stop.clear()
        self.state, self.error = "running", None
        self.started_at = time.time()
        self.frames_processed = self.frames_failed = self.incidents_created = self.alerts_sent = 0
        self.reconnects = 0
        self._thread = threading.Thread(target=self._run, daemon=True, name="safesite-camera")
        self._thread.start()
        log.info("Flux caméra démarré : %s (%s s)", source, interval)
        return self.status()

    def stop(self) -> Dict[str, Any]:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=10)
        if self._source:
            self._source.close()
            self._source = None
        if self.state not in ("finished", "error"):
            self.state = "stopped"
        with self._new_frame:
            self._new_frame.notify_all()
        return self.status()

    # ------------------------------------------------------------------ boucle
    def _run(self) -> None:
        p = self.params
        while not self._stop.is_set():
            t0 = time.time()
            frame = self._source.read() if self._source else None
            if frame is None:
                if self._source is not None and not self._source.live:
                    self.state = "finished"          # fin de la vidéo / du dossier (loop=false)
                    break
                self._reconnect()
                continue
            if self.state == "reconnecting":
                self.state = "running"
            try:
                self._process(frame, p["device_id"], p["zone_id"])
            except Exception as exc:                 # une image en erreur n'arrête pas le flux
                self.frames_failed += 1
                self.error = f"{type(exc).__name__}: {exc}"
                log.exception("Erreur d'analyse d'une image caméra")
            elapsed = time.time() - t0
            self._stop.wait(max(0.0, p["interval_seconds"] - elapsed))

    def _reconnect(self) -> None:
        self.state = "reconnecting"
        self.error = "Flux caméra perdu, nouvelle tentative…"
        self.reconnects += 1
        if self._source:
            self._source.close()
        if self._stop.wait(2.0):
            return
        try:
            self._source = open_source(self.params["source"], self.params["loop"], self.params["interval_seconds"])
        except Exception as exc:
            self._source = None
            self.error = f"Reconnexion impossible : {exc}"

    def _evidence_path(self, image_id: str, now: datetime):
        uri = f"images/{now:%Y/%m/%d}/{image_id}.jpg"
        return uri, (self.storage_dir / uri) if self.storage_dir else None

    def _process(self, frame: np.ndarray, device_id: str, zone_id: Optional[str]) -> None:
        from pole_ia.pipeline import annotate
        from pole_ia.service.server import local_alert_summary

        image_id = new_uuid()
        now = datetime.now(timezone.utc)
        captured_at = to_iso(now)
        uri, path = self._evidence_path(image_id, now)
        if path is not None:                    # on enregistre d'abord : l'incident référencera une image existante
            path.parent.mkdir(parents=True, exist_ok=True)
            ok, buf = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 90])
            if ok:
                buf.tofile(str(path))
            else:
                uri, path = None, None
        else:
            uri = None

        start = time.perf_counter()
        res = self.service.analyze(frame, image_id, device_id, captured_at, uri, zone_id, keep_scene=True,
                                   keep_evidence=lambda r: self.save_all or bool(r["incidents_created"] or
                                                                                 r["incidents_updated"]),
                                   evidence_path=path)
        total_ms = int((time.perf_counter() - start) * 1000)
        scene = res.pop("_scene", None)
        det = res["detection"]

        counts: Dict[str, int] = {}
        persons = []
        for o in det["detections"]:
            counts[o["class_name"]] = counts.get(o["class_name"], 0) + 1
            if o["class_name"] == "person":
                persons.append(dict(o.get("attributes", {})))
        incidents = [{"incident_id": i["incident_id"], "incident_type": i["incident_type"],
                      "score": i["risk"]["score"], "level": i["risk"]["level"],
                      "new": i in res["incidents_created"]}
                     for i in res["incidents_created"] + res["incidents_updated"]]
        alerts = [{"alert_id": a["alert_id"], "priority": a["priority"], "channels": a["channels"]}
                  for a in res["alerts"]]

        annotated = annotate(frame, scene, res)
        self._overlay(annotated, det, total_ms)
        ok, buf = cv2.imencode(".jpg", annotated, [cv2.IMWRITE_JPEG_QUALITY, self.jpeg_quality])

        self.frames_processed += 1
        self.incidents_created += len(res["incidents_created"])
        self.alerts_sent += len(alerts)
        self._latency.append(total_ms)
        rec = FrameRecord(
            frame_id=image_id, index=self.frames_processed, captured_at=captured_at, device_id=device_id,
            processing_status=det["processing_status"], inference_time_ms=det["model"]["inference_time_ms"],
            processing_time_ms=total_ms, objects=counts, persons=persons, incidents=incidents, alerts=alerts,
            local_alert=local_alert_summary(res["alerts"]),
            warnings=[f"qualite_image:{w}" for w in (res.get("quality") or {}).get("warnings", [])],
            evidence_uri=det["image"]["storage_uri"], detection_id=det["detection_id"],
            jpeg=buf.tobytes() if ok else b"")
        with self._new_frame:
            self._history[image_id] = rec
            while len(self._history) > self.history_size:
                self._history.popitem(last=False)
            self._new_frame.notify_all()

    def _overlay(self, img: np.ndarray, det: dict, total_ms: int) -> None:
        text = f"SafeSite | {det['device_id']} | {det['timestamp']} | image {self.frames_processed + 1} | {total_ms} ms"
        cv2.rectangle(img, (0, 0), (img.shape[1], 22), (0, 0, 0), -1)
        cv2.putText(img, text, (6, 16), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (255, 255, 255), 1, cv2.LINE_AA)

    # ------------------------------------------------------------------ consultation
    def status(self) -> Dict[str, Any]:
        last = next(reversed(self._history.values()), None) if self._history else None
        lat = list(self._latency)
        return {
            "running": self.running,
            "state": self.state,
            "error": self.error,
            "source": None if not self.params else str(self.params.get("source")),
            "source_type": getattr(self._source, "kind", None),
            "device_id": self.params.get("device_id"),
            "zone_id": self.params.get("zone_id"),
            "interval_seconds": self.params.get("interval_seconds"),
            "uptime_s": int(time.time() - self.started_at) if self.started_at and self.running else 0,
            "frames_processed": self.frames_processed,
            "frames_failed": self.frames_failed,
            "incidents_created": self.incidents_created,
            "alerts_sent": self.alerts_sent,
            "reconnects": self.reconnects,
            "processing_ms_avg": round(sum(lat) / len(lat), 1) if lat else None,
            "last_frame": last.summary() if last else None,
        }

    def frames(self, limit: int = 20, only_incidents: bool = False) -> List[Dict[str, Any]]:
        with self._lock:
            items = list(self._history.values())
        if only_incidents:
            items = [r for r in items if r.incidents]
        return [r.summary() for r in reversed(items[-limit:] if not only_incidents else items)][:limit]

    def frame_jpeg(self, frame_id: str) -> Optional[bytes]:
        with self._lock:
            rec = self._history.get(frame_id)
        return rec.jpeg if rec else None

    def latest(self) -> Optional[FrameRecord]:
        with self._lock:
            return next(reversed(self._history.values()), None) if self._history else None

    def wait_next(self, last_id: Optional[str], timeout: float = 5.0) -> Optional[FrameRecord]:
        """Attend une image plus récente que ``last_id`` (pour le flux MJPEG)."""
        with self._new_frame:
            end = time.time() + timeout
            while True:
                rec = next(reversed(self._history.values()), None) if self._history else None
                if rec is not None and rec.frame_id != last_id:
                    return rec
                remaining = end - time.time()
                if remaining <= 0 or (not self.running and rec is not None):
                    return None
                self._new_frame.wait(remaining)
