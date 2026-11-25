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
from pole_ia.service.delivery import DeliveryManager
from pole_ia.service.local_alarm import IotFallback, LocalBuzzer
from pole_ia.tools import system_monitor as sm

POLE_IA = Path(__file__).resolve().parents[1]
DEFAULT_CONFIG = POLE_IA / "config" / "ia_service.json"
SERVICE_VERSION = "1.0"
log = logging.getLogger("safesite.ia")
VIEWER_HTML = (Path(__file__).resolve().parent / "camera_viewer.html").read_text(encoding="utf-8")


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
            temporal_confirmation=bool(config.get("temporal_confirmation", True)))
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
        cam_dir = cam_cfg.get("storage_dir") or storage or "storage"
        cam_dir = Path(cam_dir)
        self.camera = CameraStream(self, cam_cfg, cam_dir if cam_dir.is_absolute() else POLE_IA / cam_dir)
        self._lock = threading.Lock()
        self.started_at = time.time()
        self.processed = 0

    @classmethod
    def from_config(cls, path: Path = DEFAULT_CONFIG, **overrides) -> "IAService":
        cfg = json.loads(Path(path).read_text(encoding="utf-8"))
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
        if keep_evidence is not None and not keep_evidence(res):
            if evidence_path is not None:
                try:
                    Path(evidence_path).unlink()
                except OSError:
                    pass
            res["detection"]["image"]["storage_uri"] = None
        if not keep_scene:
            res.pop("_scene", None)
        incidents = res["incidents_created"] + res["incidents_updated"]
        self.delivery.submit(res["detection"] if self.send_detections else None, incidents, res["alerts"])

        fallback = {}
        if res["alerts"] and self.delivery.backend_online is False:
            for al in res["alerts"]:
                status = self.iot.send(al)
                if status:
                    fallback[al["alert_id"]] = {"iot_direct": status}
        for al in res["alerts"]:
            if self.buzzer.trigger(al):
                fallback.setdefault(al["alert_id"], {})["local_buzzer"] = "sent"
        res["fallback"] = fallback
        return res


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
        res = service.analyze(data, image_id, device_id, captured_at, storage_uri, zone_id)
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
    app.extensions["safesite_ia"] = service
    origins = service.cfg.get("cors_allowed_origins", ["*"])

    @app.after_request
    def cors(resp):
        """Autorise le dashboard Fullstack (autre port / autre machine) à appeler le service IA."""
        origin = request.headers.get("Origin")
        if origin and ("*" in origins or origin in origins):
            resp.headers["Access-Control-Allow-Origin"] = "*" if "*" in origins else origin
            resp.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
            resp.headers["Access-Control-Allow-Headers"] = "Content-Type, Authorization"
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

    cfg = json.loads(Path(args.config).read_text(encoding="utf-8"))
    if args.model:
        cfg["model_path"] = args.model
    if args.backend:
        cfg.setdefault("backend", {})["base_url"] = args.backend
    service = IAService(cfg)
    service.pipeline.detector.warmup()
    app = create_app(service)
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
