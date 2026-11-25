"""
Tests unitaires du cœur métier (sans modèle ONNX).

    python -m unittest discover -s pole_ia/tests -t .
"""

import copy
import unittest

from pole_ia.core.alert_engine import AlertEngine
from pole_ia.core.contracts import (AlertRequest, BBox, ContractError, DetectedObject, Detection,
                                    ImageRef, ModelInfo, Risk, new_uuid, risk_level_from_score,
                                    utc_now_iso, validate_alert_dict, validate_detection_dict,
                                    validate_incident_dict)
from pole_ia.core.detector import RawDetection
from pole_ia.core.risk_engine import RiskEngine
from pole_ia.core.rule_engine import (CONFIRMED, NEEDS_VERIFICATION, PENDING, RuleEngine, ZoneContext,
                                      evaluate_condition)
from pole_ia.core.spatial import SpatialAnalyzer


def raw(name, conf, box):
    return RawDetection(0, name, name, conf, box)


CONSTRUCTION = ZoneContext("site-001", "zone-chantier", "CONSTRUCTION", ["helmet", "safety_vest"])
OFFICE = ZoneContext("site-001", "zone-bureau", "OFFICE", [])
PERSON = (100, 100, 200, 400)            # tête = y 100..190, torse = y 145..325
HELMET_ON_HEAD = (120, 95, 180, 140)
BARE_HEAD = (125, 100, 175, 150)
VEST_ON_TORSO = (110, 160, 190, 300)


def make_detection():
    return Detection(
        device_id="safesite-device-001",
        image=ImageRef(new_uuid(), utc_now_iso(), 640, 480, "images/x.jpg"),
        model=ModelInfo("safesite_yolov8n_onnx", "1.0", 42),
        detections=[DetectedObject(5, "person", 0.9, BBox(10, 10, 100, 300),
                                   {"helmet": "missing", "safety_vest": "present"})],
    ).to_dict()


# ---------------------------------------------------------------------------
class TestContracts(unittest.TestCase):
    def test_levels_boundaries(self):
        expected = {0: "INFO", 24: "INFO", 25: "MEDIUM", 49: "MEDIUM", 50: "HIGH",
                    74: "HIGH", 75: "CRITICAL", 100: "CRITICAL"}
        for score, level in expected.items():
            self.assertEqual(risk_level_from_score(score), level)
        with self.assertRaises(ContractError):
            risk_level_from_score(101)

    def test_valid_detection_roundtrip(self):
        validate_detection_dict(make_detection())

    def test_invalid_confidence_rejected(self):
        d = make_detection()
        d["detections"][0]["confidence"] = 1.2
        with self.assertRaises(ContractError):
            validate_detection_dict(d)

    def test_bbox_outside_image_rejected(self):
        d = make_detection()
        d["detections"][0]["bbox"]["x_max"] = 9999
        with self.assertRaises(ContractError):
            validate_detection_dict(d)

    def test_bad_ppe_value_rejected(self):
        d = make_detection()
        d["detections"][0]["attributes"]["helmet"] = "absent"
        with self.assertRaises(ContractError):
            validate_detection_dict(d)

    def test_missing_field_rejected(self):
        d = make_detection()
        del d["processing_status"]
        with self.assertRaises(ContractError):
            validate_detection_dict(d)

    def test_failed_requires_error(self):
        d = make_detection()
        d["processing_status"] = "failed"
        with self.assertRaises(ContractError):
            validate_detection_dict(d)

    def test_risk_level_must_match_score(self):
        with self.assertRaises(ContractError):
            Risk(score=82, level="HIGH", rule_id="HSE-PPE-001").validate()

    def test_alert_unknown_channel(self):
        with self.assertRaises(ContractError):
            AlertRequest(new_uuid(), "dev", "HIGH", ["sms"], "msg").to_dict()


