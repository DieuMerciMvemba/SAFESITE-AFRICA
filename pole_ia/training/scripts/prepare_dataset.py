"""
SafeSite Africa — Pôle IA
Préparation du dataset (Document 04, Roadmap phase 2).

Fusionne un ou plusieurs datasets au format YOLO (exports Roboflow / Kaggle),
harmonise les classes vers la taxonomie SafeSite (training/class_mapping.json),
supprime les doublons, re-sépare en train / val / test sans fuite et produit
un rapport d'audit.

    python pole_ia/training/scripts/prepare_dataset.py \\
        --source D:/datasets/Construction-Site-Safety \\
        --source D:/datasets/fire-smoke \\
        --out pole_ia/training/data --split 0.7 0.15 0.15

Chaque source doit contenir un data.yaml (ou data.yml) avec ``names`` et des
dossiers images/ + labels/ (structure Roboflow : train/images, valid/labels, ...).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Dict, List, Optional, Tuple

IMAGE_EXT = {".jpg", ".jpeg", ".png", ".bmp", ".webp"}
HERE = Path(__file__).resolve().parent
DEFAULT_MAPPING = HERE.parent / "class_mapping.json"


# ---------------------------------------------------------------------------
# Lecture des sources
# ---------------------------------------------------------------------------

def read_names(source: Path) -> Dict[int, str]:
    """Lit la liste des classes d'un data.yaml sans dépendre de PyYAML."""
    for name in ("data.yaml", "data.yml"):
        f = source / name
        if f.is_file():
            break
    else:
        raise FileNotFoundError(f"data.yaml introuvable dans {source}")
    text = f.read_text(encoding="utf-8")
    try:
        import yaml  # type: ignore
        names = yaml.safe_load(text).get("names")
    except ImportError:
        names = _parse_names_fallback(text)
    if isinstance(names, list):
        return {i: str(n) for i, n in enumerate(names)}
    return {int(k): str(v) for k, v in names.items()}


def read_names_from_yaml(folder: Path) -> Dict[int, str]:
    """Comme read_names, mais accepte aussi safesite_data.yaml (sortie de ce script)."""
    for name in ("safesite_data.yaml", "data.yaml", "data.yml"):
        if (folder / name).is_file():
            if name == "safesite_data.yaml":
                tmp = (folder / name).read_text(encoding="utf-8")
                try:
                    import yaml  # type: ignore
                    names = yaml.safe_load(tmp)["names"]
                except ImportError:
                    names = _parse_names_fallback(tmp)
                return {i: str(n) for i, n in enumerate(names)} if isinstance(names, list) else \
                    {int(k): str(v) for k, v in names.items()}
            return read_names(folder)
    raise FileNotFoundError(f"Aucun fichier yaml de classes dans {folder}")


def _parse_names_fallback(text: str):
    lines = text.splitlines()
    for i, line in enumerate(lines):
        if line.strip().startswith("names:"):
            rest = line.split(":", 1)[1].strip()
            if rest.startswith("["):
                return [n.strip().strip("'\"") for n in rest.strip("[]").split(",")]
            out = {}
            for sub in lines[i + 1:]:
                if not sub.startswith((" ", "\t")) or ":" not in sub:
                    break
                k, v = sub.split(":", 1)
                out[int(k.strip())] = v.strip().strip("'\"")
            return out
    raise ValueError("champ 'names' introuvable dans data.yaml")


def find_pairs(source: Path) -> List[Tuple[Path, Optional[Path]]]:
    """Associe chaque image à son fichier label (…/images/x.jpg ↔ …/labels/x.txt)."""
    pairs = []
    for img in sorted(source.rglob("*")):
        if img.suffix.lower() not in IMAGE_EXT or "images" not in img.parts:
            continue
        parts = list(img.parts)
        idx = len(parts) - 1 - parts[::-1].index("images")
        parts[idx] = "labels"
        label = Path(*parts).with_suffix(".txt")
        pairs.append((img, label if label.is_file() else None))
    return pairs


def build_lookup(mapping: dict) -> Dict[str, int]:
    targets = mapping["target_classes"]
    lookup = {}
    for target, aliases in mapping["aliases"].items():
        for alias in aliases + [target]:
            lookup[alias.strip().lower()] = targets.index(target)
    return lookup


# ---------------------------------------------------------------------------
# Conversion
# ---------------------------------------------------------------------------

