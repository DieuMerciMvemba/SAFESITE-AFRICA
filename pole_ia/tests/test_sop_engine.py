"""Moteur de séquence SOP. Procédure inventée : aucun texte interne dans le dépôt."""
import json
from types import SimpleNamespace

import pytest

from pole_ia.sop.engine import (ABORTED, COMPLETED, IN_PROGRESS, SUPERVISOR, Actor, SequenceEngine,
                                Session, build_session, ppe_states)
from pole_ia.sop.manager import SessionError, SopManager

OP, SUP = Actor("ouvrier-1"), Actor("chef-1", SUPERVISOR)


def step(n, detection="camera", hold=False, **extra):
    return {"id": f"T-E{n:02d}", "ordre": n, "texte": f"Geste inventé {n}", "detection": detection,
            "epi_requis": ["casque", "gilet_haute_visibilite", "chaussures_securite"],
            "point_arret": hold, **extra}


def procedure(*steps):
    return {"id": "T-EXC", "titre": "Fouille d'essai", "statut_validation": "a_valider",
            "preconditions": {"epi_base": ["casque", "gilet_haute_visibilite", "chaussures_securite"],
                              "toolbox_meeting": True, "consignes_prealables": ["consigne"]},
            "etapes": list(steps) or [step(1, "checklist"), step(2), step(3, hold=True), step(4)]}


def open_session(proc=None, profile=None):
    engine = SequenceEngine()
    session = build_session(proc or procedure(), "dev-1", "site-001", "zone-chantier", profile)
    engine.start(session, OP)
    return engine, session


def ready(engine, session):
    for name in session.missing_preconditions():
        assert engine.confirm_precondition(session, name, OP).accepted
    assert session.status == IN_PROGRESS


def see(engine, session, helmet="present", vest="present", frames=3, start=100.0):
    events = []
    for k in range(frames):
        events += engine.observe_ppe(session, {"helmet": helmet, "safety_vest": vest}, start + k).events
    return events


def types(events):
    return [e["event_type"] for e in events]


def test_nothing_happens_before_preconditions():
    engine, session = open_session()
    assert session.missing_preconditions() == [
        "toolbox_meeting", "consignes_prealables", "epi:casque", "epi:gilet_haute_visibilite",
        "epi:chaussures_securite"]
    result = engine.report_step(session, "T-E01", OP)
    assert not result.accepted and types(result.events) == ["step_out_of_order"]
    assert session.steps[0].state == "pending"


def test_full_run_with_hold_point():
    engine, session = open_session()
    ready(engine, session)
    assert engine.report_step(session, "T-E01", OP).accepted
    assert engine.report_step(session, "T-E02", OP).accepted
    assert types(engine.report_step(session, "T-E03", OP).events) == ["step_completed", "approval_requested"]
    blocked = engine.report_step(session, "T-E04", OP)
    assert not blocked.accepted and types(blocked.events) == ["hold_point_violation"]
    assert blocked.events[0]["risk"]["level"] == "CRITICAL"
    assert not engine.approve(session, "T-E03", OP).accepted          # l'opérateur ne peut pas
    assert types(engine.approve(session, "T-E03", SUP).events) == ["step_approved"]
    assert types(engine.report_step(session, "T-E04", OP).events) == ["step_completed", "session_completed"]
    assert session.status == COMPLETED
    assert not engine.report_step(session, "T-E04", OP).accepted


def test_hold_point_before_the_step():
    engine, session = open_session(procedure(step(1), step(2, hold=True, arret="avant")))
    ready(engine, session)
    assert "approval_requested" in types(engine.report_step(session, "T-E01", OP).events)
    refused = engine.report_step(session, "T-E02", OP)
    assert not refused.accepted and types(refused.events) == ["hold_point_violation"]
    assert engine.approve(session, "T-E02", SUP).accepted
    assert engine.report_step(session, "T-E02", OP).accepted
    assert session.status == COMPLETED


def test_rejected_step_must_be_redone():
    engine, session = open_session(procedure(step(1, hold=True), step(2)))
    ready(engine, session)
    engine.report_step(session, "T-E01", OP)
    assert not engine.reject(session, "T-E01", SUP, " ").accepted
    assert types(engine.reject(session, "T-E01", SUP, "profondeur insuffisante").events) == ["step_rejected"]
    assert session.current_step().state == "active"
    assert engine.report_step(session, "T-E01", OP).accepted


