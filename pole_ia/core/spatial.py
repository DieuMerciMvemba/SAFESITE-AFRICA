"""
SafeSite Africa — Pôle IA
Analyse spatiale (Document 03, Document 06 étape 5).

Transforme la liste brute de boîtes YOLO en observations par personne :
  * le casque est-il dans la région de la tête ?
  * le gilet couvre-t-il le torse ?
  * la personne est-elle dans une zone interdite ? proche d'un engin ?

Principe du contrat (section 4.4) : une absence d'information ne doit JAMAIS
être interprétée comme une absence d'équipement. Si on ne voit ni casque ni
« tête nue », l'état est ``unknown`` et non ``missing``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np
import cv2

from .detector import RawDetection

Box = Tuple[int, int, int, int]


@dataclass
class SpatialConfig:
    head_region_ratio: float = 0.30      # tête = 30 % supérieurs de la boîte personne
    torso_region: Tuple[float, float] = (0.15, 0.75)  # torse entre 15 % et 75 % de la hauteur
    min_overlap: float = 0.40            # part minimale de la boîte EPI à l'intérieur de la région
    max_helmet_height_ratio: float = 0.5 # un casque plus haut que 50 % de la personne est suspect
    ppe_min_confidence: float = 0.40     # en dessous, l'EPI est ignoré (état unknown)
    min_person_height_px: int = 48       # personne trop petite → état unknown
    min_head_height_px: int = 16         # tête nue isolée trop petite → ignorée
    infer_person_from_bare_head: bool = True  # une tête nue sans boîte personne crée un sujet
    vehicle_proximity_factor: float = 1.0  # écart < 1 hauteur de personne → proche d'un engin
    fire_proximity_factor: float = 1.5     # écart < 1,5 hauteur de personne → proche du feu
    hole_proximity_factor: float = 1.0     # écart < 1 hauteur de personne → proche d'un trou
    barrier_gap_ratio: float = 0.5         # balise à moins de 50 % de la taille du trou → trou protégé
    height_min_elevation: float = 0.25     # pieds au-dessus de 25 % de l'échelle / échafaudage


@dataclass
class PPEStatus:
    state: str = "unknown"          # present / missing / unknown
    confidence: float = 0.0         # confiance de l'indice ayant fixé l'état
    evidence: Optional[str] = None  # classe à l'origine de la décision


@dataclass
class PersonObservation:
    index: int
    box: Box
    confidence: float
    helmet: PPEStatus = field(default_factory=PPEStatus)
    safety_vest: PPEStatus = field(default_factory=PPEStatus)
    harness: PPEStatus = field(default_factory=PPEStatus)
    working_at_height: bool = False
    height_structure: Optional[str] = None
    near_fire: bool = False
    near_hole: bool = False
    head_visible: bool = True
    torso_visible: bool = True
    too_small: bool = False
    restricted_areas: List[str] = field(default_factory=list)
    near_vehicle: bool = False
    vehicle_gap_px: Optional[float] = None
    inferred: bool = False   # sujet déduit d'une tête nue, sans boîte « person » du modèle


@dataclass
class SceneObservation:
    persons: List[PersonObservation]
    objects: List[RawDetection]
    flags: Dict[str, float] = field(default_factory=dict)  # ex. {"FIRE_DETECTED": 0.91}


# ---------------------------------------------------------------------------
# Géométrie
# ---------------------------------------------------------------------------

def area(b: Box) -> float:
    return max(0, b[2] - b[0]) * max(0, b[3] - b[1])


def intersection(a: Box, b: Box) -> float:
    x1, y1 = max(a[0], b[0]), max(a[1], b[1])
    x2, y2 = min(a[2], b[2]), min(a[3], b[3])
    return max(0, x2 - x1) * max(0, y2 - y1)


def inside_ratio(inner: Box, region: Box) -> float:
    """Part de ``inner`` contenue dans ``region`` (0 à 1)."""
    a = area(inner)
    return intersection(inner, region) / a if a > 0 else 0.0


def box_gap(a: Box, b: Box) -> float:
    """Distance minimale entre deux boîtes (0 si elles se touchent)."""
    dx = max(0, max(a[0], b[0]) - min(a[2], b[2]))
    dy = max(0, max(a[1], b[1]) - min(a[3], b[3]))
    return float(np.hypot(dx, dy))


def head_region(p: Box, cfg: SpatialConfig) -> Box:
    h = p[3] - p[1]
    return (p[0], p[1], p[2], int(p[1] + cfg.head_region_ratio * h))


def torso_region(p: Box, cfg: SpatialConfig) -> Box:
    h = p[3] - p[1]
    top, bottom = cfg.torso_region
    return (p[0], int(p[1] + top * h), p[2], int(p[1] + bottom * h))


def foot_point(p: Box) -> Tuple[float, float]:
    return ((p[0] + p[2]) / 2.0, float(p[3]))


def point_in_polygon(pt: Tuple[float, float], polygon_px: Sequence[Tuple[float, float]]) -> bool:
    contour = np.array(polygon_px, dtype=np.float32).reshape(-1, 1, 2)
    return cv2.pointPolygonTest(contour, (float(pt[0]), float(pt[1])), False) >= 0


# ---------------------------------------------------------------------------
# Analyseur
# ---------------------------------------------------------------------------

class SpatialAnalyzer:
    PPE_CLASSES = {
        "helmet": ("helmet", True),
        "no_helmet": ("helmet", False),
        "safety_vest": ("safety_vest", True),
        "no_safety_vest": ("safety_vest", False),
        "harness": ("harness", True),
        "no_harness": ("harness", False),
    }
    VEHICLE_CLASSES = ("vehicle", "machinery")
    SCENE_FLAGS = {"fire": "FIRE_DETECTED", "smoke": "SMOKE_DETECTED"}
    HOLE_CLASSES = ("hole", "excavation", "trench", "open_pit")
    BARRIER_CLASSES = ("barrier", "guardrail", "fence", "safety_cone")
    HEIGHT_CLASSES = ("ladder", "scaffold", "scaffolding")

    def __init__(self, config: Optional[SpatialConfig] = None):
        self.cfg = config or SpatialConfig()

    def analyze(
        self,
        detections: List[RawDetection],
        image_size: Tuple[int, int],
        restricted_areas: Optional[List[dict]] = None,
    ) -> SceneObservation:
        """
        ``image_size`` = (largeur, hauteur).
        ``restricted_areas`` = [{"area_id": ..., "polygon": [[x, y], ...]}] en coordonnées
        normalisées 0-1 (indépendantes de la résolution de la caméra).
        """
        cfg = self.cfg
        img_w, img_h = image_size
        persons = [
            PersonObservation(index=i, box=d.box, confidence=d.confidence)
            for i, d in enumerate(x for x in detections if x.class_name == "person")
        ]
        for p in persons:
            p.too_small = (p.box[3] - p.box[1]) < cfg.min_person_height_px

        # 1. Association EPI → personne (chaque EPI va à la personne qui le contient le mieux).
        votes: Dict[Tuple[int, str], Dict[bool, float]] = {}
        orphan_heads: List[RawDetection] = []
        for d in detections:
            if d.class_name not in self.PPE_CLASSES or d.confidence < cfg.ppe_min_confidence:
                continue
            kind, present = self.PPE_CLASSES[d.class_name]
            best, best_score = None, cfg.min_overlap
            for p in persons:
                ph = p.box[3] - p.box[1]
                cx = (d.box[0] + d.box[2]) / 2.0
                if not (p.box[0] <= cx <= p.box[2]):
                    continue
                if kind == "helmet":
                    if d.height > cfg.max_helmet_height_ratio * ph:
                        continue
                    score = inside_ratio(d.box, head_region(p.box, cfg))
                else:
                    score = inside_ratio(d.box, torso_region(p.box, cfg))
                if score > best_score:
                    best, best_score = p, score
            if best is not None:
                slot = votes.setdefault((best.index, kind), {})
                slot[present] = max(slot.get(present, 0.0), d.confidence)
            elif d.class_name == "no_helmet" and d.height >= cfg.min_head_height_px:
                orphan_heads.append(d)

        # 1 bis. Scènes serrées : le modèle voit une tête nue mais pas la personne entière.
        # Une tête nue est une preuve directe de présence humaine : on crée un sujet dédié.
        if cfg.infer_person_from_bare_head:
            for d in orphan_heads:
                p = PersonObservation(index=len(persons), box=d.box, confidence=d.confidence,
                                      inferred=True)
                persons.append(p)   # too_small reste False : la taille de tête est déjà vérifiée
                votes[(p.index, "helmet")] = {False: d.confidence}

        # 2. Décision present / missing / unknown par personne.
        for p in persons:
            for kind in ("helmet", "safety_vest", "harness"):
                v = votes.get((p.index, kind), {})
                yes, no = v.get(True, 0.0), v.get(False, 0.0)
                if p.too_small or (yes == 0.0 and no == 0.0):
                    status = PPEStatus("unknown", 0.0, None)
                elif yes >= no:
                    status = PPEStatus("present", yes, kind)
                else:
                    status = PPEStatus("missing", no, f"no_{kind}")
                setattr(p, kind, status)
            # Tête coupée par le bord haut de l'image et aucun indice → tête non visible.
            p.head_visible = not p.too_small and (p.box[1] > 2 or p.helmet.state != "unknown")
            p.torso_visible = not p.too_small and not p.inferred

        # 3. Zones interdites (point au sol de la personne dans le polygone).
        for area_def in restricted_areas or []:
            poly = [(x * img_w, y * img_h) for x, y in area_def["polygon"]]
            for p in persons:
                if point_in_polygon(foot_point(p.box), poly):
                    p.restricted_areas.append(area_def["area_id"])

        # 4. Proximité d'un engin.
        vehicles = [d for d in detections if d.class_name in self.VEHICLE_CLASSES]
        for p in persons:
            ph = p.box[3] - p.box[1]
            gaps = [box_gap(p.box, v.box) for v in vehicles if inside_ratio(p.box, v.box) < 0.9]
            if gaps:
                p.vehicle_gap_px = round(min(gaps), 1)
                p.near_vehicle = p.vehicle_gap_px < cfg.vehicle_proximity_factor * ph

        # 5. Indices de scène (feu / fumée), dès qu'un modèle sait les détecter.
        flags: Dict[str, float] = {}
        for d in detections:
            flag = self.SCENE_FLAGS.get(d.class_name)
            if flag:
                flags[flag] = max(flags.get(flag, 0.0), d.confidence)

        # 6. Personne proche du feu.
        fires = [d for d in detections if d.class_name in ("fire", "smoke")]
        for p in persons:
            ph = p.box[3] - p.box[1]
            if any(box_gap(p.box, f.box) < cfg.fire_proximity_factor * ph for f in fires if f.class_name == "fire"):
                p.near_fire = True
                flags["PERSON_NEAR_FIRE"] = 1.0

        # 7. Trous / excavations : protégés si une balise est à proximité.
        barriers = [d for d in detections if d.class_name in self.BARRIER_CLASSES]
        for hole in (d for d in detections if d.class_name in self.HOLE_CLASSES):
            flags["HOLE_DETECTED"] = max(flags.get("HOLE_DETECTED", 0.0), hole.confidence)
            limit = cfg.barrier_gap_ratio * max(hole.width, hole.height)
            if not any(box_gap(hole.box, b.box) <= limit for b in barriers):
                flags["UNPROTECTED_HOLE"] = max(flags.get("UNPROTECTED_HOLE", 0.0), hole.confidence)
            for p in persons:
                if box_gap(p.box, hole.box) < cfg.hole_proximity_factor * (p.box[3] - p.box[1]):
                    p.near_hole = True
                    flags["PERSON_NEAR_HOLE"] = 1.0

        # 8. Travail en hauteur : pieds de la personne sur la partie haute d'une échelle / échafaudage.
        for s in (d for d in detections if d.class_name in self.HEIGHT_CLASSES):
            sh = s.box[3] - s.box[1]
            for p in persons:
                fx, fy = foot_point(p.box)
                if (s.box[0] <= fx <= s.box[2] and s.box[1] - 0.1 * sh <= fy
                        <= s.box[3] - cfg.height_min_elevation * sh):
                    p.working_at_height = True
                    p.height_structure = s.class_name

        return SceneObservation(persons=persons, objects=list(detections), flags=flags)
