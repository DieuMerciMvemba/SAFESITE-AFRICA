"""
SafeSite Africa — Pôle IA
Simulateur du dispositif IoT (pour la phase 5 tant que la caméra réelle n'est pas branchée,
et pour rejouer des images réellement capturées par le dispositif).

Flux du contrat (§12) :
  1. le dispositif envoie l'image au backend     POST /api/v1/images  (si --backend)
  2. le service IA analyse l'image               POST /api/v1/ia/analyze
  3. le dispositif applique la décision locale    vibration / son

    python -m pole_ia.tools.iot_simulator pole_ia/test --ia http://127.0.0.1:5001 \\
        --backend http://127.0.0.1:5000 --device safesite-device-001 --interval 1
"""

from __future__ import annotations

import argparse
import json
import mimetypes
import sys
import time
import urllib.request
import uuid
from pathlib import Path
from typing import Dict, Optional, Tuple

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from pole_ia.core.contracts import utc_now_iso


def multipart(fields: Dict[str, str], file_field: str, file_path: Path) -> Tuple[bytes, str]:
    boundary = uuid.uuid4().hex
    parts = []
    for k, v in fields.items():
        parts.append(f"--{boundary}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n".encode())
    mime = mimetypes.guess_type(file_path.name)[0] or "application/octet-stream"
    parts.append(f"--{boundary}\r\nContent-Disposition: form-data; name=\"{file_field}\"; "
                 f"filename=\"{file_path.name}\"\r\nContent-Type: {mime}\r\n\r\n".encode())
    parts.append(file_path.read_bytes())
    parts.append(f"\r\n--{boundary}--\r\n".encode())
    return b"".join(parts), f"multipart/form-data; boundary={boundary}"


def post_multipart(url: str, fields: Dict[str, str], image: Path, timeout: float = 10) -> Tuple[int, dict]:
    body, ctype = multipart(fields, "image", image)
    req = urllib.request.Request(url, data=body, method="POST", headers={"Content-Type": ctype})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")


def send_image(image: Path, ia_url: str, device_id: str, backend_url: Optional[str] = None) -> dict:
    image_id = str(uuid.uuid4())
    fields = {"image_id": image_id, "device_id": device_id, "captured_at": utc_now_iso()}
    if backend_url:
        try:
            status, resp = post_multipart(f"{backend_url.rstrip('/')}/api/v1/images", fields, image)
            if status in (200, 201):
                fields["storage_uri"] = resp.get("storage_uri", "")
        except OSError as exc:
            print(f"   ⚠️ backend injoignable pour l'image ({exc}) — on continue avec le service IA")
    t0 = time.perf_counter()
    status, resp = post_multipart(f"{ia_url.rstrip('/')}/api/v1/ia/analyze", fields, image)
    resp["_http_status"] = status
    resp["_round_trip_ms"] = int((time.perf_counter() - t0) * 1000)
    return resp


def main(argv=None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="Simulateur du dispositif IoT SafeSite")
    ap.add_argument("images", help="Image ou dossier d'images capturées")
    ap.add_argument("--ia", default="http://127.0.0.1:5001")
    ap.add_argument("--backend", default=None)
    ap.add_argument("--device", default="safesite-device-001")
    ap.add_argument("--interval", type=float, default=1.0)
    ap.add_argument("--loop", type=int, default=1, help="Nombre de passages sur le dossier")
    args = ap.parse_args(argv)

    p = Path(args.images)
    files = [p] if p.is_file() else sorted(f for f in p.iterdir() if f.suffix.lower() in (".jpg", ".jpeg", ".png")
                                           and not f.stem.endswith(("_resultat", "_pipeline")))
    for _ in range(args.loop):
        for f in files:
            r = send_image(f, args.ia, args.device, args.backend)
            la = r.get("local_alert") or {}
            action = "—"
            if la.get("required"):
                action = ("🔊 SON + " if la.get("sound") else "") + "📳 VIBRATION " + str(la.get("priority"))
            print(f"📷 {f.name} → HTTP {r['_http_status']} en {r['_round_trip_ms']} ms | "
                  f"incidents : {[i['incident_type'] for i in r.get('incidents', [])]} | action : {action}")
            if r.get("warnings"):
                print(f"   avertissements : {r['warnings']}")
            if not r.get("success", False):
                print(f"   erreur : {r.get('error')}")
            time.sleep(args.interval)
    return 0


if __name__ == "__main__":
    sys.exit(main())
