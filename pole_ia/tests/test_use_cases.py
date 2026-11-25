"""
Tests des six cas d'usage du MVP et des situations ambiguës (Roadmap phase 3).
Le modèle est remplacé par un faux détecteur : on teste la décision HSE,
pas la vision.

    python -m unittest discover -s pole_ia/tests -t .
"""

import tempfile
import unittest
from pathlib import Path

import numpy as np

from pole_ia.core.contracts import validate_alert_dict, validate_detection_dict, validate_incident_dict
from pole_ia.core.scene_analyzer import ClipOnnxAnalyzer, SceneAnalyzer
from pole_ia.pipeline import SafeSitePipeline
from pole_ia.tests.helpers import FakeDetector, noise_image, raw

PERSON = (100, 100, 200, 400)
BARE_HEAD = (125, 100, 175, 150)
HELMET = (120, 95, 180, 140)
VEST = (110, 160, 190, 300)
NO_VEST = (110, 160, 190, 300)


class UseCaseBase(unittest.TestCase):
    zone = None   # zone par défaut du dispositif (chantier)

    def run_case(self, detections, zone=None, analyzer=None, sequence=False, frames=1):
        pipe = SafeSitePipeline(detector=FakeDetector(detections), temporal_confirmation=sequence,
                                scene_analyzer=analyzer or SceneAnalyzer())
        res = None
        for k in range(frames):
            res = pipe.process(noise_image(), zone_id=zone or self.zone, now=1000.0 + k)
        validate_detection_dict(res["detection"])
        for inc in res["incidents_created"] + res["incidents_updated"]:
            validate_incident_dict(inc)
        for al in res["alerts"]:
            validate_alert_dict(al)
        return res

    def incident(self, res, incident_type):
        found = [i for i in res["incidents_created"] if i["incident_type"] == incident_type]
        return found[0] if found else None

    def alert_for(self, res, inc):
        return next(a for a in res["alerts"] if a["incident_id"] == inc["incident_id"])


