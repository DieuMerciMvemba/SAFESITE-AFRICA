"""
SafeSite Africa — Pôle IA
Service IA local (Flask) exécuté sur le Raspberry Pi.

    python -m pole_ia.service.server                 # port 5001 par défaut
    python -m pole_ia.service.server --port 5001 --backend http://127.0.0.1:5000/api/v1

Endpoints (préfixe /api/v1/ia) :
  POST /analyze   image (multipart) ou JSON {storage_uri | image_base64} → décision IA
  GET  /health    état du modèle, du backend, de la file hors ligne, température, mémoire
  POST /sync      force la synchronisation des objets en attente
  GET  /outbox    nombre d'objets en attente / synchronisés / refusés

Flux caméra (activable / désactivable, suivi image par image) :
  POST /camera/start            {source, device_id, interval_seconds, zone_id, loop}
  POST /camera/stop
  GET  /camera/status
  GET  /camera/frames           ?limit=20&only_incidents=1
  GET  /camera/frames/<id>.jpg  image annotée
  GET  /camera/latest.jpg       dernière image annotée
  GET  /camera/stream           flux MJPEG (balise <img src=...>)
  GET  /camera/viewer           page de suivi (navigateur)

Suivi de procédure (moteur de séquence SOP) : /sop/… (voir service/sop_api.py).
Application terrain : écran /terrain/ et /terrain/superviseur, API /field/… (service/field_api.py).

La réponse de /analyze contient directement la décision d'alerte : le dispositif
IoT peut vibrer même si le backend est hors service (contrat §8.5 et §9.1).
Les détections, incidents et alertes sont ensuite conservés localement et
transmis au backend commun (POST /detections, /incidents, /alerts).

Le blueprint peut aussi être monté dans l'application Flask du pôle Fullstack :
    from pole_ia.service.server import IAService, create_blueprint
    app.register_blueprint(create_blueprint(IAService.from_config()))
"""

from __future__ import annotations

import argparse
import base64
import binascii
import json
import logging
import os
import sys
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from flask import Blueprint, Flask, Response, jsonify, request

from pole_ia.core.contracts import utc_now_iso
from pole_ia.pipeline import SafeSitePipeline
from pole_ia.service.backend_client import BackendClient
from pole_ia.service.camera import CameraStream
from pole_ia.service.device_agent import DeviceAgent
from pole_ia.service.delivery import DeliveryManager
from pole_ia.service.local_alarm import IotFallback, LocalBuzzer
from pole_ia.service.field_api import create_field_blueprint
from pole_ia.service.sop_api import create_sop_blueprint
from pole_ia.sop.manager import SopManager
from pole_ia.tools import system_monitor as sm

POLE_IA = Path(__file__).resolve().parents[1]
PROJECT_ROOT = POLE_IA.parent
DEFAULT_CONFIG = POLE_IA / "config" / "ia_service.json"
SERVICE_VERSION = "1.0"
log = logging.getLogger("safesite.ia")
VIEWER_HTML = (Path(__file__).resolve().parent / "camera_viewer.html").read_text(encoding="utf-8")


def _parse_bool(value: str) -> bool:
    return value.strip().lower() in ("1", "true", "yes", "on", "oui")


def load_dotenv_file(paths: Optional[List[Path]] = None, env: Optional[Dict[str, str]] = None) -> List[Path]:
    """Charge les fichiers .env (sans dépendance externe) sans écraser les variables déjà définies."""
    target = os.environ if env is None else env
    candidates = paths if paths is not None else [PROJECT_ROOT / ".env", POLE_IA / ".env"]
    loaded: List[Path] = []
    for path in candidates:
        if not path.is_file():
            continue
        for raw_line in path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            if line.startswith("export "):
                line = line[7:].strip()
            key, val = line.split("=", 1)
            key = key.strip()
            val = val.strip()
            if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
                val = val[1:-1]
            if key and key not in target:
                target[key] = val
        loaded.append(path)
    return loaded


