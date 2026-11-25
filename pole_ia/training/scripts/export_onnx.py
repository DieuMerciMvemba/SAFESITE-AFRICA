"""
SafeSite Africa — Pôle IA
Export ONNX et quantification pour le Raspberry Pi (Document 05, Roadmap phase 2 et 4).

1. Export PyTorch → ONNX (nécessite ultralytics) :
    python pole_ia/training/scripts/export_onnx.py --weights pole_ia/training/weights/safesite_v2_best.pt

2. Quantification INT8 d'un ONNX existant (onnxruntime seul suffit) :
    python pole_ia/training/scripts/export_onnx.py --onnx pole_ia/models/safesite_yolov8n.onnx \\
        --int8 --calib pole_ia/test

Le modèle INT8 statique utilise des images de calibration (100 à 300 images
représentatives du chantier). Sans --calib, une quantification dynamique est faite.
"""

from __future__ import annotations

import argparse
import re
import shutil
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

MODELS = Path(__file__).resolve().parents[2] / "models"


def export_from_weights(weights: Path, imgsz: int = 640, opset: int = 12) -> Path:
    from ultralytics import YOLO
    out = YOLO(str(weights)).export(format="onnx", opset=opset, simplify=True, dynamic=False, imgsz=imgsz)
    return Path(out)


def check_model(path: Path) -> None:
    import onnx
    import onnxruntime as ort
    onnx.checker.check_model(onnx.load(str(path)))
    sess = ort.InferenceSession(str(path), providers=["CPUExecutionProvider"])
    inp = sess.get_inputs()[0]
    size = inp.shape[2] if isinstance(inp.shape[2], int) else 640
    out = sess.run(None, {inp.name: np.zeros((1, 3, size, size), dtype=np.float32)})
    print(f"✅ {path.name} valide — entrée {inp.shape}, sortie {list(out[0].shape)}")


class _ImageReader:
    """Lecteur de calibration pour la quantification statique."""

    def __init__(self, folder: Path, input_name: str, size: int, limit: int = 300):
        from pole_ia.core.preprocessor import prepare
        files = sorted(p for p in folder.rglob("*") if p.suffix.lower() in (".jpg", ".jpeg", ".png")
                       and not p.stem.endswith(("_resultat", "_pipeline")))[:limit]
        self._data = iter([{input_name: prepare(f, size).tensor} for f in files])
        self.count = len(files)

    def get_next(self):
        return next(self._data, None)


def _detect_head_prefix(model) -> str:
    """Préfixe du dernier module (la tête Detect), ex. '/model.22/'."""
    ids = [int(m.group(1)) for n in model.graph.node for m in [re.match(r"^/model\.(\d+)/", n.name)] if m]
    return f"/model.{max(ids)}/" if ids else ""


def quantize_int8(src: Path, dst: Path, calib: Path = None) -> Path:
    import onnxruntime as ort
    from onnxruntime.quantization import QuantFormat, QuantType, quantize_dynamic, quantize_static
    from onnxruntime.quantization.shape_inference import quant_pre_process

    import onnx
    from onnx import version_converter

    pre = dst.with_name(dst.stem + "_pre.onnx")
    model = onnx.load(str(src))
    meta = {p.key: p.value for p in model.metadata_props}
    opset = max(o.version for o in model.opset_import if o.domain in ("", "ai.onnx"))
    if opset < 13:   # la quantification par canal (QDQ, axis) exige l'opset 13
        model = version_converter.convert_version(model, 13)
        up = dst.with_name(dst.stem + "_op13.onnx")
        onnx.save(model, str(up))
        src = up
    quant_pre_process(str(src), str(pre), skip_symbolic_shape=True)
    if calib:
        sess = ort.InferenceSession(str(src), providers=["CPUExecutionProvider"])
        inp = sess.get_inputs()[0]
        reader = _ImageReader(calib, inp.name, inp.shape[2] if isinstance(inp.shape[2], int) else 640)
        if reader.count == 0:
            raise ValueError(f"Aucune image de calibration dans {calib}")
        print(f"Calibration INT8 statique sur {reader.count} image(s)…")
        # La tête de détection YOLOv8 concatène des coordonnées (0-640) et des scores (0-1) :
        # la quantifier écrase les scores. On la laisse en FP32 (seuls ses premiers blocs conv
        # sont quantifiés).
        head_keep = re.compile(r"^/model\.\d+/cv[23]\.\d/cv[23]\.\d\.[01]/")
        last = _detect_head_prefix(onnx.load(str(pre)))
        exclude = [n.name for n in onnx.load(str(pre)).graph.node
                   if last and n.name.startswith(last) and not head_keep.match(n.name)]
        quantize_static(str(pre), str(dst), reader, quant_format=QuantFormat.QDQ,
                        activation_type=QuantType.QUInt8, weight_type=QuantType.QInt8,
                        per_channel=True, nodes_to_exclude=exclude)
    else:
        quantize_dynamic(str(pre), str(dst), weight_type=QuantType.QUInt8)
    pre.unlink(missing_ok=True)
    dst.with_name(dst.stem + "_op13.onnx").unlink(missing_ok=True)
    # Conserver les métadonnées Ultralytics (noms des classes, imgsz…) dans le modèle quantifié.
    if meta:
        q = onnx.load(str(dst))
        existing = {p.key for p in q.metadata_props}
        for k, v in meta.items():
            if k not in existing:
                q.metadata_props.add(key=k, value=v)
        onnx.save(q, str(dst))
    return dst


def main(argv=None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="Export ONNX et quantification SafeSite")
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--weights", help="Checkpoint PyTorch best.pt")
    src.add_argument("--onnx", help="Modèle ONNX existant")
    ap.add_argument("--imgsz", type=int, default=640)
    ap.add_argument("--name", default="safesite_yolov8n", help="Nom du fichier dans pole_ia/models/")
    ap.add_argument("--int8", action="store_true", help="Produire aussi une version INT8")
    ap.add_argument("--calib", default=None, help="Dossier d'images de calibration (INT8 statique)")
    args = ap.parse_args(argv)

    MODELS.mkdir(parents=True, exist_ok=True)
    if args.weights:
        onnx_path = export_from_weights(Path(args.weights), args.imgsz)
        target = MODELS / f"{args.name}.onnx"
        if target.exists():
            shutil.copy2(target, target.with_suffix(".onnx.bak"))
        shutil.copy2(onnx_path, target)
        onnx_path = target
    else:
        onnx_path = Path(args.onnx)
    check_model(onnx_path)

    if args.int8:
        dst = onnx_path.with_name(onnx_path.stem + "_int8.onnx")
        quantize_int8(onnx_path, dst, Path(args.calib) if args.calib else None)
        check_model(dst)
        mb = lambda p: p.stat().st_size / 1e6
        print(f"Taille : FP32 {mb(onnx_path):.1f} Mo → INT8 {mb(dst):.1f} Mo")
    return 0


if __name__ == "__main__":
    sys.exit(main())
