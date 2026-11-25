"""
SafeSite Africa — Pôle IA
Validation et prétraitement des images (Document 06, étape 3).

  IMAGE RECEIVED → FILE VALID ? → IMAGE DECODABLE ? → QUALITY CHECK → MODEL INPUT
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Tuple, Union

import cv2
import numpy as np

MIN_WIDTH = 64
MIN_HEIGHT = 64
DARK_MEAN = 35.0          # luminosité moyenne en dessous de laquelle l'image est trop sombre
BRIGHT_MEAN = 225.0       # au-dessus : image surexposée (fort soleil)
BLUR_VARIANCE = 30.0      # variance du Laplacien en dessous : image floue


class ImageError(Exception):
    """Image invalide ou illisible. ``code`` reprend les codes d'erreur du contrat."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass
class QualityReport:
    width: int
    height: int
    brightness: float
    blur_variance: float
    warnings: List[str] = field(default_factory=list)

    @property
    def low_visibility(self) -> bool:
        return bool({"too_dark", "overexposed", "blurry"} & set(self.warnings))


@dataclass
class PreparedImage:
    original: np.ndarray            # image BGR d'origine
    tensor: np.ndarray              # [1, 3, S, S] float32 dans [0, 1]
    ratio: float                    # facteur d'échelle appliqué
    pad: Tuple[float, float]        # (dw, dh) padding ajouté
    quality: QualityReport


def load_image(source: Union[str, Path, bytes, np.ndarray]) -> np.ndarray:
    """Charge une image (chemin, octets bruts ou tableau BGR) et vérifie qu'elle est décodable."""
    if isinstance(source, np.ndarray):
        img = source
    elif isinstance(source, (bytes, bytearray)):
        buf = np.frombuffer(source, dtype=np.uint8)
        img = cv2.imdecode(buf, cv2.IMREAD_COLOR) if buf.size else None
    else:
        path = Path(source)
        if not path.is_file():
            raise ImageError("IMAGE_NOT_FOUND", f"Image introuvable : {path.name}")
        # np.fromfile + imdecode gère les chemins Windows avec accents / espaces.
        buf = np.fromfile(str(path), dtype=np.uint8)
        img = cv2.imdecode(buf, cv2.IMREAD_COLOR) if buf.size else None

    if img is None or not isinstance(img, np.ndarray) or img.ndim not in (2, 3):
        raise ImageError("IMAGE_DECODE_FAILED", "Le fichier reçu n'est pas une image décodable.")
    if img.ndim == 2:
        img = cv2.cvtColor(img, cv2.COLOR_GRAY2BGR)
    elif img.shape[2] == 4:
        img = cv2.cvtColor(img, cv2.COLOR_BGRA2BGR)
    return img


def check_quality(img: np.ndarray) -> QualityReport:
    """Contrôle qualité : dimensions minimales, luminosité, netteté."""
    h, w = img.shape[:2]
    if w < MIN_WIDTH or h < MIN_HEIGHT:
        raise ImageError("IMAGE_TOO_SMALL", f"Image trop petite ({w}x{h}), minimum {MIN_WIDTH}x{MIN_HEIGHT}.")
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    brightness = float(gray.mean())
    blur = float(cv2.Laplacian(gray, cv2.CV_64F).var())
    warnings: List[str] = []
    if brightness < DARK_MEAN:
        warnings.append("too_dark")
    if brightness > BRIGHT_MEAN:
        warnings.append("overexposed")
    if blur < BLUR_VARIANCE:
        warnings.append("blurry")
    return QualityReport(w, h, round(brightness, 1), round(blur, 1), warnings)


def letterbox(img: np.ndarray, size: int = 640, color=(114, 114, 114)):
    """Redimensionne sans déformation et complète avec un padding gris (format YOLO)."""
    h, w = img.shape[:2]
    r = min(size / h, size / w)
    new_w, new_h = int(round(w * r)), int(round(h * r))
    dw, dh = (size - new_w) / 2, (size - new_h) / 2
    if (w, h) != (new_w, new_h):
        img = cv2.resize(img, (new_w, new_h), interpolation=cv2.INTER_LINEAR)
    top, bottom = int(round(dh - 0.1)), int(round(dh + 0.1))
    left, right = int(round(dw - 0.1)), int(round(dw + 0.1))
    padded = cv2.copyMakeBorder(img, top, bottom, left, right, cv2.BORDER_CONSTANT, value=color)
    return padded, r, (dw, dh)


def to_tensor(img_bgr: np.ndarray) -> np.ndarray:
    """BGR HWC uint8 → RGB CHW float32 [0, 1] avec dimension batch."""
    rgb = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2RGB)
    chw = np.transpose(rgb.astype(np.float32) / 255.0, (2, 0, 1))
    return np.ascontiguousarray(chw[np.newaxis, ...])


def prepare(source: Union[str, Path, bytes, np.ndarray], size: int = 640) -> PreparedImage:
    """Chaîne complète : chargement → contrôle qualité → letterbox → tenseur."""
    img = load_image(source)
    quality = check_quality(img)
    padded, ratio, pad = letterbox(img, size)
    return PreparedImage(original=img, tensor=to_tensor(padded), ratio=ratio, pad=pad, quality=quality)
