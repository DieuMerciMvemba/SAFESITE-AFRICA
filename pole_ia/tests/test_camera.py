"""
Tests du flux caméra du service IA : activation / désactivation, suivi image par
image (statut, historique, images annotées, flux MJPEG), conservation des preuves.

    python -m unittest pole_ia.tests.test_camera
"""

import time
import unittest

import cv2

from pole_ia.service.camera import FolderSource, open_source
from pole_ia.tests.helpers import FakeDetector, noise_image
from pole_ia.tests.test_service_integration import HELMET_CASE, ServerThread, ServiceTestBase

API = "/api/v1/ia/camera"


def wait_until(cond, timeout=10.0):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.05)
    return False


class CameraTestBase(ServiceTestBase):
    def setUp(self):
        super().setUp()
        self.frames_dir = self.tmp / "frames"
        self.frames_dir.mkdir()
        for i in range(3):
            cv2.imwrite(str(self.frames_dir / f"img_{i}.jpg"), noise_image(seed=i))

    def tearDown(self):
        if getattr(self, "service", None):
            self.service.camera.stop()
        super().tearDown()

    def start(self, c, **body):
        payload = {"source": str(self.frames_dir), "interval_seconds": 0.05}
        payload.update(body)
        return c.post(f"{API}/start", json=payload)


class TestCameraSources(CameraTestBase):
    def test_folder_source_loops(self):
        src = open_source(str(self.frames_dir), loop=True)
        self.assertIsInstance(src, FolderSource)
        frames = [src.read() for _ in range(5)]
        self.assertTrue(all(f is not None and f.shape == (480, 640, 3) for f in frames))

    def test_folder_source_without_loop_ends(self):
        src = open_source(str(self.frames_dir), loop=False)
        self.assertEqual(sum(src.read() is not None for _ in range(5)), 3)

    def test_video_file_source(self):
        path = self.tmp / "clip.avi"
        vw = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"MJPG"), 10, (320, 240))
        for i in range(20):
            vw.write(noise_image(320, 240, seed=i))
        vw.release()
        src = open_source(str(path), loop=False, interval=0.5)   # 1 image sur 5
        self.assertEqual(src.kind, "video")
        n = 0
        while src.read() is not None and n < 50:
            n += 1
        src.close()
        self.assertEqual(n, 4)

    def test_invalid_source(self):
        with self.assertRaises(ValueError):
            open_source(str(self.tmp / "absent"))


class TestCameraEndpoints(CameraTestBase):
    detections = []          # aucune détection : images normales

    def test_start_follow_stop(self):
        c = self.make_service()
        r = self.start(c)
        self.assertEqual(r.status_code, 200, r.get_json())
        self.assertTrue(r.get_json()["camera"]["running"])
        self.assertTrue(wait_until(lambda: self.service.camera.frames_processed >= 4))

        st = c.get(f"{API}/status").get_json()["camera"]
        self.assertEqual(st["state"], "running")
        self.assertEqual(st["source_type"], "folder")
        self.assertEqual(st["device_id"], "safesite-device-001")
        self.assertIsNotNone(st["last_frame"])

        frames = c.get(f"{API}/frames?limit=3").get_json()["frames"]
        self.assertEqual(len(frames), 3)
        self.assertGreater(frames[0]["index"], frames[1]["index"])       # la plus récente d'abord
        img = c.get(frames[0]["image_url"])
        self.assertEqual(img.status_code, 200)
        self.assertEqual(img.mimetype, "image/jpeg")
        self.assertEqual(img.data[:3], b"\xff\xd8\xff")
        self.assertEqual(c.get(f"{API}/latest.jpg").status_code, 200)

        # flux MJPEG : on lit deux images
        r = c.get(f"{API}/stream?max_frames=2")
        self.assertTrue(r.mimetype.startswith("multipart/x-mixed-replace"))
        self.assertEqual(r.data.count(b"--frame"), 2)

        # détections transmises au backend comme pour /analyze
        self.assertTrue(wait_until(lambda: len(self.db["detections"]) >= 4))

        r = c.post(f"{API}/stop").get_json()["camera"]
        self.assertFalse(r["running"])
        self.assertEqual(r["state"], "stopped")
        n = self.service.camera.frames_processed
        time.sleep(0.3)
        self.assertEqual(self.service.camera.frames_processed, n)          # plus rien après l'arrêt
        self.assertEqual(c.get(f"{API}/frames/inconnu.jpg").status_code, 404)

    def test_no_evidence_kept_without_incident(self):
        c = self.make_service()
        self.start(c)
        self.assertTrue(wait_until(lambda: self.service.camera.frames_processed >= 3))
        c.post(f"{API}/stop")
        self.assertEqual(list((self.tmp / "ia_storage").rglob("*.jpg")), [])
        self.assertEqual(list((self.tmp / "storage").rglob("*.jpg")), [])      # rien envoyé au backend
        f = c.get(f"{API}/frames?limit=1").get_json()["frames"][0]
        self.assertIsNone(f["evidence_uri"])

    def test_invalid_source_and_device(self):
        c = self.make_service()
        r = self.start(c, source=str(self.tmp / "absent"))
        self.assertEqual(r.status_code, 400)
        self.assertEqual(r.get_json()["error"]["code"], "CAMERA_SOURCE_ERROR")
        r = self.start(c, device_id="intrus")
        self.assertEqual(r.status_code, 422)
        r = self.start(c, interval_seconds="vite")
        self.assertEqual(r.status_code, 400)
        self.assertFalse(c.get(f"{API}/status").get_json()["camera"]["running"])

    def test_finished_without_loop(self):
        c = self.make_service()
        self.start(c, loop=False)
        self.assertTrue(wait_until(lambda: self.service.camera.state == "finished"))
        self.assertEqual(self.service.camera.frames_processed, 3)

    def test_viewer_and_health(self):
        c = self.make_service()
        r = c.get(f"{API}/viewer")
        self.assertEqual(r.status_code, 200)
        self.assertIn(b"SafeSite", r.data)
        self.assertIn("camera", c.get("/api/v1/ia/health").get_json())