def apply_env_overrides(cfg: dict, env: Optional[Dict[str, str]] = None) -> dict:
    """Applique les variables d'environnement SAFESITE_* par-dessus la configuration JSON."""
    src = os.environ if env is None else env

    def get(name: str) -> Optional[str]:
        v = src.get(name)
        return v.strip() if v is not None and v.strip() != "" else None

    if (v := get("SAFESITE_IA_HOST")) is not None:
        cfg["host"] = v
    if (v := get("SAFESITE_IA_PORT")) is not None:
        cfg["port"] = int(v)
    if (v := get("SAFESITE_MODEL_PATH")) is not None:
        cfg["model_path"] = v
    if (v := get("SAFESITE_CORS_ORIGINS")) is not None:
        cfg["cors_allowed_origins"] = [o.strip() for o in v.split(",") if o.strip()]

    backend = cfg.setdefault("backend", {})
    if (v := get("SAFESITE_BACKEND_URL")) is not None:
        backend["base_url"] = v
    if (v := get("SAFESITE_BACKEND_ENABLED")) is not None:
        backend["enabled"] = _parse_bool(v)

    iot = cfg.setdefault("iot_fallback", {})
    if (v := get("SAFESITE_IOT_ALERT_URL")) is not None:
        iot["alert_url"] = v
    if (v := get("SAFESITE_IOT_FALLBACK_ENABLED")) is not None:
        iot["enabled"] = _parse_bool(v)

    cam = cfg.setdefault("camera", {})
    if (v := get("SAFESITE_CAMERA_SOURCE")) is not None:
        cam["source"] = int(v) if v.isdigit() else v
    if (v := get("SAFESITE_CAMERA_ENABLED_AT_START")) is not None:
        cam["enabled_at_start"] = _parse_bool(v)
    if (v := get("SAFESITE_SITE_ID")) is not None:
        cfg["site_id"] = v
    if (v := get("SAFESITE_ALERT_CHANNELS")) is not None:
        cfg["alert_channels"] = [c.strip() for c in v.split(",") if c.strip()]
    if (v := get("SAFESITE_DEVICE_ID")) is not None:
        cam["device_id"] = v
        known = cfg.setdefault("known_devices", [])
        if v not in known:
            known.append(v)

    return cfg


def load_service_config(path: Path = DEFAULT_CONFIG, load_dotenv: bool = True) -> dict:
    """Charge ia_service.json puis applique .env et les variables d'environnement."""
    if load_dotenv:
        load_dotenv_file()
    cfg = json.loads(Path(path).read_text(encoding="utf-8"))
    return apply_env_overrides(cfg)


def api_error(http_status: int, code: str, message: str, details: Any = None):
    """Format d'erreur standard du contrat (§10)."""
    return jsonify({"success": False, "error": {"code": code, "message": message, "details": details},
                    "timestamp": utc_now_iso()}), http_status


def sniff_mime(data: bytes) -> Optional[str]:
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    return None


def parse_iso(value: str) -> Optional[datetime]:
    try:
        return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return None


