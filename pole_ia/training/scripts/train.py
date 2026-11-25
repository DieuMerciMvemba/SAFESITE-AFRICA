"""
SafeSite Africa — Pôle IA
Entraînement / fine-tuning YOLOv8 (STRATEGIE_ENTRAINEMENT.md §5).

À lancer sur une machine avec GPU (Colab, Kaggle) ou en local :

    pip install ultralytics
    python pole_ia/training/scripts/train.py --data pole_ia/training/data/safesite_data.yaml \\
        --model yolov8n.pt --epochs 80 --name safesite_v2

Le meilleur checkpoint est copié dans pole_ia/training/weights/<name>_best.pt
et les métriques de validation par classe dans <name>_metrics.json.
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path

WEIGHTS = Path(__file__).resolve().parent.parent / "weights"

# Hyperparamètres de référence (STRATEGIE_ENTRAINEMENT.md) : augmentations
# lumineuses fortes pour le soleil et les ombres des chantiers.
DEFAULTS = dict(imgsz=640, epochs=80, batch=16, patience=15, optimizer="AdamW", lr0=0.01,
                cos_lr=True, mosaic=1.0, fliplr=0.5, hsv_h=0.015, hsv_s=0.6, hsv_v=0.5,
                degrees=5.0, scale=0.5, close_mosaic=10, seed=0, deterministic=True)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Entraînement YOLOv8 SafeSite")
    ap.add_argument("--data", required=True, help="Fichier safesite_data.yaml")
    ap.add_argument("--model", default="yolov8n.pt", help="Poids de départ (yolov8n.pt, yolov8s.pt, best.pt…)")
    ap.add_argument("--name", default="safesite_v2")
    ap.add_argument("--project", default=str(WEIGHTS / "runs"))
    ap.add_argument("--device", default=None, help="0 pour le GPU, cpu sinon")
    for key, val in DEFAULTS.items():
        if isinstance(val, bool):
            continue
        ap.add_argument(f"--{key}", type=type(val), default=val)
    args = ap.parse_args(argv)

    try:
        from ultralytics import YOLO
    except ImportError:
        print("❌ ultralytics n'est pas installé : pip install ultralytics")
        return 1

    params = {k: getattr(args, k) for k in DEFAULTS if not isinstance(DEFAULTS[k], bool)}
    params["deterministic"] = True
    model = YOLO(args.model)
    model.train(data=args.data, project=args.project, name=args.name, device=args.device,
                exist_ok=True, **params)

    run_dir = Path(args.project) / args.name
    best = run_dir / "weights" / "best.pt"
    WEIGHTS.mkdir(parents=True, exist_ok=True)
    if best.is_file():
        shutil.copy2(best, WEIGHTS / f"{args.name}_best.pt")

    # Validation sur le split test (images jamais vues pendant l'entraînement).
    metrics = YOLO(str(best)).val(data=args.data, split="test", imgsz=args.imgsz)
    names = metrics.names
    per_class = {}
    for i, cid in enumerate(metrics.box.ap_class_index):
        p, r, ap50, ap = metrics.box.class_result(i)
        per_class[names[int(cid)]] = {"precision": round(float(p), 4), "recall": round(float(r), 4),
                                      "map50": round(float(ap50), 4), "map50_95": round(float(ap), 4)}
    summary = {"model": args.model, "data": args.data, "params": params,
               "map50": round(float(metrics.box.map50), 4), "map50_95": round(float(metrics.box.map), 4),
               "par_classe": per_class}
    (WEIGHTS / f"{args.name}_metrics.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False),
                                                       encoding="utf-8")
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