def convert_label(lines: List[str], src_names: Dict[int, str], lookup: Dict[str, int],
                  stats: Counter) -> List[str]:
    out = []
    for line in lines:
        parts = line.split()
        if not parts:
            continue
        if len(parts) != 5:
            stats["ligne_invalide (polygone ou format inconnu)"] += 1
            continue
        try:
            cid = int(parts[0])
            x, y, w, h = map(float, parts[1:])
        except ValueError:
            stats["ligne_invalide"] += 1
            continue
        name = src_names.get(cid)
        if name is None:
            stats["classe_source_inconnue"] += 1
            continue
        target = lookup.get(name.strip().lower())
        if target is None:
            stats[f"classe_ignoree:{name}"] += 1
            continue
        if not (0 <= x <= 1 and 0 <= y <= 1 and 0 < w <= 1 and 0 < h <= 1):
            stats["boite_hors_image"] += 1
            continue
        out.append(f"{target} {x:.6f} {y:.6f} {w:.6f} {h:.6f}")
    return out


def split_of(digest: str, ratios: Tuple[float, float, float]) -> str:
    """Répartition déterministe par empreinte : une même image va toujours dans le même split."""
    r = int(digest[:8], 16) / 0xFFFFFFFF
    if r < ratios[0]:
        return "train"
    if r < ratios[0] + ratios[1]:
        return "val"
    return "test"


def prepare(sources: List[Path], out: Path, mapping: dict,
            ratios: Tuple[float, float, float] = (0.7, 0.15, 0.15),
            keep_empty: bool = True, clean: bool = False) -> dict:
    if abs(sum(ratios) - 1.0) > 1e-6:
        raise ValueError("La somme des proportions train/val/test doit valoir 1.")
    if clean and out.exists():
        shutil.rmtree(out)
    lookup = build_lookup(mapping)
    targets = mapping["target_classes"]
    stats: Counter = Counter()
    per_split_images: Counter = Counter()
    per_split_boxes: Dict[str, Counter] = defaultdict(Counter)
    seen: Dict[str, str] = {}

    for source in sources:
        names = read_names(source)
        for img, label in find_pairs(source):
            data = img.read_bytes()
            digest = hashlib.md5(data).hexdigest()
            if digest in seen:
                stats["doublon_supprime"] += 1
                continue
            lines = label.read_text(encoding="utf-8").splitlines() if label else []
            if label is None:
                stats["image_sans_label"] += 1
            converted = convert_label(lines, names, lookup, stats)
            if not converted and not keep_empty:
                stats["image_vide_ignoree"] += 1
                continue
            if not converted:
                stats["image_negative (aucun objet cible)"] += 1
            split = split_of(digest, ratios)
            stem = f"{source.name[:20]}_{digest[:12]}"
            (out / "images" / split).mkdir(parents=True, exist_ok=True)
            (out / "labels" / split).mkdir(parents=True, exist_ok=True)
            (out / "images" / split / f"{stem}{img.suffix.lower()}").write_bytes(data)
            (out / "labels" / split / f"{stem}.txt").write_text(
                "\n".join(converted) + ("\n" if converted else ""), encoding="utf-8")
            seen[digest] = split
            per_split_images[split] += 1
            for line in converted:
                per_split_boxes[split][targets[int(line.split()[0])]] += 1

    yaml_lines = [f"path: {out.resolve().as_posix()}", "train: images/train", "val: images/val",
                  "test: images/test", "", "names:"] + [f"  {i}: {n}" for i, n in enumerate(targets)]
    out.mkdir(parents=True, exist_ok=True)
    (out / "safesite_data.yaml").write_text("\n".join(yaml_lines) + "\n", encoding="utf-8")

    report = {
        "sources": [str(s) for s in sources],
        "classes": targets,
        "images_par_split": dict(per_split_images),
        "boites_par_classe": {s: dict(c) for s, c in per_split_boxes.items()},
        "alertes": dict(stats),
        "classes_absentes_du_train": [c for c in targets if per_split_boxes["train"][c] == 0],
    }
    (out / "audit_dataset.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report


def main(argv=None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="Fusion et harmonisation des datasets SafeSite")
    ap.add_argument("--source", action="append", required=True, help="Dossier d'un dataset YOLO (répétable)")
    ap.add_argument("--out", default=str(HERE.parent / "data"))
    ap.add_argument("--mapping", default=str(DEFAULT_MAPPING))
    ap.add_argument("--split", nargs=3, type=float, default=(0.7, 0.15, 0.15), metavar=("TRAIN", "VAL", "TEST"))
    ap.add_argument("--drop-empty", action="store_true", help="Ignorer les images sans objet cible")
    ap.add_argument("--clean", action="store_true", help="Vider le dossier de sortie avant")
    args = ap.parse_args(argv)
    mapping = json.loads(Path(args.mapping).read_text(encoding="utf-8"))
    report = prepare([Path(s) for s in args.source], Path(args.out), mapping, tuple(args.split),
                     keep_empty=not args.drop_empty, clean=args.clean)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if report["classes_absentes_du_train"]:
        print(f"\n⚠️  Classes sans aucun exemple d'entraînement : {report['classes_absentes_du_train']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
