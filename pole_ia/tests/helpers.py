"""Outils communs aux tests : faux détecteur scripté, images synthétiques."""

import numpy as np

from pole_ia.core.detector import RawDetection

W, H = 640, 480


def raw(name, conf, box):
    return RawDetection(0, name, name, conf, tuple(int(v) for v in box))


def noise_image(w=W, h=H, seed=0):
    """Image texturée (évite l'avertissement « image floue »)."""
    return np.random.default_rng(seed).integers(40, 200, (h, w, 3), dtype=np.uint8)


class FakeDetector:
    """Remplace le modèle ONNX : renvoie la liste de détections qu'on lui donne."""

    input_size = 640
    model_name = "fake_detector"
    model_version = "test"

    def __init__(self, detections=None):
        self.detections = detections or []

    def warmup(self, runs=1):
        pass

    def detect(self, prepared):
        return list(self.detections), 5
