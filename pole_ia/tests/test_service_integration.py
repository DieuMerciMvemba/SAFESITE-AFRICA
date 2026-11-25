"""
Tests d'intégration phases 4 et 5 : service IA ↔ backend (contrat SAFESITE-INT-001 §13).

Un backend de test conforme au contrat tourne dans un fil local ; le service IA est
appelé comme le ferait le dispositif IoT. Les identifiants INT-xx renvoient au
tableau des critères d'acceptation du contrat.

    python -m unittest discover -s pole_ia/tests -t .
"""

import base64
import io
import json
import shutil
import tempfile
import threading
import time
import unittest
import uuid
from pathlib import Path

import cv2
from werkzeug.serving import make_server

from pole_ia.core.contracts import utc_now_iso
from pole_ia.core.detector import DEFAULT_MODEL_PATH
from pole_ia.core.scene_analyzer import SceneAnalyzer
from pole_ia.pipeline import SafeSitePipeline
from pole_ia.service.backend_client import BackendClient
from pole_ia.service.server import IAService, create_app
from pole_ia.tests.helpers import FakeDetector, noise_image, raw
from pole_ia.tools.mock_backend import create_mock_backend

PERSON = (100, 100, 200, 400)
BARE_HEAD = (125, 100, 175, 150)
VEST = (110, 160, 190, 300)
HELMET_CASE = [raw("person", 0.9, PERSON), raw("no_helmet", 0.85, BARE_HEAD), raw("safety_vest", 0.9, VEST)]
TEST_IMAGES = Path(__file__).resolve().parent.parent / "test"


def jpeg_bytes(seed=0) -> bytes:
    ok, buf = cv2.imencode(".jpg", noise_image(seed=seed))
    return buf.tobytes()


class ServerThread:
    def __init__(self, app):
        self.server = make_server("127.0.0.1", 0, app, threaded=True)
        self.port = self.server.server_port
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.server.shutdown()


class ServiceTestBase(unittest.TestCase):
    detections = HELMET_CASE
    temporal = False

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.backend_app = create_mock_backend(self.tmp / "storage")
        self.db = self.backend_app.extensions["db"]
        self.backend = ServerThread(self.backend_app).__enter__()
        self.backend_url = f"http://127.0.0.1:{self.backend.port}/api/v1"

    def tearDown(self):
        self.backend.__exit__()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def make_service(self, backend_url=None, detector=None, async_delivery=False, **cfg_over):
        cfg = {
            "max_image_mb": 1, "known_devices": ["safesite-device-001", "dev-2"],
            "min_image_side_px": 240, "max_capture_age_seconds": 86400,
            "storage_root": str(self.tmp / "storage"),
            "delivery": {"outbox_dir": str(self.tmp / "outbox"), "async": async_delivery,
                         "retry_interval_seconds": 0.2, "send_detections": True},
            "iot_fallback": {"enabled": False}, "local_alarm": {"enabled": False},
        }
        cfg.update(cfg_over)
        pipe = SafeSitePipeline(detector=detector or FakeDetector(self.detections),
                                temporal_confirmation=self.temporal, scene_analyzer=SceneAnalyzer())
        client = BackendClient(backend_url or self.backend_url, timeout=1.0)
        self.service = IAService(cfg, pipeline=pipe, client=client)
        self.app = create_app(self.service)
        return self.app.test_client()

    def analyze(self, client, image=None, **fields):
        data = {"image_id": str(uuid.uuid4()), "device_id": "safesite-device-001", "captured_at": utc_now_iso()}
        data.update(fields)
        data = {k: v for k, v in data.items() if v is not None}
        data["image"] = (io.BytesIO(image if image is not None else jpeg_bytes()), "capture.jpg")
        return client.post("/api/v1/ia/analyze", data=data, content_type="multipart/form-data")


