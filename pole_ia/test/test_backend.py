"""
SafeSite Africa — Test simple de connexion IA -> Backend Fullstack.

Utilisation :
    conda activate learning
    python pole_ia/test/test_backend.py
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import cv2

from pole_ia.core.contracts import new_uuid, utc_now_iso
from pole_ia.pipeline import SafeSitePipeline
from pole_ia.service.backend_client import BackendClient
from pole_ia.service.server import load_service_config

TEST_IMAGE = Path(__file__).resolve().parent / "sans casque.png"


def main() -> int:
    cfg = load_service_config()
    client = BackendClient.from_config(cfg["backend"])
    device_id = cfg["camera"]["device_id"]

    print("=" * 60)
    print("TEST DE CONNEXION IA -> BACKEND FULLSTACK")
    print("=" * 60)
    print(f"Backend   : {client.base_url}")
    print(f"Site ID   : {cfg.get('site_id', 'site-001')}")
    print(f"Device ID : {device_id}")
    print(f"Auth      : {('Matricule ' + client.device_matricule) if client.device_matricule and client.device_secret else 'X-Device-Secret' if client.device_secret else ('Bearer' if client.token else 'AUCUNE')}")
    print("-" * 60)

    # 1. Health
    r_health = client.get("/health")
    print(f"1. GET  /health     -> {r_health.status} ({r_health.outcome}) | {r_health.body}")
    if r_health.status != 200:
        print("Backend inaccessible.")
        return 1

    # 2. Upload image (contrat §6.3)
    image_id = new_uuid()
    captured_at = utc_now_iso()
    tmp_jpg = Path(tempfile.gettempdir()) / f"safesite_{image_id}.jpg"
    cv2.imwrite(str(tmp_jpg), cv2.imread(str(TEST_IMAGE)))

    r_img = client.post_image(
        "/images",
        {"image_id": image_id, "device_id": device_id, "captured_at": captured_at},
        tmp_jpg,
        f"{image_id}.jpg",
        "image/jpeg",
    )
    print(f"2. POST /images     -> {r_img.status} ({r_img.outcome}) | {r_img.body}")
    storage_uri = (r_img.body or {}).get("storage_uri") if isinstance(r_img.body, dict) and r_img.status in (200, 201) else None

    # 3. Inférence IA locale
    pipeline = SafeSitePipeline(
        model_path=PROJECT_ROOT / "pole_ia" / cfg["model_path"],
        temporal_confirmation=False,
        site_id=cfg.get("site_id"),
        alert_channels=cfg.get("alert_channels"),
    )
    res = pipeline.process(
        tmp_jpg,
        image_id=image_id,
        captured_at=captured_at,
        storage_uri=storage_uri,
        device_id=device_id,
    )
    tmp_jpg.unlink(missing_ok=True)

    # 4. Envoi détection
    r_det = client.post("/detections", res["detection"])
    print(f"3. POST /detections -> {r_det.status} ({r_det.outcome}) | {r_det.body}")

    # 5. Envoi incidents
    for inc in res["incidents_created"]:
        r_inc = client.post("/incidents", inc)
        print(f"4. POST /incidents  -> {r_inc.status} ({r_inc.outcome}) | {r_inc.body}")

    # 6. Envoi alertes
    for al in res["alerts"]:
        r_al = client.post("/alerts", al)
        print(f"5. POST /alerts     -> {r_al.status} ({r_al.outcome}) | {r_al.body}")

    print("=" * 60)
    return 0


if __name__ == "__main__":
    sys.exit(main())
