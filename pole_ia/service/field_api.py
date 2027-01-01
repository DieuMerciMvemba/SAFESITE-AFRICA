"""Application terrain : tâches, sécurité avant travail, étapes avec photo, validation, rapport.

Écrans : ``/terrain/`` (technicien, sur téléphone) et ``/terrain/superviseur``.
API : ``/api/v1/ia/field``. Le superviseur envoie ``X-Supervisor-Key`` (variable
``SAFESITE_SOP_SUPERVISOR_KEY``), le technicien ``X-Task-Code`` (code de sa tâche).
L'ordre des étapes et les points d'arrêt sont ceux du moteur SOP (sop/engine.py).
"""
from __future__ import annotations

import hmac
import json
import logging
import os
import re
import secrets
import threading
from pathlib import Path

from flask import Blueprint, Response, jsonify, request, send_from_directory

from pole_ia.core.contracts import new_uuid, utc_now_iso
from pole_ia.core.preprocessor import ImageError, prepare
from pole_ia.sop.engine import (ABORTED, AWAITING_PRECONDITIONS, CAMERA_PPE, COMPLETED, OPERATOR,
                                SUPERVISOR, Actor, Session, build_session, ppe_states)

log = logging.getLogger("safesite.field")

WEB = Path(__file__).parent / "field_web"
DEMO = Path(__file__).parent / "field_demo"
CODE_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"
PHOTO_PPE = {f"epi:{name}" for name in CAMERA_PPE}           # confirmés par photo, pas par case à cocher
#: Évaluation des risques avant travail. À valider par le HSE.
RISKS = {
    "meteo": "La météo permet de travailler",
    "forme": "Je suis en état de travailler",
    "electricite": "Le risque électrique est vérifié et maîtrisé",
    "chute": "Le risque de chute est vérifié et maîtrisé",
    "zone": "La zone de travail est dégagée et balisée",
}
VERDICTS = ("pass", "fail", "na")
_ID = re.compile(r"^[A-Za-z0-9_-]+$")


class FieldError(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


class FieldStore:
    """Une tâche par fichier JSON ; les photos sont rangées à côté."""

    def __init__(self, service):
        self.service = service
        self.root = Path(service.delivery.root) / "field"
        self.lock = threading.RLock()

    # ------------------------------------------------------------------ procédures
    def procedures(self) -> dict:
        folder = Path(self.service.sop.rules_dir) / "procedures"
        files = sorted(folder.glob("*.json")) or sorted(DEMO.glob("*.json"))
        found = {}
        for path in files:
            found[path.stem] = json.loads(path.read_text(encoding="utf-8"))
        return found

    # ------------------------------------------------------------------ tâches
    def path(self, task_id: str) -> Path:
        return self.root / task_id / "task.json"

    def load(self, task_id: str) -> dict:
        if not _ID.match(task_id or "") or not self.path(task_id).is_file():
            raise FieldError("Tâche inconnue.", 404)
        return json.loads(self.path(task_id).read_text(encoding="utf-8"))

    def all(self) -> list:
        tasks = [json.loads(p.read_text(encoding="utf-8")) for p in self.root.glob("*/task.json")]
        return sorted(tasks, key=lambda t: t["created_at"], reverse=True)

    def save(self, task: dict) -> None:
        path = self.path(task["id"])
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(task, ensure_ascii=False), encoding="utf-8")
        tmp.replace(path)

    def create(self, procedure_id: str, site: str, technician: str, matricule: str) -> dict:
        procedure = self.procedures().get(procedure_id)
        if procedure is None:
            raise FieldError("Procédure inconnue.", 404)
        device = os.environ.get("SAFESITE_DEVICE_ID") or self.service.camera.default_device
        session = build_session(procedure, device, self.service.pipeline.site["site_id"])
        task = {"id": new_uuid(), "code": "".join(secrets.choice(CODE_ALPHABET) for _ in range(8)),
                "created_at": utc_now_iso(), "site": site, "technicien": technician,
                "matricule": matricule,
                "consignes": procedure.get("preconditions", {}).get("consignes_prealables", []),
                "risques": None, "photo_epi": None, "etapes": {}, "depart": None, "cloture": None,
                "journal": []}
        self.apply(task, session, self.service.sop.engine.start(session, Actor(matricule)))
        return task

    @staticmethod
    def session(task: dict) -> Session:
        return Session.from_dict(json.loads(json.dumps(task["session"])))

    def apply(self, task: dict, session: Session, result) -> None:
        """Enregistre l'état du moteur, puis transmet ses événements au backend."""
        task["session"] = session.to_dict()
        task["journal"] += [{"quand": e["timestamp"], "type": e["event_type"], "message": e["message"],
                             "acteur": e.get("actor_id")} for e in result.events]
        self.save(task)
        if result.events:
            self.service.delivery.submit_sop(result.events)
        if not result.accepted:
            raise FieldError(result.reason or "Action refusée.", 409)

    # ------------------------------------------------------------------ photos et IA
    def check_photo(self, data: bytes) -> dict:
        """Refuse un fichier illisible, puis cherche casque et gilet sur la photo."""
        pipeline = self.service.pipeline
        if not data.startswith((b"\xff\xd8\xff", b"\x89PNG\r\n\x1a\n")):
            raise FieldError("Photo JPEG ou PNG attendue.", 415)
        try:
            prepared = prepare(data, pipeline.detector.input_size)
        except ImageError as exc:
            raise FieldError(f"Photo illisible : {exc}", 422) from exc
        try:
            with self.service._lock:
                raw, _ = pipeline.detector.detect(prepared)
            height, width = prepared.original.shape[:2]
            persons = pipeline.spatial.analyze(raw, (width, height)).persons
        except Exception:
            log.exception("Analyse de la photo impossible")
            return {"personnes": 0, "helmet": "unknown", "safety_vest": "unknown", "erreur": True}
        return {"personnes": len(persons), **ppe_states(persons)}

    def save_photo(self, task: dict, data: bytes) -> str:
        photo_id = new_uuid() + (".png" if data.startswith(b"\x89PNG") else ".jpg")
        folder = self.path(task["id"]).parent
        folder.mkdir(parents=True, exist_ok=True)
        (folder / photo_id).write_bytes(data)
        return photo_id


