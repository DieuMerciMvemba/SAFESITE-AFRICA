"""
SafeSite Africa — Pôle IA
Backend de test conforme au contrat SAFESITE-INT-001 (§6, §8.4, §10).

⚠️ Ce n'est PAS le backend officiel (responsabilité du pôle Fullstack). Il sert à :
  * tester le pôle IA de bout en bout sans attendre le Fullstack ;
  * montrer au Fullstack le comportement attendu (validation, idempotence, erreurs).

    python -m pole_ia.tools.mock_backend --port 5000 --storage ./mock_storage

Endpoints : POST /images, GET /images/<id>, POST /detections, GET /detections/<id>,
POST /incidents, GET /incidents, GET /incidents/<id>, PATCH /incidents/<id>/status,
POST /alerts, POST /devices/heartbeat, GET /health. Plus, pour simuler le dispositif :
POST /iot/alert (réception d'une alerte directe) et GET /_debug/state.
"""

from __future__ import annotations

import argparse
import sys
import threading
import uuid
from datetime import datetime
from pathlib import Path
from typing import Optional

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from flask import Flask, jsonify, request, send_file

from pole_ia.core.contracts import (INCIDENT_STATUSES, ContractError, utc_now_iso, validate_alert_dict,
                                    validate_detection_dict, validate_incident_dict)


def _err(status, code, message, details=None):
    return jsonify({"success": False, "error": {"code": code, "message": message, "details": details},
                    "timestamp": utc_now_iso()}), status


