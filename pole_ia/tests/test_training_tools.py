"""
Tests des outils de la phase 2 : préparation du dataset, augmentations, métriques.

    python -m unittest discover -s pole_ia/tests -t .
"""

import json
import shutil
import tempfile
import unittest
from pathlib import Path

import cv2
import numpy as np

from pole_ia.tools.evaluate import average_precision, iou
from pole_ia.training.scripts import augment_africa, prepare_dataset as pdset

MAPPING = json.loads((Path(pdset.__file__).resolve().parent.parent / "class_mapping.json").read_text(encoding="utf-8"))


def make_source(root: Path, name: str, names: list, items: dict) -> Path:
    """items = {nom_image: (couleur, [lignes label])}"""
    src = root / name
    (src / "train" / "images").mkdir(parents=True)
    (src / "train" / "labels").mkdir(parents=True)
    (src / "data.yaml").write_text("names: [" + ", ".join(f"'{n}'" for n in names) + "]\n", encoding="utf-8")
    for stem, (color, lines) in items.items():
        img = np.full((64, 64, 3), color, dtype=np.uint8)
        cv2.imwrite(str(src / "train" / "images" / f"{stem}.jpg"), img)
        (src / "train" / "labels" / f"{stem}.txt").write_text("\n".join(lines), encoding="utf-8")
    return src


class TestPrepareDataset(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_merge_remap_dedupe(self):
        css = make_source(self.tmp, "css", ["Hardhat", "Mask", "NO-Hardhat", "Person"], {
            "a": ((10, 10, 10), ["0 0.5 0.2 0.1 0.1", "1 0.5 0.3 0.1 0.1", "3 0.5 0.5 0.4 0.9"]),
            "b": ((20, 20, 20), ["2 0.5 0.2 0.1 0.1"]),
        })
        fire = make_source(self.tmp, "fire", ["fire", "smoke"], {
            "c": ((30, 30, 30), ["0 0.5 0.5 0.3 0.3", "1 0.4 0.4 0.5 0.5"]),
            "dup": ((10, 10, 10), ["0 0.5 0.5 0.3 0.3"]),   # même image que css/a → doublon
            "bad": ((40, 40, 40), ["0 1.5 0.5 0.3 0.3"]),   # boîte hors image
        })
        out = self.tmp / "out"
        report = pdset.prepare([css, fire], out, MAPPING)
        targets = MAPPING["target_classes"]

        self.assertEqual(report["alertes"]["doublon_supprime"], 1)
        self.assertEqual(report["alertes"]["classe_ignoree:Mask"], 1)
        self.assertEqual(report["alertes"]["boite_hors_image"], 1)
        self.assertEqual(sum(report["images_par_split"].values()), 4)

        all_ids = []
        for f in (out / "labels").rglob("*.txt"):
            all_ids += [targets[int(l.split()[0])] for l in f.read_text().splitlines()]
        self.assertEqual(sorted(all_ids), sorted(["helmet", "person", "no_helmet", "fire", "smoke"]))
        yaml_text = (out / "safesite_data.yaml").read_text(encoding="utf-8")
        self.assertIn("5: fire", yaml_text)
        self.assertTrue((out / "audit_dataset.json").is_file())
        self.assertEqual(pdset.read_names_from_yaml(out)[2], "no_helmet")

    def test_split_is_deterministic(self):
        d = "0123456789abcdef"
        self.assertEqual(pdset.split_of(d, (0.7, 0.15, 0.15)), pdset.split_of(d, (0.7, 0.15, 0.15)))
        self.assertEqual(pdset.split_of("00000000", (0.7, 0.15, 0.15)), "train")
        self.assertEqual(pdset.split_of("ffffffff", (0.7, 0.15, 0.15)), "test")

    def test_yaml_dict_names(self):
        src = self.tmp / "s"
        src.mkdir()
        (src / "data.yaml").write_text("path: x\nnames:\n  0: Hardhat\n  1: Person\n", encoding="utf-8")
        self.assertEqual(pdset.read_names(src), {0: "Hardhat", 1: "Person"})


class TestAugment(unittest.TestCase):
    def test_augmentations_keep_labels(self):
        tmp = Path(tempfile.mkdtemp())
        try:
            (tmp / "images" / "train").mkdir(parents=True)
            (tmp / "labels" / "train").mkdir(parents=True)
            for i in range(5):
                cv2.imwrite(str(tmp / "images" / "train" / f"img{i}.jpg"),
                            np.random.default_rng(i).integers(0, 255, (80, 80, 3), dtype=np.uint8))
                (tmp / "labels" / "train" / f"img{i}.txt").write_text(f"0 0.5 0.5 0.{i + 1} 0.2\n")
            n = augment_africa.augment_split(tmp, ratio=1.0)
            self.assertEqual(n, 5)
            for aug in (tmp / "labels" / "train").glob("*_aug_*.txt"):
                orig = aug.name.split("_aug_")[0] + ".txt"
                self.assertEqual(aug.read_text(), (tmp / "labels" / "train" / orig).read_text())
            for fn in augment_africa.AUGMENTATIONS.values():
                img = np.full((50, 60, 3), 120, dtype=np.uint8)
                self.assertEqual(fn(img, __import__("random").Random(0)).shape, img.shape)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class TestMetrics(unittest.TestCase):
    def test_iou(self):
        self.assertAlmostEqual(iou((0, 0, 10, 10), (0, 0, 10, 10)), 1.0)
        self.assertAlmostEqual(iou((0, 0, 10, 10), (5, 0, 15, 10)), 1 / 3)
        self.assertEqual(iou((0, 0, 1, 1), (2, 2, 3, 3)), 0.0)

    def test_average_precision(self):
        self.assertAlmostEqual(average_precision([0.9, 0.8], [1, 1], 2), 1.0)
        self.assertAlmostEqual(average_precision([0.9, 0.8], [1, 0], 2), 0.5)
        self.assertAlmostEqual(average_precision([0.9, 0.8], [0, 1], 2), 0.25)
        self.assertEqual(average_precision([], [], 3), 0.0)


if __name__ == "__main__":
    unittest.main()
