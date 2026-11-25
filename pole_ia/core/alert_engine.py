"""
SafeSite Africa — Pôle IA
Alert Engine et gestion des incidents (Document 09, contrat sections 5, 8 et 9).

  RiskAssessment → (déduplication) → Incident JSON + AlertRequest JSON → file d'attente hors ligne

Points clés du contrat respectés ici :
  * 8.2  politique d'alerte par niveau, centralisée dans config/alert_config.json ;
  * 8.3  un canal n'est demandé que s'il est disponible ;
  * 8.6  pas de nouvelle alerte à chaque image pour un même danger persistant ;
  * 9.2  les objets restent stockés localement avec synchronization.state = pending.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Union

from .contracts import AlertRequest, Incident, Location, Risk, RISK_LEVEL_NAMES
from .risk_engine import RiskAssessment
from .rule_engine import CONFIG_DIR, ZoneContext

TITLES = {
    "missing_helmet": "Absence de casque de sécurité",
    "missing_safety_vest": "Absence de gilet de sécurité",
    "fire_smoke": "Présence de feu ou de fumée",
    "unprotected_hole": "Trou ou ouverture non protégée",
    "restricted_zone_entry": "Entrée en zone interdite",
    "dangerous_work_at_height": "Travail dangereux en hauteur",
}

DESCRIPTIONS = {
    "missing_helmet": "{n} personne(s) semble(nt) travailler sans casque de sécurité.",
    "missing_safety_vest": "{n} personne(s) semble(nt) travailler sans gilet haute visibilité.",
    "fire_smoke": "Des indices visuels de feu ou de fumée ont été détectés.",
    "unprotected_hole": "Une ouverture ou excavation non protégée a été détectée.",
    "restricted_zone_entry": "{n} personne(s) détectée(s) dans une zone interdite.",
    "dangerous_work_at_height": "Une situation de travail en hauteur dangereuse a été détectée.",
}

LEVEL_WORDS = {"INFO": "Information", "MEDIUM": "Risque modéré", "HIGH": "Risque élevé",
               "CRITICAL": "Risque critique"}


class Outbox:
    """File d'attente locale : un fichier JSON par objet, en attente de synchronisation."""

    def __init__(self, root: Union[str, Path]):
        self.root = Path(root)

    def put(self, kind: str, object_id: str, payload: dict) -> Path:
        folder = self.root / kind
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{object_id}.json"
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(path)   # écriture atomique : pas de fichier à moitié écrit en cas de coupure
        return path

    def pending(self, kind: str) -> List[Path]:
        folder = self.root / kind
        return sorted(folder.glob("*.json")) if folder.is_dir() else []


@dataclass
class OpenIncident:
    incident: Incident
    last_seen: float
    level: str


@dataclass
class AlertDecision:
    incidents_created: List[dict] = field(default_factory=list)
    incidents_updated: List[dict] = field(default_factory=list)
    alerts: List[dict] = field(default_factory=list)
    logged_only: List[dict] = field(default_factory=list)