def test_skipped_steps_are_reported_and_waiver_is_controlled():
    engine, session = open_session()
    ready(engine, session)
    jump = engine.report_step(session, "T-E04", OP)
    assert not jump.accepted
    assert jump.events[0]["details"]["etapes_sautees"] == ["T-E01", "T-E02", "T-E03"]
    assert not engine.waive(session, "T-E01", OP, "inutile").accepted
    assert not engine.waive(session, "T-E02", SUP, "inutile").accepted    # pas l'étape courante
    assert types(engine.waive(session, "T-E01", SUP, "déjà fait hier").events) == ["step_waived"]
    engine.report_step(session, "T-E02", OP)
    assert not engine.waive(session, "T-E03", SUP, "pressé").accepted     # point d'arrêt


def test_camera_cannot_validate_a_checklist_step():
    engine, session = open_session()
    ready(engine, session)
    results = [engine.observe_step(session, "T-E01", 0.95, 10.0 + k) for k in range(3)]
    assert not any(r.accepted for r in results) and session.steps[0].state == "active"
    engine.report_step(session, "T-E01", OP)
    results = [engine.observe_step(session, "T-E02", 0.95, 20.0 + k) for k in range(3)]
    assert [r.accepted for r in results] == [False, False, True]
    assert results[-1].events[0]["source"] == "camera"


def test_camera_step_needs_consecutive_confident_frames():
    engine, session = open_session(procedure(step(1)))
    ready(engine, session)
    for now, confidence in ((1, 0.9), (2, 0.9), (3, 0.2), (4, 0.9), (20, 0.9), (21, 0.9)):
        assert not engine.observe_step(session, "T-E01", confidence, now).accepted
    assert engine.observe_step(session, "T-E01", 0.9, 22).accepted


def test_camera_satisfies_ppe_and_missing_helmet_suspends():
    engine, session = open_session()
    see(engine, session)
    assert session.preconditions["epi:casque"] == "camera"
    ready(engine, session)
    assert see(engine, session, helmet="missing", frames=2, start=200) == []
    assert types(see(engine, session, helmet="missing", frames=1, start=202)) == ["ppe_violation"]
    assert not engine.report_step(session, "T-E01", OP).accepted
    assert not engine.confirm_precondition(session, "epi:casque", OP).accepted
    assert see(engine, session, helmet="unknown", start=210) == []        # inconnu ne lève rien
    assert types(see(engine, session, start=220)) == ["ppe_restored"]
    assert engine.report_step(session, "T-E01", OP).accepted


def test_supervisor_can_lift_a_false_ppe_alert():
    engine, session = open_session()
    ready(engine, session)
    see(engine, session, vest="missing")
    result = engine.confirm_precondition(session, "epi:gilet_haute_visibilite", SUP)
    assert types(result.events) == ["ppe_restored", "precondition_confirmed"]
    assert session.ppe_violations == []


def test_unknown_is_never_missing():
    engine, session = open_session()
    assert see(engine, session, helmet="unknown", vest="unknown", frames=10) == []
    assert session.ppe_violations == []


def test_one_person_without_helmet_is_enough():
    def person(helmet, vest="present"):
        return SimpleNamespace(helmet=SimpleNamespace(state=helmet),
                               safety_vest=SimpleNamespace(state=vest))

    assert ppe_states([]) == {"helmet": "unknown", "safety_vest": "unknown"}
    assert ppe_states([person("present"), person("missing")])["helmet"] == "missing"
    assert ppe_states([person("present"), person("unknown")])["helmet"] == "unknown"


def test_profile_overrides_generated_rules():
    _, session = open_session(profile={"etapes": {"T-E03": {"point_arret": False}}})
    assert not session.steps[2].point_arret
    with pytest.raises(ValueError):
        open_session(profile={"etapes": {"T-E99": {"point_arret": False}}})


def test_session_survives_a_restart(tmp_path):
    (tmp_path / "rules" / "procedures").mkdir(parents=True)
    (tmp_path / "rules" / "procedures" / "T-EXC.json").write_text(json.dumps(procedure()), encoding="utf-8")
    events = []
    manager = SopManager(tmp_path / "rules", tmp_path / "state", on_events=events.extend)
    session, _ = manager.open("T-EXC", "dev-1", "site-001", None, OP)
    with pytest.raises(SessionError):
        manager.open("T-EXC", "dev-1", "site-001", None, OP)
    with pytest.raises(SessionError):
        manager.open("../T-EXC", "dev-2", "site-001", None, OP)

    reloaded = SopManager(tmp_path / "rules", tmp_path / "state")
    again = reloaded.get(session.session_id)
    assert isinstance(again, Session) and again.to_dict() == session.to_dict()
    assert types(events)[0] == "session_started"
    reloaded.act(session.session_id, "abort", SUP, reason="orage")
    assert reloaded.get(session.session_id).status == ABORTED
    assert reloaded.active_for("dev-1") is None
