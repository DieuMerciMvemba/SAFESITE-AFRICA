"""Routes du moteur de séquence, sous /api/v1/ia/sop.

  GET  /procedures                  identifiants des règles chargées
  POST /sessions                    {procedure_id, device_id, actor_id, zone_id?}
  GET  /sessions?device_id=         sessions connues
  GET  /sessions/<id>               état détaillé
  POST /sessions/<id>/actions       {action, actor_id, step_id?, precondition?, reason?}

Le service IA n'authentifie pas les utilisateurs : un appel est « opérateur », sauf
s'il porte l'en-tête X-Supervisor-Key égal à SAFESITE_SOP_SUPERVISOR_KEY. Sans
cette variable, aucune action de superviseur n'est possible.
"""
from __future__ import annotations

import hmac
import os

from flask import Blueprint, jsonify, request

from pole_ia.core.contracts import utc_now_iso
from pole_ia.sop.engine import OPERATOR, SUPERVISOR, Actor
from pole_ia.sop.manager import SessionError

HTTP_CODES = {"SESSION_NOT_FOUND": 404, "PROCEDURE_NOT_FOUND": 404, "SESSION_ALREADY_ACTIVE": 409,
              "UNKNOWN_ACTION": 400, "INVALID_PAYLOAD": 400, "FORBIDDEN": 403, "UNKNOWN_DEVICE": 422}


def create_sop_blueprint(service) -> Blueprint:
    bp = Blueprint("safesite_sop", __name__, url_prefix="/api/v1/ia/sop")
    manager = service.sop
    known = set(service.cfg.get("known_devices", []))

    def error(code: str, message: str):
        return jsonify({"success": False, "error": {"code": code, "message": message, "details": None},
                        "timestamp": utc_now_iso()}), HTTP_CODES.get(code, 400)

    @bp.errorhandler(SessionError)
    def session_error(exc):
        return error(exc.code, str(exc))

    def body_and_actor():
        body = request.get_json(silent=True)
        if not isinstance(body, dict) or not isinstance(body.get("actor_id"), str) or not body["actor_id"]:
            raise SessionError("INVALID_PAYLOAD", "Corps JSON avec 'actor_id' attendu.")
        for key in ("procedure_id", "device_id", "zone_id", "action", "step_id", "precondition", "reason"):
            if body.get(key) is not None and not isinstance(body[key], str):
                raise SessionError("INVALID_PAYLOAD", f"'{key}' doit être une chaîne.")
        sent = request.headers.get("X-Supervisor-Key")
        role = OPERATOR
        if sent is not None:
            expected = os.environ.get("SAFESITE_SOP_SUPERVISOR_KEY", "")
            if not expected or not hmac.compare_digest(sent.encode(), expected.encode()):
                raise SessionError("FORBIDDEN", "Clé superviseur invalide.")
            role = SUPERVISOR
        return body, Actor(body["actor_id"], role)

    def reply(session, result, status=200):
        return jsonify({"success": True, "accepted": result.accepted, "reason": result.reason,
                        "events": result.events, "session": session.to_dict(),
                        "timestamp": utc_now_iso()}), status

    @bp.get("/procedures")
    def procedures():
        return jsonify({"success": True, "procedures": manager.procedures(), "timestamp": utc_now_iso()})

    @bp.post("/sessions")
    def open_session():
        body, actor = body_and_actor()
        device_id = body.get("device_id")
        if not device_id:
            raise SessionError("INVALID_PAYLOAD", "'device_id' est obligatoire.")
        if known and device_id not in known:
            raise SessionError("UNKNOWN_DEVICE", f"Dispositif non déclaré : {device_id}.")
        try:
            zone = service.pipeline.zone_for(body.get("zone_id"), device_id)
            session, result = manager.open(body.get("procedure_id") or "", device_id, zone.site_id,
                                           zone.zone_id, actor)
        except SessionError:
            raise
        except ValueError as exc:
            raise SessionError("INVALID_PAYLOAD", str(exc)) from exc
        return reply(session, result, 201)

    @bp.get("/sessions")
    def list_sessions():
        device_id = request.args.get("device_id")
        rows = [s.to_dict() for s in list(manager.sessions.values())
                if not device_id or s.device_id == device_id]
        return jsonify({"success": True, "sessions": rows, "timestamp": utc_now_iso()})

    @bp.get("/sessions/<session_id>")
    def get_session(session_id):
        return jsonify({"success": True, "session": manager.get(session_id).to_dict(),
                        "timestamp": utc_now_iso()})

    @bp.post("/sessions/<session_id>/actions")
    def act(session_id):
        body, actor = body_and_actor()
        result = manager.act(session_id, body.get("action"), actor, body.get("step_id"),
                             body.get("precondition"), body.get("reason"))
        return reply(manager.get(session_id), result)

    return bp
