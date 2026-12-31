"""API /api/v1/ia/sop, avec la vraie application Flask et le vrai modèle."""
import json
from pathlib import Path

import pytest

from pole_ia.service.server import IAService, create_app, load_service_config
from pole_ia.tests.test_sop_engine import procedure

POLE_IA = Path(__file__).resolve().parents[1]
DEVICE = "safesite-device-001"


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
    return create_app(IAService(cfg))


def test_session_over_http_and_events_queued(app):
    client = app.test_client()
    assert client.get("/api/v1/ia/sop/procedures").get_json()["procedures"] == ["T-EXC"]
    created = client.post("/api/v1/ia/sop/sessions",
                          json={"procedure_id": "T-EXC", "device_id": DEVICE, "actor_id": "op"})
    assert created.status_code == 201
    session_id = created.get_json()["session"]["session_id"]
    url = f"/api/v1/ia/sop/sessions/{session_id}/actions"

    def act(headers=None, **body):
        return client.post(url, json={"actor_id": "op", **body}, headers=headers or {}).get_json()

    for name in created.get_json()["session"]["missing_preconditions"]:
        assert act(action="confirm_precondition", precondition=name)["accepted"]
    act(action="report_step", step_id="T-E01")
    act(action="report_step", step_id="T-E02")
    act(action="report_step", step_id="T-E03")
    assert not act(action="approve", step_id="T-E03")["accepted"]
    wrong = client.post(url, json={"actor_id": "x", "action": "approve", "step_id": "T-E03"},
                        headers={"X-Supervisor-Key": "faux"})
    assert wrong.status_code == 403
    assert act({"X-Supervisor-Key": "cle-test"}, action="approve", step_id="T-E03")["accepted"]
    assert act(action="report_step", step_id="T-E04")["session"]["status"] == "completed"
    assert app.extensions["safesite_ia"].delivery.counts()["pending"]["sop_events"] >= 10
    assert client.get("/api/v1/ia/sop/sessions/inconnue").status_code == 404


def test_real_image_without_helmet_suspends_the_procedure(app):
    """Trois images réelles sans casque analysées par le modèle : la session est suspendue."""
    client = app.test_client()
    session_id = client.post("/api/v1/ia/sop/sessions", json={
        "procedure_id": "T-EXC", "device_id": DEVICE, "actor_id": "op"}).get_json()["session"]["session_id"]
    image = (POLE_IA / "test" / "sans casque.png").read_bytes()
    seen = []
    for k in range(3):
        service = app.extensions["safesite_ia"]
        res = service.analyze(image, f"00000000-0000-4000-8000-00000000000{k}", DEVICE,
                              "2026-12-31T10:00:00Z", None, None)
        seen += [e for e in res["sop_events"] if e["event_type"] == "ppe_violation"]
    assert [e["details"]["epi"] for e in seen].count("casque") == 1
    assert seen[0]["evidence"]["detection_id"]
    state = client.get(f"/api/v1/ia/sop/sessions/{session_id}").get_json()["session"]
    assert "casque" in state["ppe_violations"]
