"""
SafeSite Africa — Pôle IA
Augmentations « terrain africain » (Document 04) : fort soleil, poussière
latéritique, ombres dures, contre-jour.

Ajoute au split train des copies augmentées des images (les boîtes YOLO
restent valides : aucune transformation géométrique).

    python pole_ia/training/scripts/augment_africa.py --data pole_ia/training/data --ratio 0.3
"""

from __future__ import annotations

import argparse
import random
import sys
from pathlib import Path

import cv2
import numpy as np


def strong_sun(img: np.ndarray, rng: random.Random) -> np.ndarray:
    """Surexposition + halo solaire."""
    out = cv2.convertScaleAbs(img, alpha=rng.uniform(1.2, 1.5), beta=rng.uniform(25, 60))
    h, w = out.shape[:2]
    cx, cy = rng.randint(0, w - 1), rng.randint(0, max(1, h // 3))
    yy, xx = np.ogrid[:h, :w]
    radius = max(h, w) * rng.uniform(0.3, 0.6)
    glow = np.clip(1 - np.hypot(xx - cx, yy - cy) / radius, 0, 1)[..., None] * 120
    return np.clip(out.astype(np.float32) + glow, 0, 255).astype(np.uint8)


def laterite_dust(img: np.ndarray, rng: random.Random) -> np.ndarray:
    """Voile de poussière ocre et perte de contraste."""
    dust = np.full_like(img, (60, 110, 170))           # BGR ocre / terre rouge
    alpha = rng.uniform(0.2, 0.45)
    out = cv2.addWeighted(img, 1 - alpha, dust, alpha, 0)
    noise = np.random.default_rng(rng.randint(0, 10**6)).normal(0, 8, img.shape)
    return np.clip(out.astype(np.float32) + noise, 0, 255).astype(np.uint8)


def hard_shadow(img: np.ndarray, rng: random.Random) -> np.ndarray:
    """Ombre portée nette (bâtiment, échafaudage)."""
    h, w = img.shape[:2]
    pts = np.array([[rng.randint(0, w), 0], [rng.randint(0, w), 0],
                    [rng.randint(0, w), h], [rng.randint(0, w), h]], dtype=np.int32)
    mask = np.zeros((h, w), dtype=np.uint8)
    cv2.fillConvexPoly(mask, cv2.convexHull(pts), 255)
    out = img.copy()
    out[mask > 0] = (out[mask > 0] * rng.uniform(0.35, 0.6)).astype(np.uint8)
    return out


def backlight(img: np.ndarray, rng: random.Random) -> np.ndarray:
    """Contre-jour : sujets sombres, fond clair."""
    h = img.shape[0]
    grad = np.linspace(rng.uniform(1.4, 1.8), rng.uniform(0.4, 0.6), h, dtype=np.float32)[:, None, None]
    return np.clip(img.astype(np.float32) * grad, 0, 255).astype(np.uint8)


AUGMENTATIONS = {"soleil": strong_sun, "poussiere": laterite_dust, "ombre": hard_shadow,
                 "contrejour": backlight}


def augment_split(data: Path, ratio: float = 0.3, seed: int = 0) -> int:
    rng = random.Random(seed)
    img_dir, lbl_dir = data / "images" / "train", data / "labels" / "train"
    images = sorted(p for p in img_dir.iterdir() if "_aug_" not in p.stem)
    count = 0
    for img_path in images:
        if rng.random() > ratio:
            continue
        name, fn = rng.choice(list(AUGMENTATIONS.items()))
        img = cv2.imdecode(np.fromfile(str(img_path), dtype=np.uint8), cv2.IMREAD_COLOR)
        if img is None:
            continue
        stem = f"{img_path.stem}_aug_{name}"
        ok, buf = cv2.imencode(".jpg", fn(img, rng))
        if not ok:
            continue
        buf.tofile(str(img_dir / f"{stem}.jpg"))
        label = lbl_dir / f"{img_path.stem}.txt"
        (lbl_dir / f"{stem}.txt").write_text(label.read_text(encoding="utf-8") if label.exists() else "",
                                             encoding="utf-8")
        count += 1
    return count


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Augmentations terrain africain sur le split train")
    ap.add_argument("--data", default=str(Path(__file__).resolve().parent.parent / "data"))
    ap.add_argument("--ratio", type=float, default=0.3, help="Part des images à dupliquer avec augmentation")
    ap.add_argument("--seed", type=int, default=0)
    args = ap.parse_args(argv)
    n = augment_split(Path(args.data), args.ratio, args.seed)
    print(f"{n} image(s) augmentée(s) ajoutée(s) au split train.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
