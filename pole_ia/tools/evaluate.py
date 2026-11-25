"""
SafeSite Africa — Pôle IA
Évaluation d'un modèle ONNX sur un jeu annoté au format YOLO (Document 10, Roadmap phase 2).

Calcule par classe : précision, rappel, F1, AP@50, TP / FP / FN, et la
matrice des confusions entre classes. Les classes du modèle et du dataset
sont comparées par leur nom canonique SafeSite (helmet, no_helmet, …).

    python -m pole_ia.tools.evaluate --model pole_ia/models/safesite_yolov8n.onnx \\
        --data pole_ia/training/data --split test --out pole_ia/docs/evaluation
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from pathlib import Path
from typing import Dict, List, Tuple

import numpy as np

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from pole_ia.core.detector import Detector, canonical_name
from pole_ia.core.preprocessor import prepare
from pole_ia.training.scripts.prepare_dataset import read_names_from_yaml

IMAGE_EXT = (".jpg", ".jpeg", ".png", ".bmp", ".webp")


def iou(a, b) -> float:
    x1, y1, x2, y2 = max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])
    inter = max(0, x2 - x1) * max(0, y2 - y1)
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / union if union > 0 else 0.0


def average_precision(confs: List[float], tps: List[int], n_gt: int) -> float:
    """AP par interpolation sur tous les points (méthode COCO / VOC 2010)."""
    if n_gt == 0 or not confs:
        return 0.0
    order = np.argsort(-np.array(confs))
    tp = np.array(tps)[order]
    ctp, cfp = np.cumsum(tp), np.cumsum(1 - tp)
    recall = ctp / n_gt
    precision = ctp / np.maximum(ctp + cfp, 1e-9)
    mrec = np.concatenate([[0.0], recall, [1.0]])
    mpre = np.concatenate([[1.0], precision, [0.0]])
    for i in range(len(mpre) - 2, -1, -1):
        mpre[i] = max(mpre[i], mpre[i + 1])
    idx = np.where(mrec[1:] != mrec[:-1])[0]
    return float(np.sum((mrec[idx + 1] - mrec[idx]) * mpre[idx + 1]))


def load_labels(label_file: Path, names: Dict[int, str], w: int, h: int) -> List[Tuple[str, tuple]]:
    out = []
    if not label_file.is_file():
        return out
    for line in label_file.read_text(encoding="utf-8").splitlines():
        p = line.split()
        if len(p) != 5:
            continue
        cid, cx, cy, bw, bh = int(p[0]), *map(float, p[1:])
        out.append((canonical_name(names[cid]),
                    ((cx - bw / 2) * w, (cy - bh / 2) * h, (cx + bw / 2) * w, (cy + bh / 2) * h)))
    return out


def evaluate(detector: Detector, images: List[Path], labels_dir: Path, names: Dict[int, str],
             iou_thr: float = 0.5) -> dict:
    stats = defaultdict(lambda: {"confs": [], "tps": [], "n_gt": 0})
    confusion = defaultdict(int)
    latencies = []
    for img_path in images:
        prepared = prepare(img_path, detector.input_size)
        h, w = prepared.original.shape[:2]
        gts = load_labels(labels_dir / f"{img_path.stem}.txt", names, w, h)
        preds, ms = detector.detect(prepared)
        latencies.append(ms)
        for cls, _ in gts:
            stats[cls]["n_gt"] += 1
        used = set()
        for d in sorted(preds, key=lambda d: -d.confidence):
            best, best_iou = None, iou_thr
            for j, (cls, box) in enumerate(gts):
                if j in used or cls != d.class_name:
                    continue
                v = iou(d.box, box)
                if v >= best_iou:
                    best, best_iou = j, v
            stats[d.class_name]["confs"].append(d.confidence)
            if best is not None:
                used.add(best)
                stats[d.class_name]["tps"].append(1)
            else:
                stats[d.class_name]["tps"].append(0)
                # Faux positif : est-ce une confusion avec une autre classe ?
                for cls, box in gts:
                    if cls != d.class_name and iou(d.box, box) >= iou_thr:
                        confusion[f"{cls} → {d.class_name}"] += 1
                        break

    per_class = {}
    for cls, s in sorted(stats.items()):
        tp = int(sum(s["tps"]))
        fp = len(s["tps"]) - tp
        fn = s["n_gt"] - tp
        p = tp / (tp + fp) if tp + fp else 0.0
        r = tp / s["n_gt"] if s["n_gt"] else 0.0
        f1 = 2 * p * r / (p + r) if p + r else 0.0
        per_class[cls] = {"gt": s["n_gt"], "tp": tp, "fp": fp, "fn": fn, "precision": round(p, 4),
                          "recall": round(r, 4), "f1": round(f1, 4),
                          "ap50": round(average_precision(s["confs"], s["tps"], s["n_gt"]), 4)}
    with_gt = [c for c in per_class.values() if c["gt"] > 0]
    return {
        "images": len(images),
        "iou_threshold": iou_thr,
        "conf_threshold": detector.conf_threshold,
        "map50": round(float(np.mean([c["ap50"] for c in with_gt])) if with_gt else 0.0, 4),
        "latence_inference_ms": {"p50": float(np.percentile(latencies, 50)) if latencies else None,
                                 "p95": float(np.percentile(latencies, 95)) if latencies else None},
        "par_classe": per_class,
        "confusions": dict(sorted(confusion.items(), key=lambda kv: -kv[1])),
    }


def to_markdown(report: dict, title: str) -> str:
    lines = [f"# {title}", "", f"* Images : {report['images']}  ",
             f"* mAP@50 : **{report['map50']:.3f}** (IoU ≥ {report['iou_threshold']}, "
             f"confiance ≥ {report['conf_threshold']})  ",
             f"* Latence d'inférence p50 / p95 : {report['latence_inference_ms']['p50']} / "
             f"{report['latence_inference_ms']['p95']} ms", "",
             "| Classe | GT | TP | FP | FN | Précision | Rappel | F1 | AP@50 |",
             "|---|---|---|---|---|---|---|---|---|"]
    for cls, c in report["par_classe"].items():
        lines.append(f"| {cls} | {c['gt']} | {c['tp']} | {c['fp']} | {c['fn']} | {c['precision']:.2f} | "
                     f"{c['recall']:.2f} | {c['f1']:.2f} | {c['ap50']:.2f} |")
    if report["confusions"]:
        lines += ["", "## Confusions principales (réel → prédit)", ""]
        lines += [f"* {k} : {v}" for k, v in list(report["confusions"].items())[:15]]
    return "\n".join(lines) + "\n"


def main(argv=None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="Évaluation par classe d'un modèle ONNX SafeSite")
    ap.add_argument("--model", required=True)
    ap.add_argument("--data", required=True, help="Dossier dataset (images/<split>, labels/<split>, *.yaml)")
    ap.add_argument("--split", default="test")
    ap.add_argument("--conf", type=float, default=0.25)
    ap.add_argument("--iou", type=float, default=0.5)
    ap.add_argument("--out", default=None, help="Dossier où écrire evaluation.json et evaluation.md")
    args = ap.parse_args(argv)

    data = Path(args.data)
    names = read_names_from_yaml(data)
    images = sorted(p for p in (data / "images" / args.split).iterdir() if p.suffix.lower() in IMAGE_EXT)
    det = Detector(args.model, conf_threshold=args.conf)
    report = evaluate(det, images, data / "labels" / args.split, names, args.iou)
    report["model"] = Path(args.model).name
    md = to_markdown(report, f"Évaluation — {Path(args.model).name} — split {args.split}")
    print(md)
    if args.out:
        out = Path(args.out)
        out.mkdir(parents=True, exist_ok=True)
        stem = Path(args.model).stem
        (out / f"evaluation_{stem}.json").write_text(json.dumps(report, indent=2, ensure_ascii=False),
                                                     encoding="utf-8")
        (out / f"evaluation_{stem}.md").write_text(md, encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