class IAService:
    """Regroupe le pipeline, la livraison au backend et les alertes de secours."""

    def __init__(self, config: dict, pipeline: Optional[SafeSitePipeline] = None,
                 client: Optional[BackendClient] = None):
        self.cfg = config
        self.pipeline = pipeline or SafeSitePipeline(
            model_path=POLE_IA / config.get("model_path", "models/safesite_yolov8n.onnx"),
            temporal_confirmation=bool(config.get("temporal_confirmation", True)),
            site_id=config.get("site_id"),
            alert_channels=config.get("alert_channels"))
        backend = config.get("backend", {})
        if client is None and backend.get("enabled", True):
            client = BackendClient.from_config(backend)
        delivery_cfg = config.get("delivery", {})
        outbox = Path(delivery_cfg.get("outbox_dir", "outbox"))
        self.delivery = DeliveryManager(outbox if outbox.is_absolute() else POLE_IA / outbox, client,
                                        async_mode=bool(delivery_cfg.get("async", True)),
                                        retry_interval=float(delivery_cfg.get("retry_interval_seconds", 15)))
        self.send_detections = bool(delivery_cfg.get("send_detections", True))
        self.iot = IotFallback(config.get("iot_fallback", {}))
        self.buzzer = LocalBuzzer(config.get("local_alarm", {}))
        storage = config.get("storage_root")
        self.storage_root = Path(storage) if storage else None
        cam_cfg = config.get("camera", {})
        img_cfg = config.get("images", {})
        img_dir = Path(img_cfg.get("storage_dir") or cam_cfg.get("storage_dir") or storage or "storage")
        self.image_dir = img_dir if img_dir.is_absolute() else POLE_IA / img_dir
        # Envoi des images au backend (POST /images) quand l'IA capture elle-même l'image :
        # "incidents" = seulement les preuves d'incident, "all" = toutes, "none" = jamais.
        self.upload_images = str(img_cfg.get("upload_to_backend", "incidents")).lower()
        if self.upload_images not in ("incidents", "all", "none"):
            raise ValueError("images.upload_to_backend doit valoir incidents, all ou none")
        self.camera = CameraStream(self, cam_cfg, self.image_dir)
        sop_cfg = config.get("sop", {})

        def pole_path(value):
            path = Path(value)
            return path if path.is_absolute() else POLE_IA / path

        self.sop = SopManager(
            pole_path(os.environ.get("SAFESITE_SOP_RULES_DIR") or sop_cfg.get("rules_dir", "sop/rules")),
            pole_path(sop_cfg.get("state_dir") or self.delivery.root / "sop_sessions"),
            on_events=self.delivery.submit_sop, config=sop_cfg.get("engine"),
            profiles_dir=pole_path(sop_cfg.get("profiles_dir", "sop/profiles")))
        self.triggered_channels: Dict[str, set] = {}   # alerte → canaux déjà déclenchés sur place
        self.agent = DeviceAgent(self)
        self._lock = threading.Lock()
        self.started_at = time.time()
        self.processed = 0

    @classmethod
    def from_config(cls, path: Path = DEFAULT_CONFIG, **overrides) -> "IAService":
        cfg = load_service_config(path)
        cfg.update({k: v for k, v in overrides.items() if v is not None})
        return cls(cfg)

    # ------------------------------------------------------------------
    def read_image_from_storage(self, storage_uri: str) -> bytes:
        if self.storage_root is None:
            raise FileNotFoundError("storage_root non configuré")
        root = self.storage_root.resolve()
        target = (root / storage_uri).resolve()
        if root not in target.parents:        # protection contre ../../
            raise PermissionError("storage_uri hors du dossier de stockage")
        return target.read_bytes()

    def save_local_image(self, image_id: str, data, captured_at: str) -> Tuple[Optional[str], Optional[Path]]:
        """Enregistre l'image dans storage/images/AAAA/MM/JJ/<image_id>.<ext> (contrat §7.2).

        ``data`` : octets JPEG/PNG ou tableau OpenCV. Retourne (storage_uri local, chemin) ou
        (None, None) si l'écriture échoue (contrat §7.5 : ne pas déclarer une image non écrite).
        """
        import cv2
        cap = parse_iso(captured_at) or datetime.now(timezone.utc)
        if isinstance(data, (bytes, bytearray)):
            ext, payload = (".png" if sniff_mime(bytes(data)) == "image/png" else ".jpg"), bytes(data)
        else:
            ok, buf = cv2.imencode(".jpg", data, [cv2.IMWRITE_JPEG_QUALITY, 90])
            if not ok:
                return None, None
            ext, payload = ".jpg", buf.tobytes()
        uri = f"images/{cap:%Y/%m/%d}/{image_id}{ext}"
        path = self.image_dir / uri
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(payload)
        except OSError as exc:
            log.error("Écriture de l'image %s impossible : %s", image_id, exc)
            return None, None
        return uri, path

    def check_metadata(self, image_id, device_id, captured_at) -> Tuple[List[str], List[str]]:
        errors, warnings = [], []
        try:
            uuid.UUID(str(image_id))
        except ValueError:
            errors.append("image_id doit être un UUID")
        if not device_id:
            errors.append("device_id est obligatoire")
        cap = parse_iso(captured_at)
        if cap is None:
            errors.append("captured_at doit être une date ISO 8601 UTC (ex. 2026-10-11T14:30:00Z)")
        else:
            age = time.time() - cap.timestamp()
            if age < -60:
                warnings.append("captured_at_dans_le_futur (horloge du dispositif à vérifier)")
            elif age > float(self.cfg.get("max_capture_age_seconds", 86400)):
                warnings.append("captured_at_ancien (image reçue en différé)")
        return errors, warnings

    def analyze(self, data, image_id: str, device_id: str, captured_at: str,
                storage_uri: Optional[str], zone_id: Optional[str], keep_scene: bool = False,
                keep_evidence=None, evidence_path: Optional[Path] = None) -> Dict[str, Any]:
        """Analyse une image (octets JPEG/PNG ou tableau OpenCV) et transmet le résultat.

        ``keep_evidence(res)`` décide si l'image déjà enregistrée en ``evidence_path`` est gardée
        comme preuve ; sinon le fichier est supprimé et ``storage_uri`` retiré avant l'envoi.
        """
        with self._lock:
            res = self.pipeline.process(data, image_id=image_id, captured_at=captured_at,
                                        storage_uri=storage_uri, zone_id=zone_id, device_id=device_id)
            self.processed += 1
        sop_events = self._observe_sop(res, device_id, image_id, storage_uri)
        violation = any(e["event_type"] == "ppe_violation" for e in sop_events)
        kept = keep_evidence is None or violation or bool(keep_evidence(res))
        if not kept:
            if evidence_path is not None:
                try:
                    Path(evidence_path).unlink()
                except OSError:
                    pass
            res["detection"]["image"]["storage_uri"] = None
        if not keep_scene:
            res.pop("_scene", None)
        incidents = res["incidents_created"] + res["incidents_updated"]
        upload = None
        if kept and evidence_path is not None and self.upload_images != "none" and Path(evidence_path).is_file():
            ev = Path(evidence_path)
            upload = {"image_id": image_id, "device_id": device_id, "captured_at": captured_at,
                      "path": str(ev.resolve()), "storage_uri": storage_uri,
                      "mime_type": "image/png" if ev.suffix.lower() == ".png" else "image/jpeg",
                      "file_size_bytes": ev.stat().st_size, "incident_ids": [i["incident_id"] for i in incidents]}
        self.delivery.submit(res["detection"] if self.send_detections else None, incidents, res["alerts"],
                             image=upload)

        fallback = {}
        if res["alerts"] and self.delivery.backend_online is False:
            for al in res["alerts"]:
                status = self.iot.send(al)
                if status:
                    fallback[al["alert_id"]] = {"iot_direct": status}
                    if status == "sent":
                        self.triggered_channels.setdefault(al["alert_id"], set()).add("local_vibration")
        for al in res["alerts"]:
            if self.buzzer.trigger(al):
                self.triggered_channels.setdefault(al["alert_id"], set()).add("local_sound")
                fallback.setdefault(al["alert_id"], {})["local_buzzer"] = "sent"
        res["fallback"] = fallback
        res["sop_events"] = sop_events
        return res

    def _observe_sop(self, res, device_id, image_id, storage_uri) -> List[dict]:
        """Met à jour la session SOP ouverte sur cet appareil. Une panne ici ne bloque pas l'analyse."""
        scene = res.get("_scene")
        if scene is None:
            return []
        try:
            return self.sop.observe(device_id, scene.persons, time.time(), {
                "detection_id": res["detection"]["detection_id"], "image_id": image_id,
                "storage_uri": storage_uri})
        except Exception:
            log.exception("Moteur SOP : observation ignorée")
            return []


