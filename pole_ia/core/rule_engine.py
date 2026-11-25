"""
SafeSite Africa — Pôle IA
Moteur de règles HSE local (Document 07).

  OBSERVATIONS → règles actives → filtre zone → conditions (all/any/not)
               → exceptions → confirmation temporelle → incident candidat

Les règles sont lues dans ``config/local_rules.json`` : on peut les ajuster
sans toucher au code ni réentraîner le modèle.
"""

from __future__ import annotations

import json
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Deque, Dict, List, Optional, Tuple, Union

from .spatial import PersonObservation, SceneObservation

CONFIG_DIR = Path(__file__).resolve().parent.parent / "config"

# Statuts d'un candidat
CONFIRMED = "confirmed"
PENDING = "pending_confirmation"       # vu, mais pas encore assez d'images
NEEDS_VERIFICATION = "needs_verification"  # confiance trop faible
BLOCKED = "blocked"                    # une exception bloque la règle


@dataclass
class ZoneContext:
    site_id: str
    zone_id: Optional[str]
    zone_type: str
    required_ppe: List[str]
    restricted_areas: List[dict] = field(default_factory=list)


@dataclass
class RuleMatch:
    rule_id: str
    rule_version: str
    rule_name: str
    priority: int
    incident_type: str
    base_risk: int
    status: str
    confidence: float
    subject: str                       # "person:<index>" ou "scene"
    flags: Dict[str, float]
    confirmed_frames: int = 1
    duration_seconds: float = 0.0
    minimum_frames: int = 1
    immediate_critical: bool = False
    blocked_by: List[str] = field(default_factory=list)
    verification_only: bool = False      # situation incertaine : signaler pour vérification humaine
    person_box: Optional[Tuple[int, int, int, int]] = None

    @property
    def confirmed(self) -> bool:
        return self.status == CONFIRMED


def evaluate_condition(cond: Any, flags: Dict[str, float]) -> bool:
    """Évalue récursivement une condition : "FLAG", {"all": [...]}, {"any": [...]}, {"not": ...}."""
    if isinstance(cond, str):
        return cond in flags
    if isinstance(cond, list):
        return all(evaluate_condition(c, flags) for c in cond)
    if isinstance(cond, dict):
        if "all" in cond:
            return all(evaluate_condition(c, flags) for c in cond["all"])
        if "any" in cond:
            return any(evaluate_condition(c, flags) for c in cond["any"])
        if "not" in cond:
            return not evaluate_condition(cond["not"], flags)
    raise ValueError(f"Condition de règle invalide : {cond!r}")


def person_flags(p: PersonObservation, zone: ZoneContext, low_visibility: bool) -> Dict[str, float]:
    """Traduit une observation spatiale en indicateurs nommés (valeur = confiance)."""
    f: Dict[str, float] = {"PERSON_PRESENT": p.confidence}
    if p.head_visible:
        f["HEAD_VISIBLE"] = 1.0
    if p.torso_visible:
        f["TORSO_VISIBLE"] = 1.0
    if p.too_small:
        f["PERSON_TOO_SMALL"] = 1.0
    if low_visibility:
        f["LOW_VISIBILITY"] = 1.0
    for kind, prefix in (("helmet", "HELMET"), ("safety_vest", "SAFETY_VEST"), ("harness", "HARNESS")):
        st = getattr(p, kind)
        if st.state == "present":
            f[f"{prefix}_ASSOCIATED"] = st.confidence
        elif st.state == "missing":
            f[f"NO_{prefix}_ASSOCIATED"] = st.confidence
        else:
            f[f"{prefix}_UNKNOWN"] = 1.0
        if kind in zone.required_ppe:
            f[f"{prefix}_REQUIRED"] = 1.0
    if p.restricted_areas:
        f["PERSON_IN_RESTRICTED_ZONE"] = 1.0
    if p.near_vehicle:
        f["PERSON_NEAR_VEHICLE"] = 1.0
    if p.near_fire:
        f["PERSON_NEAR_FIRE"] = 1.0
    if p.near_hole:
        f["PERSON_NEAR_HOLE"] = 1.0
    if p.working_at_height:
        f["WORKING_AT_HEIGHT"] = 1.0
        f["HARNESS_REQUIRED"] = 1.0      # le harnais est toujours requis en hauteur
    return f


class TemporalTracker:
    """Confirmation sur plusieurs images (Document 07 §19) et durée de persistance."""

    def __init__(self):
        self._hits: Dict[Tuple, Deque[Tuple[float, float]]] = {}
        self._first_seen: Dict[Tuple, float] = {}

    def observe(self, key: Tuple, now: float, confidence: float, window: float) -> Tuple[int, float, float]:
        """Enregistre une observation. Retourne (nb d'images dans la fenêtre, confiance moyenne, durée)."""
        hits = self._hits.setdefault(key, deque())
        if hits and now - hits[-1][0] > window:
            hits.clear()                      # la situation avait disparu : nouvelle séquence
            self._first_seen.pop(key, None)
        hits.append((now, confidence))
        while hits and now - hits[0][0] > window:
            hits.popleft()
        first = self._first_seen.setdefault(key, now)
        mean = sum(c for _, c in hits) / len(hits)
        return len(hits), mean, now - first

    def reset(self) -> None:
        self._hits.clear()
        self._first_seen.clear()