# ---------------------------------------------------------------------------
class TestSpatial(unittest.TestCase):
    def setUp(self):
        self.sa = SpatialAnalyzer()

    def person(self, dets, **kw):
        scene = self.sa.analyze(dets, (640, 480), **kw)
        return scene.persons

    def test_helmet_present(self):
        p = self.person([raw("person", 0.9, PERSON), raw("helmet", 0.8, HELMET_ON_HEAD)])[0]
        self.assertEqual(p.helmet.state, "present")

    def test_helmet_missing_from_bare_head(self):
        p = self.person([raw("person", 0.9, PERSON), raw("no_helmet", 0.7, BARE_HEAD)])[0]
        self.assertEqual(p.helmet.state, "missing")
        self.assertAlmostEqual(p.helmet.confidence, 0.7)

    def test_no_information_is_unknown_not_missing(self):
        p = self.person([raw("person", 0.9, PERSON)])[0]
        self.assertEqual(p.helmet.state, "unknown")
        self.assertEqual(p.safety_vest.state, "unknown")

    def test_helmet_held_in_hand_not_associated(self):
        p = self.person([raw("person", 0.9, PERSON), raw("helmet", 0.9, (150, 300, 195, 340))])[0]
        self.assertEqual(p.helmet.state, "unknown")

    def test_vest_present(self):
        p = self.person([raw("person", 0.9, PERSON), raw("safety_vest", 0.8, VEST_ON_TORSO)])[0]
        self.assertEqual(p.safety_vest.state, "present")

    def test_strongest_clue_wins(self):
        p = self.person([raw("person", 0.9, PERSON), raw("helmet", 0.5, HELMET_ON_HEAD),
                         raw("no_helmet", 0.8, BARE_HEAD)])[0]
        self.assertEqual(p.helmet.state, "missing")

    def test_too_small_person_is_unknown(self):
        p = self.person([raw("person", 0.9, (10, 10, 30, 40)), raw("no_helmet", 0.9, (12, 10, 28, 18))])[0]
        self.assertTrue(p.too_small)
        self.assertEqual(p.helmet.state, "unknown")

    def test_restricted_area(self):
        areas = [{"area_id": "a1", "polygon": [[0, 0.5], [1, 0.5], [1, 1], [0, 1]]}]
        p = self.person([raw("person", 0.9, PERSON)], restricted_areas=areas)[0]
        self.assertEqual(p.restricted_areas, ["a1"])   # pieds à y=400 > 240

    def test_near_vehicle(self):
        p = self.person([raw("person", 0.9, PERSON), raw("vehicle", 0.9, (230, 200, 400, 400))])[0]
        self.assertTrue(p.near_vehicle)

    def test_orphan_bare_head_creates_subject(self):
        persons = self.person([raw("no_helmet", 0.85, (300, 50, 360, 120))])
        self.assertEqual(len(persons), 1)
        self.assertTrue(persons[0].inferred)
        self.assertEqual(persons[0].helmet.state, "missing")


# ---------------------------------------------------------------------------
class TestRuleEngine(unittest.TestCase):
    def setUp(self):
        self.engine = RuleEngine()
        self.sa = SpatialAnalyzer()

    def scene(self, head_conf=0.8):
        return self.sa.analyze([raw("person", 0.9, PERSON), raw("no_helmet", head_conf, BARE_HEAD),
                                raw("safety_vest", 0.9, VEST_ON_TORSO)], (640, 480))

    def helmet(self, matches):
        return [m for m in matches if m.incident_type == "missing_helmet"]

    def test_condition_logic(self):
        flags = {"A": 1.0, "B": 1.0}
        self.assertTrue(evaluate_condition({"all": ["A", {"not": "C"}]}, flags))
        self.assertTrue(evaluate_condition({"any": ["C", "B"]}, flags))
        self.assertFalse(evaluate_condition({"all": ["A", "C"]}, flags))

    def test_three_frames_needed(self):
        statuses = []
        for t in (0.0, 1.0, 2.0):
            m = self.helmet(self.engine.evaluate(self.scene(), CONSTRUCTION, "dev", now=t))[0]
            statuses.append(m.status)
        self.assertEqual(statuses, [PENDING, PENDING, CONFIRMED])

    def test_gap_resets_sequence(self):
        for t in (0.0, 1.0):
            self.engine.evaluate(self.scene(), CONSTRUCTION, "dev", now=t)
        m = self.helmet(self.engine.evaluate(self.scene(), CONSTRUCTION, "dev", now=30.0))[0]
        self.assertEqual(m.confirmed_frames, 1)

    def test_single_image_mode(self):
        m = self.helmet(self.engine.evaluate(self.scene(), CONSTRUCTION, "dev", now=0,
                                             temporal_confirmation=False))[0]
        self.assertEqual(m.status, CONFIRMED)

    def test_low_confidence_needs_verification(self):
        m = self.helmet(self.engine.evaluate(self.scene(0.45), CONSTRUCTION, "dev", now=0,
                                             temporal_confirmation=False))[0]
        self.assertEqual(m.status, NEEDS_VERIFICATION)

    def test_office_zone_no_ppe_rule(self):
        matches = self.engine.evaluate(self.scene(), OFFICE, "dev", now=0, temporal_confirmation=False)
        self.assertEqual(self.helmet(matches), [])

    def test_vest_present_no_vest_incident(self):
        matches = self.engine.evaluate(self.scene(), CONSTRUCTION, "dev", now=0, temporal_confirmation=False)
        self.assertFalse(any(m.incident_type == "missing_safety_vest" for m in matches))


