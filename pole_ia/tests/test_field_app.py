"""Parcours terrain complet sur la vraie application Flask (détecteur remplacé)."""
import io
import json

import cv2
import pytest

from pole_ia.service.server import IAService, create_app, load_service_config
from pole_ia.tests.helpers import FakeDetector, noise_image, raw
from pole_ia.tests.test_sop_engine import procedure

SUP = {"X-Supervisor-Key": "cle-test"}
API = "/api/v1/ia/field"
PERSON = raw("person", 0.9, (100, 50, 300, 470))


@pytest.fixture
def app(tmp_path, monkeypatch):
    (tmp_path / "rules" / "procedures").mkdir(parents=True)
    (tmp_path / "rules" / "procedures" / "T-EXC.json").write_text(json.dumps(procedure()), encoding="utf-8")
    monkeypatch.setenv("SAFESITE_SOP_RULES_DIR", str(tmp_path / "rules"))
    monkeypatch.setenv("SAFESITE_SOP_SUPERVISOR_KEY", "cle-test")
    cfg = load_service_config(load_dotenv=False)
    cfg["backend"]["enabled"] = False
    cfg["delivery"]["outbox_dir"] = str(tmp_path / "outbox")
    cfg["images"] = {"storage_dir": str(tmp_path / "storage"), "upload_to_backend": "none"}
    service = IAService(cfg)
    service.pipeline.detector = FakeDetector()
    return create_app(service)


def jpg():
    return (io.BytesIO(cv2.imencode(".jpg", noise_image())[1].tobytes()), "p.jpg")


def test_full_intervention(app):
    client = app.test_client()
    detector = app.extensions["safesite_ia"].pipeline.detector
    new = {"procedure_id": "T-EXC", "site": "S", "technicien": "T", "matricule": "M1"}
    assert client.post(f"{API}/tasks", json=new).status_code == 403
    task = client.post(f"{API}/tasks", json=new, headers=SUP).get_json()["task"]
    url, tech = f"{API}/tasks/{task['id']}", {"X-Task-Code": task["code"]}

    assert client.get(url, headers={"X-Task-Code": "AAAAAAAA"}).status_code == 403
    assert "code" not in client.get(f"{API}/mine", headers=tech).get_json()["task"]

    def step(n, headers=tech, photo=True):
        data = {"photo": jpg()} if photo else {}
        return client.post(f"{url}/steps/T-E0{n}", data=data, headers=headers)

    assert step(1).status_code == 409                                   # sécurité pas faite
    risks = {k: True for k in task["questions"]}
    assert client.post(f"{url}/risks", json={"answers": {}}, headers=tech).status_code == 409
    assert client.post(f"{url}/risks", json={"answers": risks}, headers=tech).status_code == 200
    # Casque et gilet : pas de déclaration sur l'honneur.
    assert client.post(f"{url}/preconditions", json={"name": "epi:casque"}, headers=tech).status_code == 409
    for name in list(task["preconditions"]):
        who = SUP if name in ("epi:casque", "epi:gilet_haute_visibilite") else tech
        assert client.post(f"{url}/preconditions", json={"name": name}, headers=who).status_code == 200

    assert step(2).status_code == 409                                   # on ne saute pas d'étape
    assert step(1, photo=False).status_code == 400
    bad = client.post(f"{url}/steps/T-E01", data={"photo": (io.BytesIO(b"texte"), "a.jpg")}, headers=tech)
    assert bad.status_code == 415
    detector.detections = [PERSON, raw("no_helmet", 0.9, (160, 55, 240, 135))]   # sans casque
    refused = step(1)
    assert refused.status_code == 409 and "sans casque" in refused.get_json()["message"]
    detector.detections = []
    assert step(1).status_code == 200
    assert step(2).status_code == 200
    assert step(3).status_code == 200                                   # point d'arrêt
    assert step(4).status_code == 409
    approve = {"action": "approve", "step_id": "T-E03"}
    assert client.post(f"{url}/decision", json=approve, headers=tech).status_code == 403
    assert client.post(f"{url}/decision", json=approve, headers=SUP).status_code == 200
    assert step(4).get_json()["task"]["etat"] == "depart"

    final = client.post(f"{url}/departure", data={"photo": jpg(), "signature": "T"}, headers=tech)
    done = final.get_json()["task"]
    assert done["etat"] == "a_valider"
    photo_id = done["depart"]["photo"]
    assert client.get(f"{url}/photos/{photo_id}").status_code == 403
    assert client.get(f"{url}/photos/{photo_id}", headers=tech).data.startswith(b"\xff\xd8")

    assert client.post(f"{url}/review", json={"verdicts": {}}, headers=SUP).status_code == 400
    verdicts = {s["id"]: "pass" for s in done["etapes"]}
    verdicts["T-E02"] = "fail"
    closed = client.post(f"{url}/review", json={"verdicts": verdicts}, headers=SUP).get_json()["task"]
    assert closed["cloture"]["resultat"] == "non_conforme"
    assert app.extensions["safesite_ia"].delivery.counts()["pending"]["sop_events"] >= 10


def test_screens_and_demo_procedure(app, monkeypatch):
    client = app.test_client()
    for page in ("/terrain/", "/terrain/superviseur", "/terrain/tech.js"):
        assert client.get(page).status_code == 200
    assert "default-src 'self'" in client.get("/terrain/").headers["Content-Security-Policy"]
    assert client.get("/terrain/..%2Ffield_api.py").status_code == 404
    app.extensions["safesite_ia"].sop.rules_dir = app.extensions["safesite_ia"].sop.rules_dir / "vide"
    listed = client.get(f"{API}/procedures", headers=SUP).get_json()["procedures"]
    assert [p["id"] for p in listed] == ["DEMO-EXCAVATION"]