class AlertEngine:
    def __init__(self, config_path: Union[str, Path, None] = None, config: Optional[dict] = None,
                 outbox: Optional[Outbox] = None):
        if config is None:
            path = Path(config_path) if config_path else CONFIG_DIR / "alert_config.json"
            with open(path, encoding="utf-8") as fh:
                config = json.load(fh)
        self.cfg = config
        self.available = set(config.get("available_channels", []))
        self.window = float(config.get("deduplication", {}).get("window_seconds", 120))
        self.outbox = outbox
        self._open: Dict[tuple, OpenIncident] = {}

    def reset(self) -> None:
        self._open.clear()

    def _channels(self, level: str, verify: bool) -> List[str]:
        wanted = self.cfg["actions"][level]["channels"]
        if verify:  # confiance faible : on affiche, on ne fait pas vibrer
            allowed = set(self.cfg.get("verification", {}).get("low_confidence_max_channels", ["dashboard"]))
            wanted = [c for c in wanted if c in allowed]
        return [c for c in wanted if c in self.available]

    def _alert(self, inc: Incident, level: str, channels: List[str], ts: str) -> Optional[dict]:
        if not channels:
            return None
        alert = AlertRequest(
            incident_id=inc.incident_id,
            device_id=inc.device_id,
            priority=level,
            channels=channels,
            message=f"{LEVEL_WORDS[level]} détecté : {TITLES[inc.incident_type].lower()}.",
            acknowledgement_required=bool(self.cfg["actions"][level].get("acknowledgement_required")),
            timestamp=ts,
        ).to_dict()
        if self.outbox:
            self.outbox.put("alerts", alert["alert_id"], alert)
        return alert

    def process(
        self,
        assessments: List[RiskAssessment],
        detection: dict,
        zone: ZoneContext,
        device_id: str,
        now: float,
    ) -> AlertDecision:
        decision = AlertDecision()
        ts = detection["timestamp"]
        image = detection["image"]

        # Un incident par type et par image : on garde l'évaluation la plus grave.
        by_type: Dict[str, List[RiskAssessment]] = {}
        for a in assessments:
            if a.match.confirmed:
                by_type.setdefault(a.match.incident_type, []).append(a)

        for incident_type, group in by_type.items():
            worst = max(group, key=lambda a: (a.score, a.decision_confidence))
            n_subjects = len({a.match.subject for a in group})
            action = self.cfg["actions"][worst.level]
            if not action.get("create_incident", False):
                decision.logged_only.append({"incident_type": incident_type, "score": worst.score,
                                             "level": worst.level})
                continue

            verify = worst.requires_verification
            channels = self._channels(worst.level, verify)
            local = any(c in ("local_vibration", "local_sound") for c in channels)
            supervisor = "supervisor_notification" in channels
            description = DESCRIPTIONS[incident_type].format(n=n_subjects)
            if verify:
                description += " Confiance limitée : vérification humaine recommandée."

            key = (incident_type, device_id, zone.zone_id)
            current = self._open.get(key)
            if current and now - current.last_seen <= self.window:
                # Déduplication (contrat 8.6) : on met à jour l'incident ouvert.
                inc = current.incident
                current.last_seen = now
                escalated = (RISK_LEVEL_NAMES.index(worst.level) > RISK_LEVEL_NAMES.index(current.level))
                if worst.score > inc.risk.score:
                    inc.risk = Risk(score=worst.score, rule_id=worst.match.rule_id,
                                    rule_version=worst.match.rule_version)
                inc.detection_id = detection["detection_id"]
                inc.image_id = image["image_id"]
                inc.storage_uri = image.get("storage_uri")
                inc.timestamp = ts
                inc.description = description
                inc.local_alert_required = inc.local_alert_required or local
                inc.supervisor_notification_required = inc.supervisor_notification_required or supervisor
                payload = inc.to_dict()
                decision.incidents_updated.append(payload)
                if self.outbox:
                    self.outbox.put("incidents", inc.incident_id, payload)
                if escalated:   # escalade : nouvelle alerte au niveau supérieur
                    current.level = worst.level
                    alert = self._alert(inc, worst.level, channels, ts)
                    if alert:
                        decision.alerts.append(alert)
                continue

            inc = Incident(
                detection_id=detection["detection_id"],
                device_id=device_id,
                incident_type=incident_type,
                title=TITLES[incident_type],
                description=description,
                risk=Risk(score=worst.score, rule_id=worst.match.rule_id,
                          rule_version=worst.match.rule_version),
                image_id=image["image_id"],
                storage_uri=image.get("storage_uri"),
                location=Location(site_id=zone.site_id, zone_id=zone.zone_id),
                local_alert_required=local,
                supervisor_notification_required=supervisor,
                timestamp=ts,
            )
            payload = inc.to_dict()
            self._open[key] = OpenIncident(inc, now, worst.level)
            decision.incidents_created.append(payload)
            if self.outbox:
                self.outbox.put("incidents", inc.incident_id, payload)
            alert = self._alert(inc, worst.level, channels, ts)
            if alert:
                decision.alerts.append(alert)

        # Purge des incidents qui ne sont plus observés (fin de la fenêtre de regroupement).
        for key in [k for k, v in self._open.items() if now - v.last_seen > self.window]:
            del self._open[key]
        return decision