class RuleEngine:
    def __init__(self, rules_path: Union[str, Path, None] = None, rules: Optional[dict] = None):
        if rules is None:
            path = Path(rules_path) if rules_path else CONFIG_DIR / "local_rules.json"
            with open(path, encoding="utf-8") as fh:
                rules = json.load(fh)
        self.version = str(rules.get("version", "1.0"))
        self.rules = sorted((r for r in rules["rules"] if r.get("enabled", True)),
                            key=lambda r: r.get("priority", 5))
        self.tracker = TemporalTracker()

    @staticmethod
    def _applies(rule: dict, zone: ZoneContext) -> bool:
        zones = rule.get("applies_to", {}).get("zones", ["*"])
        return "*" in zones or zone.zone_type in zones

    @staticmethod
    def _evidence_confidence(rule: dict, flags: Dict[str, float]) -> float:
        ev = rule.get("evidence", {})
        values = [flags[k] for k in ev.get("flags", []) if k in flags]
        if not values:
            return 0.0
        return max(values) if ev.get("aggregation") == "max" else min(values)

    def evaluate(
        self,
        scene: SceneObservation,
        zone: ZoneContext,
        device_id: str,
        now: float,
        low_visibility: bool = False,
        temporal_confirmation: bool = True,
    ) -> List[RuleMatch]:
        """
        Évalue toutes les règles actives. ``now`` est un horodatage en secondes
        (time.time()) qui sert à la confirmation temporelle.
        Avec ``temporal_confirmation=False`` (analyse d'une image isolée),
        une seule image suffit à confirmer.
        """
        subjects: List[Tuple[str, Dict[str, float], Optional[PersonObservation]]] = []
        for p in scene.persons:
            subjects.append((f"person:{p.index}", person_flags(p, zone, low_visibility), p))
        scene_flags = dict(scene.flags)
        if scene.persons:
            scene_flags["PERSON_PRESENT"] = max(p.confidence for p in scene.persons)
        if low_visibility:
            scene_flags["LOW_VISIBILITY"] = 1.0

        matches: List[RuleMatch] = []
        for rule in self.rules:
            if not self._applies(rule, zone):
                continue
            conf_cfg = rule.get("confirmation", {})
            inc = rule["incident"]
            candidates = [("scene", scene_flags, None)] if rule.get("scope") == "scene" else subjects

            rule_hits: List[RuleMatch] = []
            for subject, flags, person in candidates:
                if not evaluate_condition(rule["conditions"], flags):
                    continue
                blocked_by = [e for e in rule.get("exceptions", []) if e in flags]
                rule_hits.append(RuleMatch(
                    rule_id=rule["rule_id"],
                    rule_version=str(rule.get("version", self.version)),
                    rule_name=rule.get("name", rule["rule_id"]),
                    priority=int(rule.get("priority", 5)),
                    incident_type=inc["type"],
                    base_risk=int(inc["base_risk"]),
                    status=BLOCKED if blocked_by else PENDING,
                    confidence=round(self._evidence_confidence(rule, flags), 4),
                    subject=subject,
                    flags=flags,
                    blocked_by=blocked_by,
                    verification_only=bool(rule.get("verification_only", False)),
                    person_box=person.box if person else None,
                ))

            # Confirmation temporelle : une séquence par (règle, dispositif, zone).
            active = [m for m in rule_hits if m.status != BLOCKED]
            if active:
                best = max(m.confidence for m in active)
                window = float(conf_cfg.get("time_window_seconds", 5))
                key = (rule["rule_id"], device_id, zone.zone_id)
                frames, mean_conf, duration = self.tracker.observe(key, now, best, window)
                min_frames = int(conf_cfg.get("minimum_frames", 1))
                min_conf = float(conf_cfg.get("minimum_confidence", 0.5))
                immediate = bool(conf_cfg.get("immediate", False))
                needed = 1 if (immediate or not temporal_confirmation) else min_frames
                crit_conf = inc.get("immediate_critical_confidence")
                for m in active:
                    m.confirmed_frames, m.duration_seconds = frames, round(duration, 1)
                    m.minimum_frames = needed
                    if m.confidence < min_conf:
                        m.status = NEEDS_VERIFICATION
                    elif frames >= needed and (needed == 1 or mean_conf >= min_conf):
                        m.status = CONFIRMED
                    m.immediate_critical = bool(crit_conf is not None and m.confirmed
                                                and m.confidence >= float(crit_conf))
            matches.extend(rule_hits)
        return matches
