"""
SafeSite Africa — Pôle IA
Moteur d'inférence YOLOv8 au format ONNX (Document 05, Document 06 étape 4).

Le détecteur ne prend aucune décision HSE : il renvoie seulement des objets
(boîte, classe, confiance). Les noms de classes du modèle sont normalisés en
snake_case pour le contrat (ex. ``Hardhat`` → ``helmet``).
"""

from __future__ import annotations

import ast
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Tuple, Union

import cv2
import numpy as np
import onnxruntime as ort

from .preprocessor import PreparedImage

DEFAULT_MODEL_PATH = Path(__file__).resolve().parent.parent / "models" / "safesite_yolov8n.onnx"

#: Classes du modèle baseline (dataset Roboflow Construction-Site-Safety).
DEFAULT_MODEL_CLASSES = {
    0: "Hardhat", 1: "Mask", 2: "NO-Hardhat", 3: "NO-Mask", 4: "NO-Safety Vest",
    5: "Person", 6: "Safety Cone", 7: "Safety Vest", 8: "machinery", 9: "vehicle",
}

#: Nom du modèle → nom canonique SafeSite (snake_case, contrat section 3).
CANONICAL_NAMES = {
    "hardhat": "helmet", "helmet": "helmet", "hard_hat": "helmet",
    "no-hardhat": "no_helmet", "no_helmet": "no_helmet",
    "safety vest": "safety_vest", "safety_vest": "safety_vest", "vest": "safety_vest",
    "no-safety vest": "no_safety_vest", "no_safety_vest": "no_safety_vest",
    "person": "person",
    "mask": "mask", "no-mask": "no_mask",
    "safety cone": "safety_cone",
    "machinery": "machinery", "vehicle": "vehicle",
    "fire": "fire", "smoke": "smoke",
    "harness": "harness", "safety harness": "harness", "no-harness": "no_harness", "no_harness": "no_harness",
    "ladder": "ladder", "scaffold": "scaffold", "scaffolding": "scaffold",
    "hole": "hole", "excavation": "excavation", "trench": "trench",
    "barrier": "barrier", "guardrail": "guardrail", "fence": "fence",
}


def canonical_name(model_name: str) -> str:
    key = model_name.strip().lower()
    return CANONICAL_NAMES.get(key, key.replace(" ", "_").replace("-", "_"))


@dataclass
class RawDetection:
    class_id: int
    class_name: str          # nom canonique SafeSite
    model_class_name: str    # nom d'origine dans le modèle
    confidence: float
    box: Tuple[int, int, int, int]   # (x_min, y_min, x_max, y_max) en pixels de l'image d'origine

    @property
    def width(self) -> int:
        return self.box[2] - self.box[0]

    @property
    def height(self) -> int:
        return self.box[3] - self.box[1]


class Detector:
    """Charge le modèle ONNX une seule fois et exécute l'inférence sur CPU."""

    def __init__(
        self,
        model_path: Union[str, Path] = DEFAULT_MODEL_PATH,
        conf_threshold: float = 0.25,
        iou_threshold: float = 0.45,
        num_threads: int = 4,
        model_name: Optional[str] = None,
        model_version: str = "1.0",
    ):
        self.model_path = Path(model_path)
        if not self.model_path.is_file():
            raise FileNotFoundError(f"Modèle ONNX introuvable : {self.model_path}")
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = num_threads
        self.session = ort.InferenceSession(str(self.model_path), opts, providers=["CPUExecutionProvider"])
        inp = self.session.get_inputs()[0]
        self.input_name = inp.name
        shape = inp.shape
        self.input_size = int(shape[2]) if isinstance(shape[2], int) else 640
        self.conf_threshold = conf_threshold
        self.iou_threshold = iou_threshold
        self.model_name = model_name or self.model_path.stem   # ex. safesite_yolov8n_int8
        self.model_version = model_version
        self.class_names = self._read_class_names()

    def _read_class_names(self) -> Dict[int, str]:
        """Lit les noms de classes dans les métadonnées Ultralytics, sinon valeur par défaut."""
        try:
            meta = self.session.get_modelmeta().custom_metadata_map
            if "names" in meta:
                names = ast.literal_eval(meta["names"])
                return {int(k): str(v) for k, v in names.items()}
        except Exception:  # métadonnées absentes ou illisibles
            pass
        return dict(DEFAULT_MODEL_CLASSES)

    def warmup(self, runs: int = 2) -> None:
        dummy = np.zeros((1, 3, self.input_size, self.input_size), dtype=np.float32)
        for _ in range(runs):
            self.session.run(None, {self.input_name: dummy})

    def detect(self, prepared: PreparedImage) -> Tuple[List[RawDetection], int]:
        """Retourne (détections, temps d'inférence en ms)."""
        t0 = time.perf_counter()
        outputs = self.session.run(None, {self.input_name: prepared.tensor})
        inference_ms = int(round((time.perf_counter() - t0) * 1000))
        h, w = prepared.original.shape[:2]
        dets = self.postprocess(outputs[0], (h, w), prepared.ratio, prepared.pad)
        return dets, inference_ms

    def postprocess(self, raw: np.ndarray, orig_hw: Tuple[int, int], ratio: float,
                    pad: Tuple[float, float]) -> List[RawDetection]:
        """Décode la sortie YOLOv8 [1, 4+C, N], applique la NMS par classe et reprojette les boîtes."""
        orig_h, orig_w = orig_hw
        dw, dh = pad
        preds = raw[0].T                       # [N, 4+C]
        scores = preds[:, 4:]
        cids = np.argmax(scores, axis=1)
        confs = scores[np.arange(len(preds)), cids]
        keep = confs >= self.conf_threshold
        if not np.any(keep):
            return []
        preds, confs, cids = preds[keep], confs[keep], cids[keep]

        cx, cy, bw, bh = preds[:, 0], preds[:, 1], preds[:, 2], preds[:, 3]
        x1 = np.clip((cx - bw / 2 - dw) / ratio, 0, orig_w)
        y1 = np.clip((cy - bh / 2 - dh) / ratio, 0, orig_h)
        x2 = np.clip((cx + bw / 2 - dw) / ratio, 0, orig_w)
        y2 = np.clip((cy + bh / 2 - dh) / ratio, 0, orig_h)

        boxes_xywh = np.stack([x1, y1, x2 - x1, y2 - y1], axis=1).tolist()
        idx = cv2.dnn.NMSBoxesBatched(boxes_xywh, confs.astype(float).tolist(), cids.astype(int).tolist(),
                                      self.conf_threshold, self.iou_threshold)
        results: List[RawDetection] = []
        for i in np.array(idx).flatten():
            bx = (int(round(x1[i])), int(round(y1[i])), int(round(x2[i])), int(round(y2[i])))
            if bx[2] <= bx[0] or bx[3] <= bx[1]:
                continue  # boîte dégénérée après découpage aux bords
            cid = int(cids[i])
            model_name = self.class_names.get(cid, f"class_{cid}")
            results.append(RawDetection(cid, canonical_name(model_name), model_name, float(confs[i]), bx))
        results.sort(key=lambda d: d.confidence, reverse=True)
        return results

    @property
    def available_classes(self) -> List[str]:
        return sorted({canonical_name(n) for n in self.class_names.values()})
