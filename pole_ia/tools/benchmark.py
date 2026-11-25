"""
SafeSite Africa — Pôle IA
Benchmark du modèle et du pipeline complet (Roadmap phases 2, 4 et 5).

Mesure pour chaque modèle : temps de chargement, latence d'inférence (p50 / p95),
latence du pipeline complet, mémoire, CPU et température (sur Raspberry Pi).

    python -m pole_ia.tools.benchmark --images pole_ia/test --runs 30 \\
        --models pole_ia/models/safesite_yolov8n.onnx pole_ia/models/safesite_yolov8n_int8.onnx \\
        --out pole_ia/docs/benchmark

Option --duration 600 : test d'endurance (10 min) qui relève mémoire et
température toutes les 10 s, pour vérifier la stabilité et l'échauffement du Pi.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import List

import numpy as np

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from pole_ia.core.detector import Detector
from pole_ia.core.preprocessor import prepare
from pole_ia.tools import system_monitor as sm

IMAGE_EXT = (".jpg", ".jpeg", ".png")


def _pct(values: List[float], q: float) -> float:
    return round(float(np.percentile(values, q)), 1) if values else None


def bench_model(model: Path, images: List[Path], runs: int, threads: int) -> dict:
    from pole_ia.pipeline import SafeSitePipeline

    rss0 = sm.rss_mb()
    t0 = time.perf_counter()
    det = Detector(model, num_threads=threads)
    load_ms = (time.perf_counter() - t0) * 1000
    det.warmup(3)
    prepared = [prepare(p, det.input_size) for p in images]

    infer = []
    for k in range(runs):
        _, ms = det.detect(prepared[k % len(prepared)])
        infer.append(ms)

    pipe = SafeSitePipeline(detector=det, temporal_confirmation=False)
    full = []
    for k in range(runs):
        pipe.reset()
        s = time.perf_counter()
        pipe.process(images[k % len(images)])
        full.append((time.perf_counter() - s) * 1000)

    return {
        "model": model.name,
        "taille_mo": round(model.stat().st_size / 1e6, 1),
        "threads": threads,
        "chargement_ms": round(load_ms, 1),
        "inference_ms": {"p50": _pct(infer, 50), "p95": _pct(infer, 95), "max": round(max(infer), 1)},
        "pipeline_complet_ms": {"p50": _pct(full, 50), "p95": _pct(full, 95), "max": round(max(full), 1)},
        "images_par_seconde": round(1000 / _pct(full, 50), 1),
        "memoire_rss_mo": sm.rss_mb(),
        "memoire_ajoutee_mo": None if rss0 is None else round(sm.rss_mb() - rss0, 1),
        "temperature_c": sm.cpu_temperature_c(),
    }


def endurance(model: Path, images: List[Path], seconds: int, threads: int) -> dict:
    from pole_ia.pipeline import SafeSitePipeline
    pipe = SafeSitePipeline(model_path=model, temporal_confirmation=True)
    samples, errors, count = [], 0, 0
    start = last = time.time()
    while time.time() - start < seconds:
        try:
            pipe.process(images[count % len(images)])
        except Exception:
            errors += 1
        count += 1
        if time.time() - last >= 10:
            last = time.time()
            samples.append({"t_s": round(last - start), **sm.snapshot()})
    rss = [s["rss_mb"] for s in samples if s["rss_mb"] is not None]
    temps = [s["temperature_c"] for s in samples if s["temperature_c"] is not None]
    return {"duree_s": seconds, "images_traitees": count, "erreurs": errors,
            "memoire_debut_fin_mo": [rss[0], rss[-1]] if rss else None,
            "temperature_max_c": max(temps) if temps else None, "releves": samples}


def to_markdown(report: dict) -> str:
    lines = ["# Benchmark du pipeline IA SafeSite", "",
             f"* Machine : {report['plateforme']['machine']} — {report['plateforme']['system']} "
             f"— {report['plateforme']['cpu_count']} cœurs — Python {report['plateforme']['python']}",
             f"* Date : {report['date']}", f"* Images : {report['images']} — exécutions : {report['runs']}", "",
             "| Modèle | Taille | Inférence p50 / p95 | Pipeline p50 / p95 | Img/s | RAM | Temp. |",
             "|---|---|---|---|---|---|---|"]
    for r in report["modeles"]:
        lines.append(f"| {r['model']} | {r['taille_mo']} Mo | {r['inference_ms']['p50']} / "
                     f"{r['inference_ms']['p95']} ms | {r['pipeline_complet_ms']['p50']} / "
                     f"{r['pipeline_complet_ms']['p95']} ms | {r['images_par_seconde']} | "
                     f"{r['memoire_rss_mo']} Mo | {r['temperature_c'] or '—'} |")
    if report.get("endurance"):
        e = report["endurance"]
        lines += ["", "## Endurance", "",
                  f"* Durée : {e['duree_s']} s — images : {e['images_traitees']} — erreurs : {e['erreurs']}",
                  f"* Mémoire début → fin : {e['memoire_debut_fin_mo']} Mo",
                  f"* Température max : {e['temperature_max_c']} °C"]
    lines += ["", "Cible du contrat : ≤ 150-200 ms par image sur Raspberry Pi 4."]
    return "\n".join(lines) + "\n"


def main(argv=None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="Benchmark SafeSite")
    ap.add_argument("--models", nargs="+", default=[str(Path(__file__).resolve().parents[1] / "models" /
                                                        "safesite_yolov8n.onnx")])
    ap.add_argument("--images", default=str(Path(__file__).resolve().parents[1] / "test"))
    ap.add_argument("--runs", type=int, default=30)
    ap.add_argument("--threads", type=int, default=4)
    ap.add_argument("--duration", type=int, default=0, help="Test d'endurance en secondes (0 = aucun)")
    ap.add_argument("--out", default=None)
    args = ap.parse_args(argv)

    images = sorted(p for p in Path(args.images).iterdir() if p.suffix.lower() in IMAGE_EXT
                    and not p.stem.endswith(("_resultat", "_pipeline")))
    if not images:
        print("Aucune image trouvée.")
        return 1
    report = {"date": time.strftime("%Y-%m-%d %H:%M"), "plateforme": sm.platform_info(),
              "images": len(images), "runs": args.runs,
              "modeles": [bench_model(Path(m), images, args.runs, args.threads) for m in args.models]}
    if args.duration:
        report["endurance"] = endurance(Path(args.models[0]), images, args.duration, args.threads)
    md = to_markdown(report)
    print(md)
    if args.out:
        out = Path(args.out)
        out.mkdir(parents=True, exist_ok=True)
        tag = report["plateforme"]["machine"].replace(" ", "_").replace("/", "_")[:40]
        (out / f"benchmark_{tag}.json").write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
        (out / f"benchmark_{tag}.md").write_text(md, encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
