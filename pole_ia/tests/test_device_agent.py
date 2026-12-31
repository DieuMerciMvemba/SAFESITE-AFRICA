"""Liaison Pi / Dashboard : commandes et adaptation des envois au backend.

Le client est un enregistreur de requêtes ; la chaîne complète a été essayée à part
sur le vrai backend.
"""
from types import SimpleNamespace

from pole_ia.service.backend_client import REJECTED, SENT, SendResult
from pole_ia.service.delivery import DeliveryManager
from pole_ia.service.device_agent import DeviceAgent
from pole_ia.sop.engine import Actor
from pole_ia.sop.manager import SopManager
from pole_ia.tests.test_sop_engine import procedure


class Recorder:
    device_id, device_secret = "pi-1", "secret"

    def __init__(self, commands=()):
        self.commands, self.posts = list(commands), []

    def get(self, path):
        return SendResult(SENT, 200, {"commands": self.commands})

    def post(self, path, body):
        self.posts.append((path, body))
        if path == "/alerts" and set(body["channels"]) - {"dashboard"}:
            return SendResult(REJECTED, 400, {})
        return SendResult(SENT, 201, {})


def make_agent(client, tmp_path, sop=None):
    buzzed = []
    service = SimpleNamespace(
        delivery=SimpleNamespace(client=client), sop=sop, triggered_channels={},
        buzzer=SimpleNamespace(enabled=True, trigger=lambda a: buzzed.append(a) or "sent"),
        iot=SimpleNamespace(enabled=False, url=None, send=lambda a: None))
    return DeviceAgent(service), buzzed


def test_alert_already_rung_locally_is_not_rung_again(tmp_path):
    client = Recorder([{"id": "a1", "type": "ALERT", "payload": {"channels": ["local_sound"], "message": "x"}}])
    agent, buzzed = make_agent(client, tmp_path)
    agent.service.triggered_channels["a1"] = {"local_sound"}
    agent.poll_commands()
    assert buzzed == [] and client.posts == [("/devices/commands/a1/ack", {"status": "SUCCEEDED"})]


def test_command_is_executed_once_even_if_the_ack_is_lost(tmp_path):
    client = Recorder([{"id": "t1", "type": "TEST_ALERT", "payload": {"channels": ["local_sound"]}}])
    agent, buzzed = make_agent(client, tmp_path)
    agent.poll_commands()
    agent.poll_commands()
    assert len(buzzed) == 1 and buzzed[0]["priority"] == "CRITICAL"


def test_supervisor_decision_from_the_dashboard(tmp_path):
    (tmp_path / "procedures").mkdir()
    import json
    (tmp_path / "procedures" / "T-EXC.json").write_text(json.dumps(procedure()), encoding="utf-8")
    manager = SopManager(tmp_path, tmp_path / "state")
    session, _ = manager.open("T-EXC", "pi-1", "site-001", None, Actor("op"))
    for name in session.missing_preconditions():
        manager.act(session.session_id, "confirm_precondition", Actor("op"), precondition=name)
    for step_id in ("T-E01", "T-E02", "T-E03"):
        manager.act(session.session_id, "report_step", Actor("op"), step_id=step_id)

    def decision(cid, action):
        return {"id": cid, "type": "SOP_ACTION", "payload": {
            "session_id": session.session_id, "action": action, "step_id": "T-E03", "actor_id": "chef"}}

    client = Recorder([decision("s1", "report_step"), decision("s2", "approve")])
    agent, _ = make_agent(client, tmp_path, manager)
    agent.poll_commands()
    assert [body["status"] for _, body in client.posts] == ["FAILED", "SUCCEEDED"]
    assert session.current_step().id == "T-E04"


def test_refused_channels_are_dropped_and_the_alert_still_arrives(tmp_path):
    client = Recorder()
    delivery = DeliveryManager(tmp_path, client, async_mode=False)
    alert = {"alert_id": "al-1", "channels": ["local_vibration", "supervisor_notification", "dashboard"]}
    delivery.submit(None, [], [alert])
    assert client.posts[-1][1]["channels"] == ["dashboard"]
    assert delivery.counts()["synced"]["alerts"] == 1


def test_incident_without_stored_image_is_resent_without_the_null_field(tmp_path):
    class Strict(Recorder):
        def post(self, path, body):
            self.posts.append((path, body))
            refused = body["evidence"].get("storage_uri", "") is None
            return SendResult(REJECTED, 400, {}) if refused else SendResult(SENT, 201, {})

    client = Strict()
    delivery = DeliveryManager(tmp_path, client, async_mode=False)
    delivery.submit(None, [{"incident_id": "i1", "evidence": {"image_id": "x", "storage_uri": None}}], [])
    assert "storage_uri" not in client.posts[-1][1]["evidence"]
    assert delivery.counts()["synced"]["incidents"] == 1