def create_mock_backend(storage: Optional[Path] = None) -> Flask:
    app = Flask("safesite_mock_backend")
    app.json.ensure_ascii = False
    lock = threading.Lock()
    db = {"images": {}, "detections": {}, "incidents": {}, "alerts": {}, "heartbeats": [],
          "iot_alerts": [], "history": {}, "requests": 0}
    app.extensions["db"] = db
    storage = Path(storage) if storage else None

    def store(kind, key, payload, validator):
        db["requests"] += 1
        if payload is None:
            return _err(400, "INVALID_PAYLOAD", "Corps JSON attendu."), None, None
        try:
            validator(payload)
        except ContractError as exc:
            return _err(400, "INVALID_PAYLOAD", "Le format de la requête est invalide.", str(exc)), None, None
        except (KeyError, TypeError) as exc:
            return _err(400, "INVALID_PAYLOAD", "Champ manquant ou mal typé.", str(exc)), None, None
        oid = payload[key]
        with lock:
            if oid in db[kind]:
                if db[kind][oid] == payload:
                    return None, oid, False                     # renvoi identique : idempotent
                if kind == "incidents":                          # mise à jour d'un incident ouvert
                    db[kind][oid] = payload
                    return None, oid, False
                return _err(409, "CONFLICT", f"{key} déjà utilisé avec un contenu différent."), None, None
            db[kind][oid] = payload
        return None, oid, True

    @app.post("/api/v1/images")
    def post_image():
        f = request.files.get("image")
        image_id, device_id, captured_at = (request.form.get(k) for k in ("image_id", "device_id", "captured_at"))
        if not (f and image_id and device_id and captured_at):
            return _err(400, "INVALID_PAYLOAD", "image, image_id, device_id et captured_at sont requis.")
        day = datetime.utcnow().strftime("%Y/%m/%d")
        ext = ".png" if (f.mimetype or "").endswith("png") else ".jpg"
        uri = f"images/{day}/{image_id}{ext}"
        data = f.read()
        if storage:
            path = storage / uri
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        with lock:
            db["images"][image_id] = {"image_id": image_id, "device_id": device_id, "captured_at": captured_at,
                                      "storage_uri": uri, "file_size_bytes": len(data), "data": data}
        return jsonify({"success": True, "image_id": image_id, "storage_uri": uri,
                        "received_at": utc_now_iso()}), 201

    @app.get("/api/v1/images/<image_id>")
    def get_image(image_id):
        img = db["images"].get(image_id)
        if not img:
            return _err(404, "NOT_FOUND", "Image introuvable.")
        if storage and (storage / img["storage_uri"]).is_file():
            return send_file(storage / img["storage_uri"])
        return app.response_class(img["data"], mimetype="image/jpeg")

    @app.post("/api/v1/detections")
    def post_detection():
        payload = request.get_json(silent=True)
        err, oid, _ = store("detections", "detection_id", payload, validate_detection_dict)
        if err:
            return err
        linked = [i for i in db["incidents"].values() if i["detection_id"] == oid]
        return jsonify({"success": True, "detection_id": oid, "processing_status": payload["processing_status"],
                        "incident_created": bool(linked),
                        "incident_id": linked[0]["incident_id"] if linked else None}), 201

    @app.get("/api/v1/detections/<detection_id>")
    def get_detection(detection_id):
        d = db["detections"].get(detection_id)
        return jsonify(d) if d else _err(404, "NOT_FOUND", "Détection introuvable.")

    @app.post("/api/v1/incidents")
    def post_incident():
        payload = request.get_json(silent=True)
        err, oid, created = store("incidents", "incident_id", payload, validate_incident_dict)
        if err:
            return err
        db["history"].setdefault(oid, [{"status": payload["status"], "at": utc_now_iso(), "by": "ia"}])
        return jsonify({"success": True, "incident_id": oid, "status": db["incidents"][oid]["status"],
                        "created_at": utc_now_iso()}), 201 if created else 200

    @app.get("/api/v1/incidents")
    def list_incidents():
        items = list(db["incidents"].values())
        q = request.args
        if q.get("status"):
            items = [i for i in items if i["status"] == q["status"]]
        if q.get("level"):
            items = [i for i in items if i["risk"]["level"] == q["level"]]
        if q.get("incident_type"):
            items = [i for i in items if i["incident_type"] == q["incident_type"]]
        if q.get("device_id"):
            items = [i for i in items if i["device_id"] == q["device_id"]]
        if q.get("from"):
            items = [i for i in items if i["timestamp"] >= q["from"]]
        if q.get("to"):
            items = [i for i in items if i["timestamp"] <= q["to"]]
        return jsonify({"success": True, "count": len(items), "items": [
            {k: i[k] for k in ("incident_id", "incident_type", "title", "status", "timestamp")} |
            {"risk": {"score": i["risk"]["score"], "level": i["risk"]["level"]}} for i in items]})

    @app.get("/api/v1/incidents/<incident_id>")
    def get_incident(incident_id):
        i = db["incidents"].get(incident_id)
        return jsonify(i | {"history": db["history"].get(incident_id, [])}) if i else \
            _err(404, "NOT_FOUND", "Incident introuvable.")

    @app.patch("/api/v1/incidents/<incident_id>/status")
    def patch_status(incident_id):
        body = request.get_json(silent=True) or {}
        if incident_id not in db["incidents"]:
            return _err(404, "NOT_FOUND", "Incident introuvable.")
        if body.get("status") not in INCIDENT_STATUSES:
            return _err(422, "INVALID_STATUS", f"Statut attendu parmi {INCIDENT_STATUSES}.")
        db["incidents"][incident_id]["status"] = body["status"]
        db["history"].setdefault(incident_id, []).append(
            {"status": body["status"], "at": utc_now_iso(), "by": body.get("updated_by"), "comment": body.get("comment")})
        return jsonify({"success": True, "incident_id": incident_id, "status": body["status"],
                        "updated_at": utc_now_iso()})

    @app.post("/api/v1/alerts")
    def post_alert():
        payload = request.get_json(silent=True)
        err, oid, _ = store("alerts", "alert_id", payload, validate_alert_dict)
        if err:
            return err
        if payload["incident_id"] not in db["incidents"]:
            del db["alerts"][oid]
            return _err(422, "UNKNOWN_INCIDENT", "L'alerte référence un incident inconnu.")
        return jsonify({"success": True, "alert_id": oid, "incident_id": payload["incident_id"],
                        "status": "queued", "channels": {c: "pending" for c in payload["channels"]}}), 202

    @app.post("/api/v1/devices/heartbeat")
    def heartbeat():
        db["heartbeats"].append(request.get_json(silent=True) or {})
        return jsonify({"success": True, "timestamp": utc_now_iso()})

    @app.get("/api/v1/health")
    def health():
        return jsonify({"status": "ok", "service": "safesite-api (mock)", "database": "ok", "ai_engine": "unknown",
                        "storage": "ok" if storage is None or storage.exists() else "error",
                        "timestamp": utc_now_iso()})

    @app.post("/iot/alert")
    def iot_alert():
        db["iot_alerts"].append(request.get_json(silent=True))
        return jsonify({"success": True, "status": "triggered"})

    @app.get("/_debug/state")
    def state():
        return jsonify({k: (len(v) if isinstance(v, (dict, list)) else v) for k, v in db.items()})

    return app


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Backend de test SafeSite (contrat SAFESITE-INT-001)")
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--port", type=int, default=5000)
    ap.add_argument("--storage", default=None, help="Dossier où enregistrer les images reçues")
    args = ap.parse_args(argv)
    create_mock_backend(Path(args.storage) if args.storage else None).run(host=args.host, port=args.port,
                                                                          threaded=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
