"""
SafeSite Africa — Pôle IA
Risk Engine (Document 08).

Formule MVP, simple et explicable :

  SCORE = BASE RISK + ZONE + ACTIVITÉ + PERSISTANCE + MULTI-DANGERS + AGGRAVATIONS
  SCORE = MIN(100, MAX(0, SCORE))

La confiance du modèle n'augmente PAS le danger : elle sert à calculer une
« decision confidence » séparée, qui peut demander une vérification avant
d'escalader l'alerte (Document 08 §12 et §22).
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Union

from .contracts import risk_level_from_score
from .rule_engine import CONFIG_DIR, RuleMatch, ZoneContext


@dataclass
class RiskAssessment:
    match: RuleMatch
    score: int
    level: str
    decision_confidence: float
    requires_verification: bool
    breakdown: Dict[str, int] = field(default_factory=dict)


class RiskEngine:
    def __init__(self, config_path: Union[str, Path, None] = None, config: Optional[dict] = None):
        if config is None:
            path = Path(config_path) if config_path else CONFIG_DIR / "risk_config.json"
            with open(path, encoding="utf-8") as fh:
                config = json.load(fh)
        self.cfg = config

    def _temporal_modifier(self, duration: float) -> int:
        mod = 0
        for step in sorted(self.cfg.get("temporal_modifiers", []), key=lambda s: s["min_seconds"]):
            if duration >= step["min_seconds"]:
                mod = int(step["modifier"])
        return mod

    def assess(self, match: RuleMatch, zone: ZoneContext, all_matches: List[RuleMatch]) -> RiskAssessment:
        cfg = self.cfg
        breakdown: Dict[str, int] = {"base_risk": match.base_risk}

        if match.immediate_critical:
            breakdown["immediate_critical"] = 100 - match.base_risk
            score = 100
        else:
            breakdown["zone"] = int(cfg.get("zone_modifiers", {}).get(zone.zone_type, 0))
            breakdown["activity"] = sum(int(v) for k, v in cfg.get("activity_modifiers", {}).items()
                                        if k in match.flags)
            breakdown["temporal"] = self._temporal_modifier(match.duration_seconds)

            # Autres dangers confirmés sur le même sujet (ex. sans casque ET sans gilet).
            others = {m.incident_type for m in all_matches
                      if m.subject == match.subject and m.incident_type != match.incident_type
                      and m.status in ("confirmed", "pending_confirmation")}
            breakdown["multi_hazard"] = int(cfg.get("multi_hazard_modifier", 0)) * len(others)

            present = set(match.flags) | {match.incident_type} | others
            breakdown["aggravation"] = sum(int(a.get("modifier", 0)) for a in cfg.get("aggravations", [])
                                           if all(c in present for c in a.get("all", [])))
            score = sum(breakdown.values())

        score = int(max(0, min(100, score)))

        dc = cfg.get("decision_confidence", {})
        temporal_ratio = min(1.0, match.confirmed_frames / max(1, match.minimum_frames))
        decision = (float(dc.get("model_weight", 0.6)) * match.confidence
                    + float(dc.get("temporal_weight", 0.4)) * temporal_ratio)
        decision = round(min(1.0, decision), 3)

        return RiskAssessment(
            match=match,
            score=score,
            level=risk_level_from_score(score),
            decision_confidence=decision,
            requires_verification=(match.verification_only
                                   or decision < float(dc.get("verify_below", 0.55))),
            breakdown=breakdown,
        )

    def assess_all(self, matches: List[RuleMatch], zone: ZoneContext) -> List[RiskAssessment]:
        return [self.assess(m, zone, matches) for m in matches if m.status != "blocked"]