class TestEndToEnd(ServiceTestBase):
    def test_int03_05_08_image_to_incident_and_alert(self):
        """Image du dispositif → détection, incident et alerte enregistrés au backend."""
        c = self.make_service()
        r = self.analyze(c)
        self.assertEqual(r.status_code, 200, r.get_json())
        body = r.get_json()
        self.assertTrue(body["incident_created"])
        self.assertEqual(body["local_alert"], {"required": True, "vibration": True, "sound": True,
                                               "priority": "CRITICAL", "message": body["alerts"][0]["message"]})
        self.assertEqual(len(self.db["detections"]), 1)
        self.assertEqual(len(self.db["incidents"]), 1)
        self.assertEqual(len(self.db["alerts"]), 1)
        inc = next(iter(self.db["incidents"].values()))
        self.assertEqual(inc["detection_id"], body["detection_id"])
        self.assertEqual(inc["evidence"]["image_id"], body["image_id"])
        self.assertEqual(self.service.delivery.counts()["pending"], {"detections": 0, "incidents": 0, "alerts": 0})
        synced = list((self.tmp / "outbox" / "synced" / "incidents").glob("*.json"))
        self.assertEqual(json.loads(synced[0].read_text())["synchronization"]["state"], "synced")

    def test_int01_flow_through_backend_storage(self):
        """Le dispositif dépose l'image au backend, puis l'IA la lit par storage_uri."""
        c = self.make_service()
        image_id = str(uuid.uuid4())
        bc = self.backend_app.test_client()
        up = bc.post("/api/v1/images", data={"image_id": image_id, "device_id": "safesite-device-001",
                                             "captured_at": utc_now_iso(),
                                             "image": (io.BytesIO(jpeg_bytes()), "x.jpg")},
                     content_type="multipart/form-data")
        self.assertEqual(up.status_code, 201)
        uri = up.get_json()["storage_uri"]
        r = c.post("/api/v1/ia/analyze", json={"image_id": image_id, "device_id": "safesite-device-001",
                                               "captured_at": utc_now_iso(), "storage_uri": uri})
        self.assertEqual(r.status_code, 200, r.get_json())
        det = self.db["detections"][r.get_json()["detection_id"]]
        self.assertEqual(det["image"]["storage_uri"], uri)
        self.assertEqual(det["image"]["image_id"], image_id)

    def test_storage_path_traversal_refused(self):
        c = self.make_service()
        r = c.post("/api/v1/ia/analyze", json={"image_id": str(uuid.uuid4()), "device_id": "safesite-device-001",
                                               "captured_at": utc_now_iso(), "storage_uri": "../../etc/passwd"})
        self.assertEqual(r.status_code, 403)

    def test_base64_json_input(self):
        c = self.make_service()
        r = c.post("/api/v1/ia/analyze", json={"image_id": str(uuid.uuid4()), "device_id": "safesite-device-001",
                                               "captured_at": utc_now_iso(),
                                               "image_base64": base64.b64encode(jpeg_bytes()).decode()})
        self.assertEqual(r.status_code, 200)

    def test_int04_backend_rejects_invalid_detection(self):
        bc = self.backend_app.test_client()
        r = bc.post("/api/v1/detections", json={"schema_version": "1.0", "detection_id": "pas-un-uuid"})
        self.assertEqual(r.status_code, 400)
        self.assertEqual(r.get_json()["error"]["code"], "INVALID_PAYLOAD")

    def test_int12_repeated_critical_images_dedup(self):
        c = self.make_service()
        bodies = [self.analyze(c).get_json() for _ in range(5)]
        self.assertEqual(sum(b["incident_created"] for b in bodies), 1)
        self.assertEqual(len(self.db["incidents"]), 1)
        self.assertEqual(len(self.db["alerts"]), 1)
        self.assertEqual(len(self.db["detections"]), 5)

    def test_int14_levels_consistent(self):
        c = self.make_service()
        self.analyze(c)
        listing = self.backend_app.test_client().get("/api/v1/incidents?level=CRITICAL&status=open").get_json()
        self.assertEqual(listing["count"], 1)
        self.assertEqual(listing["items"][0]["risk"], {"score": 75, "level": "CRITICAL"})

    def test_no_risk_no_incident(self):
        c = self.make_service(detector=FakeDetector([raw("person", 0.9, PERSON)]))
        body = self.analyze(c).get_json()
        self.assertFalse(body["incident_created"])
        self.assertFalse(body["local_alert"]["required"])
        self.assertEqual(len(self.db["detections"]), 1)
        self.assertEqual(len(self.db["incidents"]), 0)

    def test_async_delivery_thread(self):
        c = self.make_service(async_delivery=True)
        self.analyze(c)
        deadline = time.time() + 5
        while time.time() < deadline and len(self.db["alerts"]) < 1:
            time.sleep(0.05)
        self.assertEqual(len(self.db["alerts"]), 1)
        self.service.delivery.stop()