def local_alert_summary(alerts: List[dict]) -> Dict[str, Any]:
    """Ce que le dispositif doit faire tout de suite, sans attendre le backend."""
    if not alerts:
        return {"required": False, "vibration": False, "sound": False, "priority": None}
    order = ["INFO", "MEDIUM", "HIGH", "CRITICAL"]
    top = max(alerts, key=lambda a: order.index(a["priority"]))
    channels = {c for a in alerts for c in a["channels"]}
    return {"required": bool({"local_vibration", "local_sound"} & channels),
            "vibration": "local_vibration" in channels, "sound": "local_sound" in channels,
            "priority": top["priority"], "message": top["message"]}


def create_blueprint(service: IAService) -> Blueprint:
    bp = Blueprint("safesite_ia", __name__, url_prefix="/api/v1/ia")
    cfg = service.cfg
    max_bytes = int(float(cfg.get("max_image_mb", 10)) * 1024 * 1024)
    allowed = set(cfg.get("allowed_mime_types", ["image/jpeg", "image/png"]))
    known = set(cfg.get("known_devices", []))

    @bp.post("/analyze")
    def analyze():
        storage_uri = zone_id = None
        if request.files:
            f = request.files.get("image")
            if f is None:
                return api_error(400, "INVALID_PAYLOAD", "Champ 'image' manquant (multipart/form-data).")
            data = f.read(max_bytes + 1)
            form = request.form
            image_id, device_id = form.get("image_id"), form.get("device_id")
            captured_at, storage_uri, zone_id = form.get("captured_at"), form.get("storage_uri"), form.get("zone_id")
        elif request.is_json:
            body = request.get_json(silent=True) or {}
            image_id, device_id = body.get("image_id"), body.get("device_id")
            captured_at, storage_uri, zone_id = body.get("captured_at"), body.get("storage_uri"), body.get("zone_id")
            if body.get("image_base64"):
                try:
                    data = base64.b64decode(body["image_base64"], validate=True)
                except (binascii.Error, ValueError):
                    return api_error(400, "INVALID_PAYLOAD", "image_base64 n'est pas du base64 valide.")
            elif storage_uri:
                try:
                    data = service.read_image_from_storage(storage_uri)
                except PermissionError:
                    return api_error(403, "FORBIDDEN_PATH", "storage_uri hors du dossier autorisé.")
                except (FileNotFoundError, OSError):
                    return api_error(404, "IMAGE_NOT_FOUND", "Image introuvable pour ce storage_uri.")
            else:
                return api_error(400, "INVALID_PAYLOAD", "Fournir 'image_base64' ou 'storage_uri'.")
        else:
            return api_error(415, "UNSUPPORTED_MEDIA_TYPE",
                             "Utiliser multipart/form-data (image) ou application/json.")

        if len(data) > max_bytes:
            return api_error(413, "FILE_TOO_LARGE", f"Image supérieure à {cfg.get('max_image_mb', 10)} Mo.")
        errors, warnings = service.check_metadata(image_id, device_id, captured_at)
        if errors:
            return api_error(400, "INVALID_PAYLOAD", "Métadonnées d'image invalides.", errors)
        if known and device_id not in known:
            return api_error(422, "UNKNOWN_DEVICE", f"Dispositif non déclaré : {device_id}.")
        mime = sniff_mime(data)
        if mime is None or mime not in allowed:
            return api_error(415, "UNSUPPORTED_MEDIA_TYPE", "Formats acceptés : JPEG, PNG.")

        start = time.perf_counter()
        evidence_path, keep = None, None
        if not storage_uri and service.upload_images != "none":
            # image reçue directement par l'IA (pas encore déposée au backend par l'IoT) :
            # on la garde localement et on l'envoie au backend avant les JSON (contrat §6.3, §12)
            storage_uri, evidence_path = service.save_local_image(image_id, data, captured_at)
            keep = lambda r: service.upload_images == "all" or bool(r["incidents_created"] or r["incidents_updated"])
        res = service.analyze(data, image_id, device_id, captured_at, storage_uri, zone_id,
                              keep_evidence=keep, evidence_path=evidence_path)
        total_ms = int((time.perf_counter() - start) * 1000)
        det = res["detection"]
        h, w = det["image"]["height"], det["image"]["width"]
        if det["processing_status"] == "completed" and min(w, h) < int(cfg.get("min_image_side_px", 240)):
            warnings.append(f"resolution_faible ({w}x{h})")
        if res.get("quality") and res["quality"]["warnings"]:
            warnings += [f"qualite_image:{x}" for x in res["quality"]["warnings"]]

        if det["processing_status"] == "failed":
            body = {"success": False, "error": det["error"], "detection_id": det["detection_id"],
                    "processing_status": "failed", "timestamp": utc_now_iso()}
            return jsonify(body), 422

        incidents = res["incidents_created"] + res["incidents_updated"]
        return jsonify({
            "success": True,
            "detection_id": det["detection_id"],
            "image_id": det["image"]["image_id"],
            "device_id": device_id,
            "processing_status": det["processing_status"],
            "inference_time_ms": det["model"]["inference_time_ms"],
            "processing_time_ms": total_ms,
            "incident_created": bool(res["incidents_created"]),
            "incidents": [{"incident_id": i["incident_id"], "incident_type": i["incident_type"],
                           "risk": i["risk"], "new": i in res["incidents_created"]} for i in incidents],
            "alerts": [{"alert_id": a["alert_id"], "incident_id": a["incident_id"], "priority": a["priority"],
                        "channels": a["channels"], "message": a["message"]} for a in res["alerts"]],
            "local_alert": local_alert_summary(res["alerts"]),
            "fallback": res["fallback"],
            "warnings": warnings,
            "sop_events": res["sop_events"],
            "delivery": "queued" if service.delivery.client else "local_only",
            "detection": det,
        })

    @bp.get("/health")
    def health():
        det = service.pipeline.detector
        counts = service.delivery.counts()
        return jsonify({
            "status": "ok",
            "service": "safesite-ia",
            "version": SERVICE_VERSION,
            "ai_engine": "ok",
            "model": {"name": det.model_name, "version": det.model_version, "input_size": det.input_size},
            "backend": {"configured": service.delivery.client is not None,
                        "online": service.delivery.backend_online, "last_error": service.delivery.last_error},
            "outbox_pending": counts["pending"],
            "images_traitees": service.processed,
            "camera": {"running": service.camera.running, "state": service.camera.state,
                       "frames_processed": service.camera.frames_processed},
            "uptime_s": int(time.time() - service.started_at),
            "system": sm.snapshot(str(service.delivery.root)),
            "timestamp": utc_now_iso(),
        })

    @bp.post("/sync")
    def sync():
        result = service.delivery.flush()
        return jsonify({"success": True, **result, "outbox": service.delivery.counts(), "timestamp": utc_now_iso()})

    @bp.get("/outbox")
    def outbox():
        return jsonify({"success": True, "outbox": service.delivery.counts(), "timestamp": utc_now_iso()})

    # ------------------------------------------------------------------ flux caméra
    cam = service.camera

    @bp.post("/camera/start")
    def camera_start():
        body = request.get_json(silent=True) or {}
        device_id = body.get("device_id") or cam.default_device
        if known and device_id not in known:
            return api_error(422, "UNKNOWN_DEVICE", f"Dispositif non déclaré : {device_id}.")
        try:
            interval = body.get("interval_seconds")
            interval = float(interval) if interval is not None else None
        except (TypeError, ValueError):
            return api_error(400, "INVALID_PAYLOAD", "interval_seconds doit être un nombre.")
        try:
            st = cam.start(body.get("source"), device_id, interval, body.get("zone_id"),
                           bool(body.get("loop", True)))
        except (ValueError, ConnectionError, OSError) as exc:
            return api_error(400, "CAMERA_SOURCE_ERROR", str(exc))
        return jsonify({"success": True, "camera": st, "timestamp": utc_now_iso()})

    @bp.post("/camera/stop")
    def camera_stop():
        return jsonify({"success": True, "camera": cam.stop(), "timestamp": utc_now_iso()})

    @bp.get("/camera/status")
    def camera_status():
        return jsonify({"success": True, "camera": cam.status(), "timestamp": utc_now_iso()})

    @bp.get("/camera/frames")
    def camera_frames():
        try:
            limit = max(1, min(int(request.args.get("limit", 20)), cam.history_size))
        except ValueError:
            return api_error(400, "INVALID_PAYLOAD", "limit doit être un entier.")
        only = request.args.get("only_incidents", "0").lower() in ("1", "true", "yes", "oui")
        return jsonify({"success": True, "frames": cam.frames(limit, only), "timestamp": utc_now_iso()})

    @bp.get("/camera/frames/<frame_id>.jpg")
    def camera_frame(frame_id):
        data = cam.frame_jpeg(frame_id)
        if not data:
            return api_error(404, "FRAME_NOT_FOUND", "Image absente de l'historique caméra.")
        return Response(data, mimetype="image/jpeg", headers={"Cache-Control": "no-store"})

    @bp.get("/camera/latest.jpg")
    def camera_latest():
        rec = cam.latest()
        if rec is None or not rec.jpeg:
            return api_error(404, "NO_FRAME", "Aucune image caméra pour l'instant.")
        return Response(rec.jpeg, mimetype="image/jpeg",
                        headers={"Cache-Control": "no-store", "X-Frame-Id": rec.frame_id})

    @bp.get("/camera/stream")
    def camera_stream():
        max_frames = request.args.get("max_frames", type=int)

        def gen():
            last, sent = None, 0
            while True:
                rec = cam.wait_next(last, timeout=5.0)
                if rec is None:
                    if not cam.running:
                        break
                    continue
                last = rec.frame_id
                yield (b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: " +
                       str(len(rec.jpeg)).encode() + b"\r\n\r\n" + rec.jpeg + b"\r\n")
                sent += 1
                if max_frames and sent >= max_frames:
                    break

        return Response(gen(), mimetype="multipart/x-mixed-replace; boundary=frame",
                        headers={"Cache-Control": "no-store"})

    @bp.get("/camera/viewer")
    def camera_viewer():
        return Response(VIEWER_HTML, mimetype="text/html")

    return bp