# ---------------------------------------------------------------------------
class TestRiskEngine(unittest.TestCase):
    def setUp(self):
        self.rules = RuleEngine()
        self.risk = RiskEngine()
        self.sa = SpatialAnalyzer()

    def assess(self, dets, zone=CONSTRUCTION):
        scene = self.sa.analyze(dets, (640, 480))
        matches = self.rules.evaluate(scene, zone, "dev", now=0, temporal_confirmation=False)
        return {a.match.incident_type: a for a in self.risk.assess_all(matches, zone)}

    def test_missing_helmet_construction_is_75(self):
        a = self.assess([raw("person", 0.9, PERSON), raw("no_helmet", 0.8, BARE_HEAD),
                         raw("safety_vest", 0.9, VEST_ON_TORSO)])["missing_helmet"]
        self.assertEqual(a.score, 75)            # 60 base + 15 zone chantier (Document 08)
        self.assertEqual(a.level, "CRITICAL")

    def test_near_vehicle_aggravates(self):
        a = self.assess([raw("person", 0.9, PERSON), raw("no_helmet", 0.8, BARE_HEAD),
                         raw("safety_vest", 0.9, VEST_ON_TORSO),
                         raw("vehicle", 0.9, (230, 200, 400, 400))])["missing_helmet"]
        self.assertEqual(a.score, 95)            # +20 proximité engin

    def test_multi_hazard_and_clamp(self):
        res = self.assess([raw("person", 0.9, PERSON), raw("no_helmet", 0.8, BARE_HEAD),
                           raw("no_safety_vest", 0.8, VEST_ON_TORSO),
                           raw("vehicle", 0.9, (230, 200, 400, 400))])
        self.assertEqual(res["missing_helmet"].score, 100)        # 60+15+20+10 → plafonné
        self.assertEqual(res["missing_safety_vest"].score, 95)    # 50+15+20+10

    def test_score_always_in_bounds(self):
        for a in self.assess([raw("person", 0.9, PERSON), raw("no_helmet", 0.8, BARE_HEAD)]).values():
            self.assertTrue(0 <= a.score <= 100)


# ---------------------------------------------------------------------------
class TestAlertEngine(unittest.TestCase):
    def setUp(self):
        self.rules = RuleEngine()
        self.risk = RiskEngine()
        self.alerts = AlertEngine()
        self.sa = SpatialAnalyzer()

    def run_frame(self, now, head_conf=0.8, zone=CONSTRUCTION):
        scene = self.sa.analyze([raw("person", 0.9, PERSON), raw("no_helmet", head_conf, BARE_HEAD),
                                 raw("safety_vest", 0.9, VEST_ON_TORSO)], (640, 480))
        matches = self.rules.evaluate(scene, zone, "dev", now=now, temporal_confirmation=False)
        return self.alerts.process(self.risk.assess_all(matches, zone), make_detection(), zone, "dev", now)

    def test_incident_and_alert_are_contract_compliant(self):
        d = self.run_frame(0)
        self.assertEqual(len(d.incidents_created), 1)
        inc, alert = d.incidents_created[0], d.alerts[0]
        validate_incident_dict(inc)
        validate_alert_dict(alert)
        self.assertEqual(inc["risk"]["rule_id"], "HSE-PPE-001")
        self.assertEqual(alert["priority"], "CRITICAL")
        self.assertIn("local_sound", alert["channels"])
        self.assertTrue(inc["alert"]["local_alert_required"])
        self.assertEqual(inc["synchronization"]["state"], "pending")

    def test_deduplication_within_window(self):
        first = self.run_frame(0)
        second = self.run_frame(10)
        self.assertEqual(len(second.incidents_created), 0)
        self.assertEqual(len(second.alerts), 0)
        self.assertEqual(second.incidents_updated[0]["incident_id"],
                         first.incidents_created[0]["incident_id"])

    def test_new_incident_after_window(self):
        self.run_frame(0)
        later = self.run_frame(1000)
        self.assertEqual(len(later.incidents_created), 1)

    def test_low_decision_confidence_limits_channels(self):
        cfg = copy.deepcopy(self.alerts.cfg)
        self.risk.cfg["decision_confidence"]["verify_below"] = 0.99
        d = self.run_frame(0)
        self.assertEqual(d.alerts[0]["channels"], ["dashboard"])
        self.assertFalse(d.incidents_created[0]["alert"]["local_alert_required"])
        self.alerts.cfg = cfg

    def test_unavailable_channel_not_requested(self):
        self.alerts.available.discard("local_sound")
        d = self.run_frame(0)
        self.assertNotIn("local_sound", d.alerts[0]["channels"])


if __name__ == "__main__":
    unittest.main()
