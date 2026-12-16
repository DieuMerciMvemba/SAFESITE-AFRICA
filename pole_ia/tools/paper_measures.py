"""
SafeSite Africa — Pôle IA
Mesures brutes pour l'article A2MRA (un CSV par mesure, une ligne par événement).

Depuis la racine du projet (dossier qui contient pole_ia/) :

  # 1. Temps par image (>= 500 images), modèle INT8
  python -m pole_ia.tools.paper_measures latency --images pole_ia/test --n 500 --out mesures/latency_rpi5_int8.csv
  #    même chose en FP32 :
  python -m pole_ia.tools.paper_measures latency --model pole_ia/models/safesite_yolov8n.onnx --n 500 --out mesures/latency_rpi5_fp32.csv

  # 2. Température et fréquence CPU toutes les 5 s pendant 30 min (à lancer en parallèle de 1)
  python -m pole_ia.tools.paper_measures thermal --interval 5 --duration 1800 --out mesures/thermal_rpi5.csv

  # 3. Délai IA -> ESP32 sur 100 alertes (URL de commande de l'ESP32)
  python -m pole_ia.tools.paper_measures alert-delay --url http://192.168.4.1/alert --n 100 --out mesures/alert_delay.csv

  # 4. Trace d'un incident réel (dossier d'images successives d'une même caméra)
  python -m pole_ia.tools.paper_measures incident-trace --images mes_images/ --interval 1 --out mesures/incident_trace.csv
"""

from __future__ import annotations

import argparse
import csv
import json
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import List

ROOT = Path(__file__).resolve().parents[1]


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def _images(folder: str) -> List[Path]:
    files = sorted(p for p in Path(folder).iterdir()
                   if p.suffix.lower() in (".jpg", ".jpeg", ".png")
                   and not p.stem.endswith(("_resultat", "_pipeline")))
    if not files:
        raise SystemExit(f"Aucune image dans {folder}")
    return files


def _writer(path: str, header: List[str]):
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    fh = open(out, "w", newline="", encoding="utf-8")
    w = csv.writer(fh)
    w.writerow(header)
    return fh, w


def cmd_latency(a) -> None:
    from pole_ia.pipeline import SafeSitePipeline
    pipe = SafeSitePipeline(model_path=a.model, temporal_confirmation=False)
    pipe.detector.warmup()
    imgs = _images(a.images)
    fh, w = _writer(a.out, ["timestamp_utc", "machine", "model", "image", "inference_ms", "pipeline_ms"])
    import platform
    machine = a.machine or f"{platform.machine()}-{platform.node()}"
    for k in range(a.n):
        path = imgs[k % len(imgs)]
        pipe.reset()
        t0 = time.perf_counter()
        res = pipe.process(path)
        total = (time.perf_counter() - t0) * 1000
        w.writerow([_now_iso(), machine, Path(a.model).name, path.name,
                    res["detection"]["model"]["inference_time_ms"], round(total, 2)])
        if k % 50 == 0:
            fh.flush()
            print(f"{k}/{a.n}")
    fh.close()
    print(f"OK -> {a.out}")


def _read(path: str):
    try:
        return Path(path).read_text().strip()
    except OSError:
        return None


def cmd_thermal(a) -> None:
    fh, w = _writer(a.out, ["timestamp_utc", "t_s", "temp_c", "cpu_mhz", "throttled"])
    import subprocess
    t0 = time.time()
    while time.time() - t0 <= a.duration:
        temp = _read("/sys/class/thermal/thermal_zone0/temp")
        freq = _read("/sys/devices/system/cpu/cpu0/cpufreq/scaling_cur_freq")
        try:
            thr = subprocess.run(["vcgencmd", "get_throttled"], capture_output=True, text=True,
                                 timeout=2).stdout.strip().split("=")[-1]
        except Exception:
            thr = ""
        w.writerow([_now_iso(), round(time.time() - t0, 1),
                    round(int(temp) / 1000, 1) if temp else "",
                    round(int(freq) / 1000) if freq else "", thr])
        fh.flush()
        time.sleep(a.interval)
    fh.close()
    print(f"OK -> {a.out}")