def state_of(task: dict) -> str:
    if task["cloture"]:
        return "cloturee"
    if task["session"]["status"] == ABORTED:
        return "interrompue"
    if task["depart"]:
        return "a_valider"
    if task["risques"] is None or task["session"]["status"] == AWAITING_PRECONDITIONS:
        return "securite"
    return "depart" if task["session"]["status"] == COMPLETED else "travail"


def view(task: dict, supervisor: bool) -> dict:
    session = task["session"]
    data = {k: task[k] for k in ("id", "created_at", "site", "technicien", "matricule", "consignes",
                                 "risques", "photo_epi", "depart", "cloture", "journal")}
    data.update(
        etat=state_of(task), procedure_id=session["procedure_id"], titre=session["titre"],
        validation_procedure=session["validation_status"], epi_manquants=session["ppe_violations"],
        preconditions=session["preconditions"], etape_courante=session["current_step_id"],
        etapes=[{**step, **task["etapes"].get(step["id"], {})} for step in session["steps"]],
        questions=RISKS)
    if supervisor:
        data["code"] = task["code"]
    return data


def create_field_blueprint(service) -> Blueprint:
    bp = Blueprint("safesite_field", __name__)
    store = FieldStore(service)
    api = "/api/v1/ia/field"

    @bp.errorhandler(FieldError)
    def field_error(exc):
        return jsonify({"success": False, "message": str(exc)}), exc.status

    def is_supervisor() -> bool:
        sent = request.headers.get("X-Supervisor-Key")
        if sent is None:
            return False
        expected = os.environ.get("SAFESITE_SOP_SUPERVISOR_KEY", "")
        if not expected:
            raise FieldError("Aucune clé superviseur configurée (SAFESITE_SOP_SUPERVISOR_KEY).", 403)
        if not hmac.compare_digest(sent.encode(), expected.encode()):
            raise FieldError("Clé superviseur invalide.", 403)
        return True

    def require_supervisor() -> None:
        if not is_supervisor():
            raise FieldError("Réservé au superviseur.", 403)

    def authorized(task_id: str):
        task = store.load(task_id)
        if is_supervisor():
            return task, True
        if not hmac.compare_digest(request.headers.get("X-Task-Code", "").upper().encode(),
                                   task["code"].encode()):
            raise FieldError("Code de tâche invalide.", 403)
        return task, False

    def still_open(task: dict) -> None:
        if task["depart"] or task["cloture"]:
            raise FieldError("La tâche est déjà terminée.", 409)

    def text_field(body, name: str, maximum: int = 200, required: bool = True) -> str:
        value = body.get(name, "")
        if not isinstance(value, str) or len(value) > maximum or (required and not value.strip()):
            raise FieldError(f"Champ « {name} » manquant ou trop long.")
        return value.strip()

    def json_body() -> dict:
        body = request.get_json(silent=True)
        if not isinstance(body, dict):
            raise FieldError("Corps JSON attendu.")
        return body

    def photo_bytes() -> bytes:
        upload = request.files.get("photo")
        if upload is None:
            raise FieldError("Prends une photo avant de valider.")
        return upload.read()

    def reply(task: dict, supervisor: bool, **extra):
        return jsonify({"success": True, "task": view(task, supervisor), **extra})

    # ------------------------------------------------------------------ écrans
    @bp.get("/terrain/")
    @bp.get("/terrain/<name>")
    def screen(name="index.html"):
        name = "superviseur.html" if name == "superviseur" else name
        response = send_from_directory(WEB, name)
        response.headers["Content-Security-Policy"] = "default-src 'self'; img-src 'self' blob:"
        response.headers["Cache-Control"] = "no-cache"
        return response

    # ------------------------------------------------------------------ API
    @bp.get(f"{api}/procedures")
    def procedures():
        require_supervisor()
        return jsonify({"success": True, "procedures": [
            {"id": pid, "titre": p.get("titre", pid), "etapes": len(p["etapes"]),
             "statut": p.get("statut_validation", "a_valider")} for pid, p in store.procedures().items()]})

    @bp.get(f"{api}/tasks")
    def tasks():
        require_supervisor()
        return jsonify({"success": True, "tasks": [
            {"id": t["id"], "code": t["code"], "titre": t["session"]["titre"], "site": t["site"],
             "technicien": t["technicien"], "etat": state_of(t),
             "attend_accord": any(s["state"].startswith("awaiting_approval") for s in t["session"]["steps"])}
            for t in store.all()]})

    @bp.post(f"{api}/tasks")
    def create_task():
        require_supervisor()
        body = json_body()
        with store.lock:
            task = store.create(text_field(body, "procedure_id"), text_field(body, "site"),
                                text_field(body, "technicien"), text_field(body, "matricule", 40))
        return reply(task, True), 201

    @bp.get(f"{api}/mine")
    def mine():
        code = request.headers.get("X-Task-Code", "").strip().upper()
        task = next((t for t in store.all() if hmac.compare_digest(t["code"].encode(), code.encode())), None)
        if task is None:
            raise FieldError("Code de tâche inconnu.", 404)
        return reply(task, False)

    @bp.get(f"{api}/tasks/<task_id>")
    def one(task_id):
        return reply(*authorized(task_id))

    @bp.post(f"{api}/tasks/<task_id>/risks")
    def risks(task_id):
        answers = json_body().get("answers")
        with store.lock:
            task, supervisor = authorized(task_id)
            still_open(task)
            if not isinstance(answers, dict) or any(answers.get(k) is not True for k in RISKS):
                raise FieldError("Tous les points doivent être confirmés. Sinon, appelle ton superviseur.", 409)
            task["risques"] = {"quand": utc_now_iso(), "reponses": list(RISKS)}
            store.save(task)
        return reply(task, supervisor)

    @bp.post(f"{api}/tasks/<task_id>/preconditions")
    def precondition(task_id):
        name = text_field(json_body(), "name")
        with store.lock:
            task, supervisor = authorized(task_id)
            still_open(task)
            if name in PHOTO_PPE and not supervisor:
                raise FieldError("Casque et gilet se confirment avec la photo.", 409)
            session = store.session(task)
            actor = Actor("superviseur", SUPERVISOR) if supervisor else Actor(task["matricule"], OPERATOR)
            store.apply(task, session, service.sop.engine.confirm_precondition(session, name, actor))
        return reply(task, supervisor)

    @bp.post(f"{api}/tasks/<task_id>/ppe-photo")
    def ppe_photo(task_id):
        with store.lock:
            task, supervisor = authorized(task_id)
            still_open(task)
            data = photo_bytes()
            result = store.check_photo(data)
            task["photo_epi"] = {"id": store.save_photo(task, data), "ia": result, "quand": utc_now_iso()}
            session = store.session(task)
            for ppe, attribute in CAMERA_PPE.items():
                name = f"epi:{ppe}"
                if name in session.preconditions and result[attribute] == "present":
                    outcome = service.sop.engine.confirm_precondition(session, name, Actor("ia-photo"))
                    if outcome.accepted:
                        store.apply(task, session, outcome)
            store.save(task)
        return reply(task, supervisor)

    @bp.post(f"{api}/tasks/<task_id>/steps/<step_id>")
    def step(task_id, step_id):
        comment = text_field(request.form, "comment", 1000, required=False)
        with store.lock:
            task, supervisor = authorized(task_id)
            still_open(task)
            if state_of(task) != "travail":
                raise FieldError("Termine d'abord la sécurité avant travail.", 409)
            session = store.session(task)
            current = session.current_step()
            # Contrôle avant d'écrire la photo : pas de preuve rangée sur la mauvaise étape.
            if current is None or current.id != step_id or current.state != "active":
                raise FieldError("Cette étape n'est pas ouverte.", 409)
            data = photo_bytes()
            result = store.check_photo(data)
            if not supervisor and "missing" in (result["helmet"], result["safety_vest"]):
                raise FieldError("L'IA voit une personne sans casque ou sans gilet. Corrige et reprends la "
                                 "photo, ou demande au superviseur.", 409)
            task["etapes"][step_id] = {"photo": store.save_photo(task, data), "ia": result,
                                       "commentaire": comment, "quand": utc_now_iso(), "refus": None}
            actor = Actor("superviseur", SUPERVISOR) if supervisor else Actor(task["matricule"], OPERATOR)
            store.apply(task, session, service.sop.engine.report_step(session, step_id, actor))
        return reply(task, supervisor)

    @bp.post(f"{api}/tasks/<task_id>/decision")
    def decision(task_id):
        require_supervisor()
        body = json_body()
        action, reason = text_field(body, "action"), text_field(body, "reason", 500, required=False)
        with store.lock:
            task = store.load(task_id)
            still_open(task)
            session = store.session(task)
            engine, actor = service.sop.engine, Actor("superviseur", SUPERVISOR)
            step_id = body.get("step_id")
            calls = {"approve": lambda: engine.approve(session, step_id, actor),
                     "reject": lambda: engine.reject(session, step_id, actor, reason),
                     "abort": lambda: engine.abort(session, actor, reason)}
            if action not in calls:
                raise FieldError("Décision inconnue.")
            outcome = calls[action]()
            if action == "reject" and outcome.accepted:
                task["etapes"].setdefault(step_id, {})["refus"] = reason
            store.apply(task, session, outcome)
        return reply(task, True)

    @bp.post(f"{api}/tasks/<task_id>/departure")
    def departure(task_id):
        signature = text_field(request.form, "signature", 100)
        remarks = text_field(request.form, "remarks", 1000, required=False)
        with store.lock:
            task, supervisor = authorized(task_id)
            if state_of(task) != "depart":
                raise FieldError("Toutes les étapes doivent être terminées avant le départ.", 409)
            data = photo_bytes()
            result = store.check_photo(data)
            task["depart"] = {"photo": store.save_photo(task, data), "ia": result, "signature": signature,
                              "remarques": remarks, "quand": utc_now_iso()}
            store.save(task)
        return reply(task, supervisor)

    @bp.post(f"{api}/tasks/<task_id>/review")
    def review(task_id):
        require_supervisor()
        verdicts = json_body().get("verdicts")
        with store.lock:
            task = store.load(task_id)
            if state_of(task) != "a_valider":
                raise FieldError("La tâche n'attend pas de validation.", 409)
            ids = [s["id"] for s in task["session"]["steps"]]
            if not isinstance(verdicts, dict) or any(verdicts.get(i) not in VERDICTS for i in ids):
                raise FieldError("Choisis Conforme, Non conforme ou Sans objet pour chaque étape.")
            for step_id in ids:
                task["etapes"].setdefault(step_id, {})["verdict"] = verdicts[step_id]
            task["cloture"] = {"quand": utc_now_iso(),
                               "resultat": "non_conforme" if "fail" in verdicts.values() else "conforme"}
            store.save(task)
        return reply(task, True)

    @bp.get(f"{api}/tasks/<task_id>/photos/<photo_id>")
    def photo(task_id, photo_id):
        authorized(task_id)
        if not re.match(r"^[0-9a-f-]{36}\.(jpg|png)$", photo_id):
            raise FieldError("Photo inconnue.", 404)
        path = store.path(task_id).parent / photo_id
        if not path.is_file():
            raise FieldError("Photo inconnue.", 404)
        return Response(path.read_bytes(), mimetype="image/png" if photo_id.endswith("png") else "image/jpeg",
                        headers={"Cache-Control": "private, max-age=3600"})

    return bp