class TestInputValidation(ServiceTestBase):
    """Phase 5 : identifiants, horodatages et formats des images reçues de l'IoT."""

    def test_missing_or_bad_metadata(self):
        c = self.make_service()
        r = self.analyze(c, image_id="123", captured_at="11/10/2026 14:30")
        self.assertEqual(r.status_code, 400)
        self.assertEqual(len(r.get_json()["error"]["details"]), 2)

    def test_unknown_device(self):
        c = self.make_service()
        self.assertEqual(self.analyze(c, device_id="intrus").status_code, 422)

    def test_unsupported_format(self):
        c = self.make_service()
        r = self.analyze(c, image=b"GIF89a....")
        self.assertEqual(r.status_code, 415)

    def test_too_large(self):
        c = self.make_service()
        r = self.analyze(c, image=b"\xff\xd8\xff" + b"0" * (1024 * 1024 + 10))
        self.assertEqual(r.status_code, 413)

    def test_int13_corrupt_jpeg_is_reported_and_logged(self):
        c = self.make_service()
        r = self.analyze(c, image=b"\xff\xd8\xff" + b"corrompu" * 50)
        self.assertEqual(r.status_code, 422)
        body = r.get_json()
        self.assertEqual(body["error"]["code"], "IMAGE_DECODE_FAILED")
        det = self.db["detections"][body["detection_id"]]
        self.assertEqual(det["processing_status"], "failed")

    def test_clock_drift_warning(self):
        c = self.make_service()
        body = self.analyze(c, captured_at="2099-01-01T00:00:00Z").get_json()
        self.assertTrue(any("futur" in w for w in body["warnings"]))

    def test_low_resolution_warning(self):
        c = self.make_service(detector=FakeDetector([]))
        ok, small = cv2.imencode(".jpg", noise_image(200, 150))
        body = self.analyze(c, image=small.tobytes()).get_json()
        self.assertTrue(any("resolution_faible" in w for w in body["warnings"]))