def create_app(service: Optional[IAService] = None, config_path: Path = DEFAULT_CONFIG, **overrides) -> Flask:
    service = service or IAService.from_config(config_path, **overrides)
    app = Flask("safesite_ia")
    app.config["MAX_CONTENT_LENGTH"] = int(float(service.cfg.get("max_image_mb", 10)) * 1024 * 1024) + 64 * 1024
    app.config["JSON_AS_ASCII"] = False
    app.json.ensure_ascii = False
    app.register_blueprint(create_blueprint(service))
    app.register_blueprint(create_sop_blueprint(service))
    app.register_blueprint(create_field_blueprint(service))
    app.extensions["safesite_ia"] = service
    origins = service.cfg.get("cors_allowed_origins", ["*"])

    @app.after_request
    def cors(resp):
        """Autorise le dashboard Fullstack (autre port / autre machine) à appeler le service IA."""
        origin = request.headers.get("Origin")
        if origin and ("*" in origins or origin in origins):
            resp.headers["Access-Control-Allow-Origin"] = "*" if "*" in origins else origin
            resp.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
            resp.headers["Access-Control-Allow-Headers"] = "Content-Type, Authorization, X-Supervisor-Key"
            resp.headers["Vary"] = "Origin"
        return resp

    @app.errorhandler(413)
    def too_large(_):
        return api_error(413, "FILE_TOO_LARGE", "Requête trop volumineuse.")

    @app.errorhandler(404)
    def not_found(_):
        return api_error(404, "NOT_FOUND", "Ressource introuvable.")

    @app.errorhandler(500)
    def internal(_):
        return api_error(500, "INTERNAL_ERROR", "Erreur interne du service IA.")

    service.delivery.start()
    return app


