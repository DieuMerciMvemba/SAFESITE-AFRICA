"""
Tests d'intégration du pipeline complet avec le vrai modèle ONNX.
Ignorés automatiquement si le modèle ou les images de test sont absents.

    python -m unittest discover -s pole_ia/tests -t .
"""

import time
import unittest
from pathlib import Path

from pole_ia.core.contracts import (validate_alert_dict, validate_detection_dict,
                                    validate_incident_dict)
from pole_ia.core.detector import DEFAULT_MODEL_PATH

TEST_DIR = Path(__file__).resolve().parent.parent / "test"
IMAGES = sorted(p for p in TEST_DIR.glob("*.png") if not p.stem.endswith(("_resultat", "_pipeline")))


@unittest.skipUnless(DEFAULT_MODEL_PATH.is_file(), "modèle ONNX absent")
class TestPipeline(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from pole_ia.pipeline import SafeSitePipeline
        cls.pipe = SafeSitePipeline(temporal_confirmation=False)
        cls.pipe.detector.warmup()

    def setUp(self):
        self.pipe.reset()

    @unittest.skipUnless(IMAGES, "aucune image de test")
    def test_all_outputs_follow_contract(self):
        for img in IMAGES:
            with self.subTest(image=img.name):
                res = self.pipe.process(img)
                validate_detection_dict(res["detection"])
                self.assertEqual(res["detection"]["processing_status"], "completed")
                for inc in res["incidents_created"] + res["incidents_updated"]:
                    validate_incident_dict(inc)
                for alert in res["alerts"]:
                    validate_alert_dict(alert)

    @unittest.skipUnless((TEST_DIR / "sans casque.png").is_file(), "image absente")
    def test_bare_head_raises_missing_helmet(self):
        res = self.pipe.process(TEST_DIR / "sans casque.png")
        types = [i["incident_type"] for i in res["incidents_created"]]
        self.assertIn("missing_helmet", types)

    @unittest.skipUnless((TEST_DIR / "ouvrier.png").is_file(), "image absente")
    def test_equipped_workers_no_incident(self):
        res = self.pipe.process(TEST_DIR / "ouvrier.png")
        self.assertEqual(res["incidents_created"], [])

    def test_corrupt_image_is_explicit_failure(self):
        res = self.pipe.process(b"ceci n'est pas une image")
        det = res["detection"]
        validate_detection_dict(det)
        self.assertEqual(det["processing_status"], "failed")
        self.assertEqual(det["error"]["code"], "IMAGE_DECODE_FAILED")
        self.assertEqual(res["incidents_created"], [])

    @unittest.skipUnless(IMAGES, "aucune image de test")
    def test_end_to_end_latency_budget(self):
        start = time.perf_counter()
        self.pipe.process(IMAGES[0])
        elapsed_ms = (time.perf_counter() - start) * 1000
        # Budget du contrat : 150-200 ms. Sur PC on doit être largement en dessous ;
        # la mesure officielle se fera sur le Raspberry Pi (Sprint 3).
        self.assertLess(elapsed_ms, 1000)


if __name__ == "__main__":
    unittest.main()