class TestSixUseCases(UseCaseBase):
    # 1. Casque
    def test_1_missing_helmet(self):
        res = self.run_case([raw("person", 0.9, PERSON), raw("no_helmet", 0.8, BARE_HEAD),
                             raw("safety_vest", 0.9, VEST)])
        inc = self.incident(res, "missing_helmet")
        self.assertEqual((inc["risk"]["score"], inc["risk"]["level"]), (75, "CRITICAL"))
        self.assertEqual(inc["risk"]["rule_id"], "HSE-PPE-001")
        self.assertIn("local_sound", self.alert_for(res, inc)["channels"])
        person = next(o for o in res["detection"]["detections"] if o["class_name"] == "person")
        self.assertEqual(person["attributes"], {"helmet": "missing", "safety_vest": "present"})

    # 2. Gilet
    def test_2_missing_safety_vest(self):
        res = self.run_case([raw("person", 0.9, PERSON), raw("helmet", 0.9, HELMET),
                             raw("no_safety_vest", 0.8, NO_VEST)])
        inc = self.incident(res, "missing_safety_vest")
        self.assertEqual((inc["risk"]["score"], inc["risk"]["level"]), (65, "HIGH"))
        self.assertIsNone(self.incident(res, "missing_helmet"))
        self.assertNotIn("local_sound", self.alert_for(res, inc)["channels"])

    # 3. Feu / fumée
    def test_3_fire_high_confidence_is_immediate_critical(self):
        res = self.run_case([raw("fire", 0.95, (400, 200, 500, 300))])
        inc = self.incident(res, "fire_smoke")
        self.assertEqual((inc["risk"]["score"], inc["risk"]["level"]), (100, "CRITICAL"))

    def test_3_fire_in_office_with_person_nearby(self):
        res = self.run_case([raw("fire", 0.85, (220, 200, 320, 300)), raw("person", 0.9, PERSON)],
                            zone="zone-bureau")
        inc = self.incident(res, "fire_smoke")
        self.assertEqual(inc["risk"]["score"], 100)      # 90 + 10 personne proche du feu

    def test_3_fire_in_office_alone(self):
        res = self.run_case([raw("fire", 0.85, (420, 200, 520, 300))], zone="zone-bureau")
        self.assertEqual(self.incident(res, "fire_smoke")["risk"]["score"], 90)

    def test_3_faint_smoke_is_not_an_incident(self):
        res = self.run_case([raw("smoke", 0.6, (400, 50, 600, 200))])
        self.assertIsNone(self.incident(res, "fire_smoke"))
        self.assertEqual(res["candidates"][0]["status"], "needs_verification")

    # 4. Trou non protégé
    def test_4_unprotected_hole(self):
        res = self.run_case([raw("hole", 0.8, (300, 350, 450, 450)), raw("person", 0.9, (250, 100, 330, 400))])
        inc = self.incident(res, "unprotected_hole")
        self.assertEqual(inc["risk"]["score"], 100)      # 65 + 15 chantier + 20 personne proche

    def test_4_hole_with_barrier_is_ok(self):
        res = self.run_case([raw("hole", 0.8, (300, 350, 450, 450)),
                             raw("safety_cone", 0.8, (455, 380, 480, 440))])
        self.assertIsNone(self.incident(res, "unprotected_hole"))

    # 5. Zone interdite (zone-engins : moitié basse droite interdite)
    def test_5_restricted_zone_entry(self):
        res = self.run_case([raw("person", 0.9, (450, 200, 520, 450)), raw("helmet", 0.9, (465, 195, 505, 225)),
                             raw("safety_vest", 0.9, (455, 260, 515, 360))], zone="zone-engins")
        inc = self.incident(res, "restricted_zone_entry")
        self.assertEqual((inc["risk"]["score"], inc["risk"]["level"]), (90, "CRITICAL"))  # 70 + 20 zone engins
        self.assertEqual(inc["location"]["zone_id"], "zone-engins")

    def test_5_outside_restricted_area(self):
        res = self.run_case([raw("person", 0.9, (50, 50, 120, 200))], zone="zone-engins")
        self.assertIsNone(self.incident(res, "restricted_zone_entry"))

    # 6. Travail en hauteur
    SCAFFOLD = (80, 80, 260, 470)
    UP_PERSON = (120, 60, 200, 250)      # pieds à y=250, bien au-dessus du bas de l'échafaudage

    def test_6_height_without_harness(self):
        res = self.run_case([raw("scaffold", 0.9, self.SCAFFOLD), raw("person", 0.9, self.UP_PERSON),
                             raw("no_harness", 0.8, (130, 110, 190, 190))])
        inc = self.incident(res, "dangerous_work_at_height")
        self.assertEqual(inc["risk"]["rule_id"], "HSE-HEIGHT-001")
        self.assertEqual(inc["risk"]["level"], "CRITICAL")
        self.assertTrue(inc["alert"]["local_alert_required"])

    def test_6_height_harness_unknown_asks_human_check(self):
        res = self.run_case([raw("scaffold", 0.9, self.SCAFFOLD), raw("person", 0.9, self.UP_PERSON)])
        inc = self.incident(res, "dangerous_work_at_height")
        self.assertEqual(inc["risk"]["rule_id"], "HSE-HEIGHT-002")
        self.assertIn("vérification humaine", inc["description"])
        self.assertFalse(inc["alert"]["local_alert_required"])
        self.assertEqual(self.alert_for(res, inc)["channels"], ["dashboard"])

    def test_6_height_with_harness_is_ok(self):
        res = self.run_case([raw("scaffold", 0.9, self.SCAFFOLD), raw("person", 0.9, self.UP_PERSON),
                             raw("harness", 0.85, (130, 110, 190, 190))])
        self.assertIsNone(self.incident(res, "dangerous_work_at_height"))

    def test_6_person_on_ground_next_to_ladder(self):
        res = self.run_case([raw("ladder", 0.9, (300, 100, 360, 460)), raw("person", 0.9, (290, 160, 370, 465))])
        self.assertIsNone(self.incident(res, "dangerous_work_at_height"))