def main(argv=None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="Service IA SafeSite (Raspberry Pi)")
    ap.add_argument("--config", default=str(DEFAULT_CONFIG))
    ap.add_argument("--host", default=None)
    ap.add_argument("--port", type=int, default=None)
    ap.add_argument("--model", default=None, help="Chemin du modèle relatif à pole_ia/ (ex. models/safesite_yolov8n_int8.onnx)")
    ap.add_argument("--backend", default=None, help="URL de base de l'API commune")
    ap.add_argument("--camera", default=None,
                    help="Démarre le flux caméra au lancement (0 = webcam, URL, dossier ou vidéo)")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s : %(message)s")

    cfg = load_service_config(Path(args.config))
    if args.model:
        cfg["model_path"] = args.model
    if args.backend:
        cfg.setdefault("backend", {})["base_url"] = args.backend
    service = IAService(cfg)
    service.pipeline.detector.warmup()
    app = create_app(service)
    service.agent.start()
    cam_cfg = cfg.get("camera", {})
    if args.camera is not None or cam_cfg.get("enabled_at_start"):
        try:
            service.camera.start(args.camera if args.camera is not None else cam_cfg.get("source", 0))
        except Exception as exc:
            log.error("Flux caméra non démarré : %s", exc)
    host, port = args.host or cfg.get("host", "0.0.0.0"), args.port or int(cfg.get("port", 5001))
    log.info("Service IA SafeSite prêt sur http://%s:%s/api/v1/ia (modèle %s)", host, port, cfg["model_path"])
    try:
        from waitress import serve  # serveur de production si installé
        serve(app, host=host, port=port, threads=4)
    except ImportError:
        app.run(host=host, port=port, threaded=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