class TestOffline(ServiceTestBase):
    """INT-10 / INT-11 : perte de connexion puis reprise sans doublon."""

    def test_offline_then_resync_without_duplicates(self):
        c = self.make_service(backend_url="http://127.0.0.1:9/api/v1")    # port fermé = backend coupé
        r = self.analyze(c)
        body = r.get_json()
        self.assertEqual(r.status_code, 200)
        self.assertTrue(body["local_alert"]["required"])         # l'alerte locale ne dépend pas du réseau
        pending = self.service.delivery.counts()["pending"]
        self.assertEqual(pending, {"detections": 1, "incidents": 1, "alerts": 1})
        self.assertFalse(self.service.delivery.backend_online)
        health = c.get("/api/v1/ia/health").get_json()
        self.assertEqual(health["backend"]["online"], False)
        self.assertEqual(health["outbox_pending"]["incidents"], 1)

        # Le réseau revient : on pointe le client vers le vrai backend et on synchronise.
        self.service.delivery.client = BackendClient(self.backend_url, timeout=1.0)
        res = c.post("/api/v1/ia/sync").get_json()
        self.assertEqual(res["sent"], 3)
        self.assertEqual((len(self.db["detections"]), len(self.db["incidents"]), len(self.db["alerts"])), (1, 1, 1))

        # Un renvoi des mêmes objets (ex. coupure pendant l'accusé de réception) ne crée pas de doublon.
        for kind in ("detections", "incidents", "alerts"):
            for f in (self.tmp / "outbox" / "synced" / kind).glob("*.json"):
                shutil.copy(f, self.tmp / "outbox" / "pending" / kind / f.name)
        self.service.delivery.flush()
        self.assertEqual((len(self.db["detections"]), len(self.db["incidents"]), len(self.db["alerts"])), (1, 1, 1))

    def test_results_survive_restart(self):
        """Les objets en attente restent sur disque et repartent après un redémarrage du service."""
        c = self.make_service(backend_url="http://127.0.0.1:9/api/v1")
        self.analyze(c)
        c2 = self.make_service()     # nouveau service, même dossier outbox
        c2.post("/api/v1/ia/sync")
        self.assertEqual(len(self.db["incidents"]), 1)

    def test_iot_direct_fallback_when_backend_down(self):
        iot_url = f"http://127.0.0.1:{self.backend.port}/iot/alert"
        c = self.make_service(backend_url="http://127.0.0.1:9/api/v1",
                              iot_fallback={"enabled": True, "alert_url": iot_url, "min_priority": "HIGH"})
        body = self.analyze(c).get_json()      # backend injoignable → envoi direct au dispositif
        self.assertEqual(list(body["fallback"].values())[0]["iot_direct"], "sent")
        self.assertEqual(len(self.db["iot_alerts"]), 1)
        self.assertEqual(self.db["iot_alerts"][0]["priority"], "CRITICAL")

    def test_rejected_object_is_isolated(self):
        c = self.make_service()
        bad = {"schema_version": "1.0", "alert_id": str(uuid.uuid4())}
        self.service.delivery.store("alerts", bad)
        res = self.service.delivery.flush()
        self.assertEqual(res["rejected"], 1)
        self.assertEqual(self.service.delivery.counts()["rejected"]["alerts"], 1)


class TestHealth(ServiceTestBase):
    def test_health_contents(self):
        c = self.make_service()
        h = c.get("/api/v1/ia/health").get_json()
        self.assertEqual(h["status"], "ok")
        self.assertIn("rss_mb", h["system"])
        self.assertIn("temperature_c", h["system"])
        self.assertEqual(h["model"]["name"], "fake_detector")

    def test_unknown_route_uses_contract_error_format(self):
        c = self.make_service()
        r = c.get("/api/v1/ia/nope")
        self.assertEqual(r.status_code, 404)
        self.assertFalse(r.get_json()["success"])


@unittest.skipUnless(DEFAULT_MODEL_PATH.is_file() and (TEST_IMAGES / "sans casque.png").is_file(),
                     "modèle ou image réelle absents")
class TestRealModelOverHttp(ServiceTestBase):
    """Démonstration phase 5 : une vraie image traverse tout le système par HTTP."""

    def test_real_image_over_real_http(self):
        self.make_service(detector=SafeSitePipeline(temporal_confirmation=False).detector)
        with ServerThread(self.app) as ia:
            from pole_ia.tools.iot_simulator import send_image
            resp = send_image(TEST_IMAGES / "sans casque.png", f"http://127.0.0.1:{ia.port}",
                              "safesite-device-001", backend_url=f"http://127.0.0.1:{self.backend.port}")
        self.assertEqual(resp["_http_status"], 200, resp)
        self.assertIn("missing_helmet", [i["incident_type"] for i in resp["incidents"]])
        self.assertTrue(resp["local_alert"]["sound"])
        self.assertEqual(len(self.db["images"]), 1)
        self.assertEqual(len(self.db["incidents"]), 1)


if __name__ == "__main__":
    unittest.main()