def cmd_alert_delay(a) -> None:
    fh, w = _writer(a.out, ["k", "t_send_utc", "t_response_utc", "delay_ms", "http_status"])
    for k in range(a.n):
        alert = {"alert_id": f"bench-{k}", "priority": "HIGH",
                 "channels": ["local_vibration", "local_sound"], "message": "benchmark",
                 "timestamp": _now_iso()}
        req = urllib.request.Request(a.url, data=json.dumps(alert).encode("utf-8"), method="POST",
                                     headers={"Content-Type": "application/json"})
        sent = _now_iso()
        t0 = time.perf_counter()
        try:
            with urllib.request.urlopen(req, timeout=a.timeout) as resp:
                status = resp.status
        except Exception as exc:
            status = f"error: {exc}"
        w.writerow([k, sent, _now_iso(), round((time.perf_counter() - t0) * 1000, 2), status])
        fh.flush()
        time.sleep(a.pause)
    fh.close()
    print(f"OK -> {a.out}")


def cmd_incident_trace(a) -> None:
    from pole_ia.pipeline import SafeSitePipeline
    pipe = SafeSitePipeline(model_path=a.model, temporal_confirmation=True)
    pipe.detector.warmup()
    fh, w = _writer(a.out, ["timestamp_utc", "image", "rule_id", "incident_type", "subject", "status",
                            "score_R", "level", "decision_confidence_C", "alert_sent", "alert_channels"])
    t0 = time.time()
    for k, path in enumerate(_images(a.images)):
        now = t0 + k * a.interval
        res = pipe.process(path, now=now)
        ts = datetime.fromtimestamp(now, tz=timezone.utc).isoformat(timespec="milliseconds")
        alerts = {al["incident_id"]: al for al in res["alerts"]}
        incidents = {i["incident_type"]: i["incident_id"]
                     for i in res["incidents_created"] + res["incidents_updated"]}
        for c in res["candidates"]:
            al = alerts.get(incidents.get(c["incident_type"], ""))
            w.writerow([ts, path.name, c["rule_id"], c["incident_type"], c["subject"], c["status"],
                        c["score"], c["level"], c["decision_confidence"],
                        bool(al), "|".join(al["channels"]) if al else ""])
    fh.close()
    print(f"OK -> {a.out}")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Mesures brutes SafeSite pour l'article")
    sub = ap.add_subparsers(dest="cmd", required=True)
    default_model = str(ROOT / "models" / "safesite_yolov8n_int8.onnx")

    p = sub.add_parser("latency")
    p.add_argument("--images", default=str(ROOT / "test"))
    p.add_argument("--model", default=default_model)
    p.add_argument("--n", type=int, default=500)
    p.add_argument("--machine", default=None)
    p.add_argument("--out", required=True)
    p.set_defaults(fn=cmd_latency)

    p = sub.add_parser("thermal")
    p.add_argument("--interval", type=float, default=5)
    p.add_argument("--duration", type=float, default=1800)
    p.add_argument("--out", required=True)
    p.set_defaults(fn=cmd_thermal)

    p = sub.add_parser("alert-delay")
    p.add_argument("--url", required=True)
    p.add_argument("--n", type=int, default=100)
    p.add_argument("--pause", type=float, default=1.0)
    p.add_argument("--timeout", type=float, default=3.0)
    p.add_argument("--out", required=True)
    p.set_defaults(fn=cmd_alert_delay)

    p = sub.add_parser("incident-trace")
    p.add_argument("--images", required=True)
    p.add_argument("--model", default=default_model)
    p.add_argument("--interval", type=float, default=1.0)
    p.add_argument("--out", required=True)
    p.set_defaults(fn=cmd_incident_trace)

    a = ap.parse_args(argv)
    a.fn(a)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
