"""
SafeSite Africa — Pôle IA
Analyse de scène complémentaire (vision-langage, type CLIP) — Document 05 §9-11.

Règles du Document 05 respectées :
  * CLIP n'analyse PAS toutes les images : seulement les scènes ambiguës
    (EPI « unknown », travail en hauteur, trou, confiance faible) ;
  * ses résultats restent identifiables (champ scene_analysis du contrat) et
    ne remplacent jamais les classes YOLO ;
  * il est optionnel : sans fichiers de modèle, le pipeline fonctionne normalement.

Fichiers attendus dans pole_ia/models/ (produits par tools/build_clip_prompts.py) :
  * clip_image_encoder.onnx   — encodeur d'image (entrée [1, 3, 224, 224])
  * clip_prompts.npz          — ``labels`` (str) et ``embeddings`` (N, D) normalisés
"""

from __future__ import annotations

from pathlib import Path
from typing import Dict, List, Optional, Union

import cv2
import numpy as np

MODELS = Path(__file__).resolve().parent.parent / "models"
CLIP_MEAN = np.array([0.48145466, 0.4578275, 0.40821073], dtype=np.float32)
CLIP_STD = np.array([0.26862954, 0.26130258, 0.27577711], dtype=np.float32)


class SceneAnalyzer:
    """Analyseur désactivé (comportement par défaut)."""
    enabled = False
    model_name: Optional[str] = None

    def should_run(self, scene) -> bool:
        return False

    def analyze(self, image_bgr: np.ndarray) -> List[Dict[str, float]]:
        return []


class ClipOnnxAnalyzer(SceneAnalyzer):
    enabled = True

    def __init__(self, encoder: Union[str, Path] = MODELS / "clip_image_encoder.onnx",
                 prompts: Union[str, Path] = MODELS / "clip_prompts.npz",
                 min_confidence: float = 0.30, temperature: float = 100.0,
                 model_name: str = "clip", num_threads: int = 2):
        import onnxruntime as ort
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = num_threads
        self.session = ort.InferenceSession(str(encoder), opts, providers=["CPUExecutionProvider"])
        inp = self.session.get_inputs()[0]
        self.input_name = inp.name
        self.size = int(inp.shape[2]) if isinstance(inp.shape[2], int) else 224
        data = np.load(str(prompts), allow_pickle=False)
        self.labels = [str(x) for x in data["labels"]]
        emb = data["embeddings"].astype(np.float32)
        self.text = emb / np.linalg.norm(emb, axis=1, keepdims=True)
        self.min_confidence = min_confidence
        self.temperature = temperature
        self.model_name = model_name

    def should_run(self, scene) -> bool:
        """Uniquement sur les scènes ambiguës (Document 05 §11)."""
        if {"HOLE_DETECTED", "UNPROTECTED_HOLE"} & set(scene.flags):
            return True
        for p in scene.persons:
            if p.working_at_height:
                return True
            if p.helmet.state == "unknown" and p.head_visible:
                return True
            if 0 < p.helmet.confidence < 0.6 or 0 < p.safety_vest.confidence < 0.6:
                return True
        return False

    def _preprocess(self, img: np.ndarray) -> np.ndarray:
        h, w = img.shape[:2]
        s = self.size / min(h, w)
        img = cv2.resize(img, (max(self.size, round(w * s)), max(self.size, round(h * s))),
                         interpolation=cv2.INTER_CUBIC)
        h, w = img.shape[:2]
        y, x = (h - self.size) // 2, (w - self.size) // 2
        img = img[y:y + self.size, x:x + self.size]
        rgb = cv2.cvtColor(img, cv2.COLOR_BGR2RGB).astype(np.float32) / 255.0
        rgb = (rgb - CLIP_MEAN) / CLIP_STD
        return np.ascontiguousarray(rgb.transpose(2, 0, 1)[None])

    def analyze(self, image_bgr: np.ndarray) -> List[Dict[str, float]]:
        feat = self.session.run(None, {self.input_name: self._preprocess(image_bgr)})[0].reshape(1, -1)
        feat = feat / np.linalg.norm(feat, axis=1, keepdims=True)
        logits = self.temperature * feat @ self.text.T
        probs = np.exp(logits - logits.max())
        probs = (probs / probs.sum()).ravel()
        order = np.argsort(-probs)
        return [{"label": self.labels[i], "confidence": round(float(probs[i]), 4)}
                for i in order if probs[i] >= self.min_confidence]


def load_scene_analyzer(enabled: bool = True) -> SceneAnalyzer:
    """CLIP si ses fichiers sont présents, sinon analyseur désactivé."""
    if enabled and (MODELS / "clip_image_encoder.onnx").is_file() and (MODELS / "clip_prompts.npz").is_file():
        try:
            return ClipOnnxAnalyzer()
        except Exception:
            pass
    return SceneAnalyzer()