class TestAmbiguousSituations(UseCaseBase):
    def test_no_ppe_information_means_unknown_and_no_incident(self):
        res = self.run_case([raw("person", 0.9, PERSON)])
        self.assertEqual(res["incidents_created"], [])
        person = res["detection"]["detections"][0]
        self.assertEqual(person["attributes"]["helmet"], "unknown")

    def test_weak_clue_needs_verification(self):
        res = self.run_case([raw("person", 0.9, PERSON), raw("no_helmet", 0.5, BARE_HEAD)])
        self.assertEqual(res["incidents_created"], [])
        cand = next(c for c in res["candidates"] if c["incident_type"] == "missing_helmet")
        self.assertEqual(cand["status"], "needs_verification")
        self.assertIn("NO_HELMET_ASSOCIATED", cand["evidence"])

    def test_office_zone_no_ppe_incident(self):
        res = self.run_case([raw("person", 0.9, PERSON), raw("no_helmet", 0.9, BARE_HEAD)], zone="zone-bureau")
        self.assertEqual(res["incidents_created"], [])

    def test_sequence_needs_three_frames_then_dedup(self):
        dets = [raw("person", 0.9, PERSON), raw("no_helmet", 0.8, BARE_HEAD)]
        pipe = SafeSitePipeline(detector=FakeDetector(dets), temporal_confirmation=True,
                                scene_analyzer=SceneAnalyzer())
        created = [len(pipe.process(noise_image(), now=t)["incidents_created"]) for t in (0, 1, 2, 3, 4)]
        self.assertEqual(created, [0, 0, 1, 0, 0])


class _FakeClip(SceneAnalyzer):
    enabled = True
    model_name = "clip"

    def __init__(self):
        self.calls = 0

    def should_run(self, scene):
        return ClipOnnxAnalyzer.should_run(self, scene)

    def analyze(self, image):
        self.calls += 1
        return [{"label": "work_at_height_no_harness", "confidence": 0.81}]


class TestSceneAnalysis(UseCaseBase):
    def test_clip_runs_only_on_ambiguous_scene(self):
        clip = _FakeClip()
        res = self.run_case([raw("person", 0.9, PERSON), raw("helmet", 0.9, HELMET), raw("safety_vest", 0.9, VEST)],
                            analyzer=clip)
        self.assertEqual(clip.calls, 0)
        self.assertFalse(res["detection"]["scene_analysis"]["enabled"])

        res = self.run_case([raw("scaffold", 0.9, TestSixUseCases.SCAFFOLD),
                             raw("person", 0.9, TestSixUseCases.UP_PERSON)], analyzer=clip)
        self.assertEqual(clip.calls, 1)
        sa = res["detection"]["scene_analysis"]
        self.assertTrue(sa["enabled"])
        self.assertEqual(sa["labels"][0]["label"], "work_at_height_no_harness")
        # CLIP ne crée pas de classes YOLO : il reste dans scene_analysis.
        self.assertNotIn("work_at_height_no_harness",
                         [o["class_name"] for o in res["detection"]["detections"]])

    def test_clip_onnx_runtime_with_tiny_model(self):
        import onnx
        from onnx import TensorProto, helper
        tmp = Path(tempfile.mkdtemp())
        # Mini « encodeur » : moyenne globale des 3 canaux → vecteur de dimension 3.
        graph = helper.make_graph(
            [helper.make_node("GlobalAveragePool", ["image"], ["p"]),
             helper.make_node("Flatten", ["p"], ["embedding"])],
            "tiny", [helper.make_tensor_value_info("image", TensorProto.FLOAT, [1, 3, 224, 224])],
            [helper.make_tensor_value_info("embedding", TensorProto.FLOAT, [1, 3])])
        model = helper.make_model(graph, opset_imports=[helper.make_opsetid("", 13)])
        model.ir_version = 8
        onnx.save(model, str(tmp / "enc.onnx"))
        np.savez(tmp / "p.npz", labels=np.array(["rouge", "vert", "bleu"]),
                 embeddings=np.eye(3, dtype=np.float32))   # canaux R, V, B (le modèle reçoit du RGB)
        clip = ClipOnnxAnalyzer(tmp / "enc.onnx", tmp / "p.npz", min_confidence=0.0, temperature=10)
        red = np.zeros((300, 300, 3), dtype=np.uint8)
        red[..., 2] = 255   # BGR → rouge
        labels = clip.analyze(red)
        self.assertEqual(labels[0]["label"], "rouge")
        self.assertAlmostEqual(sum(l["confidence"] for l in labels), 1.0, places=3)


if __name__ == "__main__":
    unittest.main()