class TestCameraIncidents(CameraTestBase):
    detections = HELMET_CASE
    temporal = True

    def test_incident_confirmed_on_stream_with_evidence(self):
        c = self.make_service()
        self.start(c)
        self.assertTrue(wait_until(lambda: self.service.camera.incidents_created >= 1))
        self.assertTrue(wait_until(lambda: len(self.db["incidents"]) >= 1 and len(self.db["alerts"]) >= 1))
        c.post(f"{API}/stop")
        self.assertEqual(self.service.camera.incidents_created, 1)         # pas de doublon (dédup)
        inc_frames = c.get(f"{API}/frames?only_incidents=1").get_json()["frames"]
        self.assertTrue(inc_frames)
        first = inc_frames[-1]
        self.assertTrue(first["incidents"][0]["new"])
        self.assertEqual(first["incidents"][0]["incident_type"], "missing_helmet")
        self.assertTrue(first["local_alert"]["required"])
        # la preuve existe sur disque et l'incident y fait référence
        self.assertTrue((self.tmp / "ia_storage" / first["evidence_uri"]).is_file())
        # l'incident au backend (mis à jour par les images suivantes) pointe vers une preuve existante
        inc = next(iter(self.db["incidents"].values()))
        self.assertIn(inc["evidence"]["storage_uri"], {f["evidence_uri"] for f in inc_frames})
        self.assertTrue((self.tmp / "ia_storage" / inc["evidence"]["storage_uri"]).is_file())
        # l'image de preuve a été envoyée au backend (POST /images) et y est rangée au même endroit
        self.assertIn(inc["evidence"]["image_id"], self.db["images"])
        self.assertEqual(self.db["images"][inc["evidence"]["image_id"]]["storage_uri"], inc["evidence"]["storage_uri"])
        self.assertTrue((self.tmp / "storage" / inc["evidence"]["storage_uri"]).is_file())

    def test_live_over_http(self):
        """Le serveur réel (HTTP) sert le flux MJPEG en continu."""
        import urllib.request
        self.make_service()
        with ServerThread(self.app) as srv:
            base = f"http://127.0.0.1:{srv.port}{API}"
            req = urllib.request.Request(f"{base}/start", method="POST",
                                         data=f'{{"source": "{self.frames_dir.as_posix()}", "interval_seconds": 0.05}}'.encode(),
                                         headers={"Content-Type": "application/json"})
            self.assertEqual(urllib.request.urlopen(req, timeout=5).status, 200)
            with urllib.request.urlopen(f"{base}/stream", timeout=10) as r:
                chunk = b""
                while chunk.count(b"\xff\xd8\xff") < 3:
                    chunk += r.read(4096)
            self.assertGreaterEqual(chunk.count(b"Content-Type: image/jpeg"), 2)
            urllib.request.urlopen(urllib.request.Request(f"{base}/stop", method="POST"), timeout=5)


if __name__ == "__main__":
    unittest.main()
