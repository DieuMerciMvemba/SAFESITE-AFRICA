"""
SafeSite Africa — Pôle IA
Contrats de données conformes au document SAFESITE-INT-001 (version 1.0).

Ce module définit les objets échangés avec les pôles IoT et Fullstack :
  * Detection      (section 4 du contrat)
  * Incident       (section 5 du contrat)
  * AlertRequest   (section 8.3 du contrat)

Règle d'or : tout objet qui sort du pôle IA passe par ``to_dict()``, qui
appelle ``validate()``. Un objet non conforme lève ``ContractError``.

Seule la bibliothèque standard est utilisée (pas de Pydantic) pour rester
léger sur le Raspberry Pi.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

SCHEMA_VERSION = "1.0"

# ---------------------------------------------------------------------------
# Valeurs contrôlées (contrat SAFESITE-INT-001)
# ---------------------------------------------------------------------------

#: Section 4.4 — états d'un traitement
PROCESSING_STATUSES = ("completed", "failed", "partial")

#: Section 4.4 — états d'un EPI
PPE_STATES = ("present", "missing", "unknown")

#: Section 5.4 — types d'incidents du MVP
INCIDENT_TYPES = {
    "missing_helmet": "Absence de casque",
    "missing_safety_vest": "Absence de gilet de sécurité",
    "fire_smoke": "Feu ou fumée",
    "unprotected_hole": "Trou ou ouverture non protégée",
    "restricted_zone_entry": "Entrée en zone interdite",
    "dangerous_work_at_height": "Travail dangereux en hauteur",
}

#: Section 5.5 — statuts d'un incident
INCIDENT_STATUSES = ("open", "acknowledged", "resolved", "false_positive")

#: Section 5.3 — niveaux de risque officiels (bornes incluses)
RISK_LEVELS = (
    ("INFO", 0, 24),
    ("MEDIUM", 25, 49),
    ("HIGH", 50, 74),
    ("CRITICAL", 75, 100),
)
RISK_LEVEL_NAMES = tuple(name for name, _, _ in RISK_LEVELS)

#: Section 8.3 — canaux d'alerte
ALERT_CHANNELS = ("local_vibration", "local_sound", "supervisor_notification", "dashboard")

#: Section 9.2 — états de synchronisation
SYNC_STATES = ("pending", "synced", "failed")


class ContractError(ValueError):
    """Objet non conforme au contrat SAFESITE-INT-001."""


# ---------------------------------------------------------------------------
# Utilitaires communs
# ---------------------------------------------------------------------------

def new_uuid() -> str:
    """Identifiant UUID v4 au format chaîne (section 3)."""
    return str(uuid.uuid4())


def utc_now_iso() -> str:
    """Date et heure courantes en ISO 8601 UTC, ex. 2026-10-11T14:30:00Z."""
    return to_iso(datetime.now(timezone.utc))


def to_iso(dt: datetime) -> str:
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def risk_level_from_score(score: int) -> str:
    """Convertit un score 0-100 en niveau officiel INFO/MEDIUM/HIGH/CRITICAL."""
    _check_score(score, "score")
    for name, low, high in RISK_LEVELS:
        if low <= score <= high:
            return name
    raise ContractError(f"score hors bornes : {score}")  # inatteignable


def _require(cond: bool, message: str) -> None:
    if not cond:
        raise ContractError(message)


def _check_uuid(value: Any, name: str) -> None:
    _require(isinstance(value, str) and value != "", f"{name} doit être une chaîne non vide")
    try:
        uuid.UUID(value)
    except ValueError as exc:
        raise ContractError(f"{name} doit être un UUID : {value!r}") from exc


def _check_iso(value: Any, name: str) -> None:
    _require(isinstance(value, str), f"{name} doit être une date ISO 8601 UTC")
    _require(value.endswith("Z"), f"{name} doit être en UTC (suffixe Z) : {value!r}")
    try:
        datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ")
    except ValueError as exc:
        raise ContractError(f"{name} n'est pas au format ISO 8601 : {value!r}") from exc


def _check_confidence(value: Any, name: str) -> None:
    _require(isinstance(value, (int, float)) and not isinstance(value, bool),
             f"{name} doit être un nombre")
    _require(0.0 <= float(value) <= 1.0, f"{name} doit être entre 0 et 1 : {value}")


def _check_score(value: Any, name: str) -> None:
    _require(isinstance(value, int) and not isinstance(value, bool), f"{name} doit être un entier")
    _require(0 <= value <= 100, f"{name} doit être entre 0 et 100 : {value}")


# ---------------------------------------------------------------------------
# Section 4 — Détection
# ---------------------------------------------------------------------------

@dataclass
class BBox:
    x_min: int
    y_min: int
    x_max: int
    y_max: int

    def validate(self, width: int, height: int) -> None:
        for name in ("x_min", "y_min", "x_max", "y_max"):
            v = getattr(self, name)
            _require(isinstance(v, int) and not isinstance(v, bool), f"bbox.{name} doit être un entier")
        _require(0 <= self.x_min < self.x_max <= width, f"bbox x hors image : {self}")
        _require(0 <= self.y_min < self.y_max <= height, f"bbox y hors image : {self}")

    def to_dict(self) -> Dict[str, int]:
        return {"x_min": self.x_min, "y_min": self.y_min, "x_max": self.x_max, "y_max": self.y_max}


@dataclass
class ImageRef:
    image_id: str
    captured_at: str
    width: int
    height: int
    storage_uri: Optional[str] = None

    def validate(self, size_known: bool = True) -> None:
        _check_uuid(self.image_id, "image.image_id")
        _check_iso(self.captured_at, "image.captured_at")
        # Une image illisible (processing_status=failed) n'a pas de dimensions : 0 est alors accepté.
        low = 1 if size_known else 0
        _require(isinstance(self.width, int) and self.width >= low, f"image.width doit être >= {low}")
        _require(isinstance(self.height, int) and self.height >= low, f"image.height doit être >= {low}")
        _require(self.storage_uri is None or isinstance(self.storage_uri, str),
                 "image.storage_uri doit être une chaîne ou null")

    def to_dict(self) -> Dict[str, Any]:
        return {
            "image_id": self.image_id,
            "storage_uri": self.storage_uri,
            "captured_at": self.captured_at,
            "width": self.width,
            "height": self.height,
        }


@dataclass
class ModelInfo:
    name: str
    version: str
    inference_time_ms: int

    def validate(self) -> None:
        _require(isinstance(self.name, str) and self.name, "model.name obligatoire")
        _require(isinstance(self.version, str) and self.version, "model.version obligatoire")
        _require(isinstance(self.inference_time_ms, int) and self.inference_time_ms >= 0,
                 "model.inference_time_ms doit être un entier >= 0")

    def to_dict(self) -> Dict[str, Any]:
        return {"name": self.name, "version": self.version, "inference_time_ms": self.inference_time_ms}


@dataclass
class DetectedObject:
    class_id: int
    class_name: str
    confidence: float
    bbox: BBox
    attributes: Dict[str, str] = field(default_factory=dict)

    def validate(self, width: int, height: int) -> None:
        _require(isinstance(self.class_id, int) and self.class_id >= 0, "class_id doit être un entier >= 0")
        _require(isinstance(self.class_name, str) and self.class_name, "class_name obligatoire")
        _check_confidence(self.confidence, "confidence")
        self.bbox.validate(width, height)
        for key, value in self.attributes.items():
            if key in ("helmet", "safety_vest"):
                _require(value in PPE_STATES, f"attribut {key} invalide : {value!r} (attendu {PPE_STATES})")

    def to_dict(self) -> Dict[str, Any]:
        return {
            "class_id": self.class_id,
            "class_name": self.class_name,
            "confidence": round(float(self.confidence), 4),
            "bbox": self.bbox.to_dict(),
            "attributes": dict(self.attributes),
        }


@dataclass
class SceneAnalysis:
    """Analyse complémentaire (CLIP). Désactivée tant que CLIP n'est pas intégré."""
    enabled: bool = False
    model: Optional[str] = "none"
    labels: List[Dict[str, Any]] = field(default_factory=list)

    def validate(self) -> None:
        _require(isinstance(self.enabled, bool), "scene_analysis.enabled doit être booléen")
        for lab in self.labels:
            _require(isinstance(lab.get("label"), str), "scene_analysis.labels[].label obligatoire")
            _check_confidence(lab.get("confidence"), "scene_analysis.labels[].confidence")

    def to_dict(self) -> Dict[str, Any]:
        return {"enabled": self.enabled, "model": self.model or "none", "labels": list(self.labels)}


@dataclass
class ProcessingError:
    code: str
    message: str
    details: Optional[Any] = None

    def to_dict(self) -> Dict[str, Any]:
        return {"code": self.code, "message": self.message, "details": self.details}


@dataclass
class Detection:
    device_id: str
    image: ImageRef
    model: ModelInfo
    detections: List[DetectedObject] = field(default_factory=list)
    scene_analysis: SceneAnalysis = field(default_factory=SceneAnalysis)
    processing_status: str = "completed"
    error: Optional[ProcessingError] = None
    detection_id: str = field(default_factory=new_uuid)
    timestamp: str = field(default_factory=utc_now_iso)
    schema_version: str = SCHEMA_VERSION

    def validate(self) -> None:
        _require(self.schema_version == SCHEMA_VERSION, f"schema_version doit valoir {SCHEMA_VERSION}")
        _check_uuid(self.detection_id, "detection_id")
        _require(isinstance(self.device_id, str) and self.device_id, "device_id obligatoire")
        _check_iso(self.timestamp, "timestamp")
        self.image.validate(size_known=self.processing_status != "failed")
        self.model.validate()
        self.scene_analysis.validate()
        _require(self.processing_status in PROCESSING_STATUSES,
                 f"processing_status invalide : {self.processing_status!r}")
        # Règle 4.4.6 : une erreur ne doit pas ressembler à une détection vide.
        if self.processing_status == "failed":
            _require(self.error is not None, "processing_status=failed exige un objet error")
        if self.processing_status == "completed":
            _require(self.error is None, "processing_status=completed exige error=null")
        for obj in self.detections:
            obj.validate(self.image.width, self.image.height)

    def to_dict(self) -> Dict[str, Any]:
        self.validate()
        return {
            "schema_version": self.schema_version,
            "detection_id": self.detection_id,
            "device_id": self.device_id,
            "timestamp": self.timestamp,
            "image": self.image.to_dict(),
            "model": self.model.to_dict(),
            "detections": [d.to_dict() for d in self.detections],
            "scene_analysis": self.scene_analysis.to_dict(),
            "processing_status": self.processing_status,
            "error": self.error.to_dict() if self.error else None,
        }


# ---------------------------------------------------------------------------
# Section 5 — Incident
# ---------------------------------------------------------------------------

@dataclass
class Risk:
    score: int
    rule_id: str
    rule_version: str = "1.0"
    level: Optional[str] = None  # calculé depuis le score si absent

    def validate(self) -> None:
        _check_score(self.score, "risk.score")
        expected = risk_level_from_score(self.score)
        _require(self.level == expected,
                 f"risk.level {self.level!r} incohérent avec le score {self.score} (attendu {expected})")
        _require(isinstance(self.rule_id, str) and self.rule_id, "risk.rule_id obligatoire")

    def to_dict(self) -> Dict[str, Any]:
        if self.level is None:
            self.level = risk_level_from_score(self.score)
        self.validate()
        return {"score": self.score, "level": self.level, "rule_id": self.rule_id,
                "rule_version": self.rule_version}


@dataclass
class Location:
    site_id: str
    zone_id: Optional[str] = None
    latitude: Optional[float] = None
    longitude: Optional[float] = None

    def to_dict(self) -> Dict[str, Any]:
        return {"site_id": self.site_id, "zone_id": self.zone_id,
                "latitude": self.latitude, "longitude": self.longitude}


@dataclass
class Incident:
    detection_id: str
    device_id: str
    incident_type: str
    risk: Risk
    image_id: str
    location: Location
    title: Optional[str] = None
    description: str = ""
    storage_uri: Optional[str] = None
    status: str = "open"
    local_alert_required: bool = False
    supervisor_notification_required: bool = False
    sync_state: str = "pending"
    last_synced_at: Optional[str] = None
    incident_id: str = field(default_factory=new_uuid)
    timestamp: str = field(default_factory=utc_now_iso)
    schema_version: str = SCHEMA_VERSION

    def validate(self) -> None:
        _require(self.schema_version == SCHEMA_VERSION, f"schema_version doit valoir {SCHEMA_VERSION}")
        _check_uuid(self.incident_id, "incident_id")
        _check_uuid(self.detection_id, "detection_id")
        _check_uuid(self.image_id, "evidence.image_id")
        _require(isinstance(self.device_id, str) and self.device_id, "device_id obligatoire")
        _check_iso(self.timestamp, "timestamp")
        _require(self.incident_type in INCIDENT_TYPES, f"incident_type inconnu : {self.incident_type!r}")
        _require(self.status in INCIDENT_STATUSES, f"status invalide : {self.status!r}")
        _require(self.sync_state in SYNC_STATES, f"synchronization.state invalide : {self.sync_state!r}")
        _require(bool(self.location.site_id), "location.site_id obligatoire")

    def to_dict(self) -> Dict[str, Any]:
        if self.title is None:
            self.title = INCIDENT_TYPES.get(self.incident_type, self.incident_type)
        risk = self.risk.to_dict()
        self.validate()
        return {
            "schema_version": self.schema_version,
            "incident_id": self.incident_id,
            "detection_id": self.detection_id,
            "device_id": self.device_id,
            "timestamp": self.timestamp,
            "incident_type": self.incident_type,
            "title": self.title,
            "description": self.description,
            "risk": risk,
            "evidence": {"image_id": self.image_id, "storage_uri": self.storage_uri},
            "location": self.location.to_dict(),
            "status": self.status,
            "alert": {
                "local_alert_required": self.local_alert_required,
                "supervisor_notification_required": self.supervisor_notification_required,
            },
            "synchronization": {"state": self.sync_state, "last_synced_at": self.last_synced_at},
        }


# ---------------------------------------------------------------------------
# Section 8.3 — Demande d'alerte
# ---------------------------------------------------------------------------

@dataclass
class AlertRequest:
    incident_id: str
    device_id: str
    priority: str
    channels: List[str]
    message: str
    acknowledgement_required: bool = False
    alert_id: str = field(default_factory=new_uuid)
    timestamp: str = field(default_factory=utc_now_iso)
    schema_version: str = SCHEMA_VERSION

    def validate(self) -> None:
        _require(self.schema_version == SCHEMA_VERSION, f"schema_version doit valoir {SCHEMA_VERSION}")
        _check_uuid(self.alert_id, "alert_id")
        _check_uuid(self.incident_id, "incident_id")
        _check_iso(self.timestamp, "timestamp")
        _require(self.priority in RISK_LEVEL_NAMES, f"priority invalide : {self.priority!r}")
        _require(len(self.channels) > 0, "channels ne doit pas être vide")
        for ch in self.channels:
            _require(ch in ALERT_CHANNELS, f"canal d'alerte inconnu : {ch!r}")
        _require(isinstance(self.message, str) and self.message, "message obligatoire")

    def to_dict(self) -> Dict[str, Any]:
        self.validate()
        return {
            "schema_version": self.schema_version,
            "alert_id": self.alert_id,
            "incident_id": self.incident_id,
            "device_id": self.device_id,
            "timestamp": self.timestamp,
            "priority": self.priority,
            "channels": list(self.channels),
            "message": self.message,
            "acknowledgement_required": self.acknowledgement_required,
        }


# ---------------------------------------------------------------------------
# Événements de séquence SOP (extension du pôle IA, hors SAFESITE-INT-001 v1.0)
# ---------------------------------------------------------------------------

SOP_EVENT_TYPES = (
    "session_started", "precondition_confirmed", "preconditions_met",
    "step_completed", "approval_requested", "step_approved", "step_rejected", "step_waived",
    "step_out_of_order", "hold_point_violation", "ppe_violation", "ppe_restored",
    "session_completed", "session_aborted",
)
SOP_SOURCES = ("camera", "human", "system")
SOP_ROLES = ("operator", "supervisor")


@dataclass
class SopEvent:
    """Ce qui se passe pendant l'exécution d'une procédure. Mêmes conventions que les
    sections 3 à 5 du contrat : UUID, ISO 8601 UTC, objets risk et location."""
    event_type: str
    session_id: str
    procedure_id: str
    device_id: str
    message: str
    risk: Risk
    location: Location
    step_id: Optional[str] = None
    source: str = "system"
    actor_id: Optional[str] = None
    actor_role: Optional[str] = None
    detection_id: Optional[str] = None
    image_id: Optional[str] = None
    storage_uri: Optional[str] = None
    details: Dict[str, Any] = field(default_factory=dict)
    event_id: str = field(default_factory=new_uuid)
    timestamp: str = field(default_factory=utc_now_iso)
    schema_version: str = SCHEMA_VERSION

    def validate(self) -> None:
        _require(self.schema_version == SCHEMA_VERSION, f"schema_version doit valoir {SCHEMA_VERSION}")
        _check_uuid(self.event_id, "event_id")
        _check_uuid(self.session_id, "session_id")
        _check_iso(self.timestamp, "timestamp")
        _require(self.event_type in SOP_EVENT_TYPES, f"event_type inconnu : {self.event_type!r}")
        _require(isinstance(self.procedure_id, str) and self.procedure_id, "procedure_id obligatoire")
        _require(isinstance(self.device_id, str) and self.device_id, "device_id obligatoire")
        _require(isinstance(self.message, str) and self.message, "message obligatoire")
        _require(self.source in SOP_SOURCES, f"source invalide : {self.source!r}")
        _require(self.actor_role is None or self.actor_role in SOP_ROLES,
                 f"actor.role invalide : {self.actor_role!r}")
        _require(bool(self.location.site_id), "location.site_id obligatoire")

    def to_dict(self) -> Dict[str, Any]:
        risk = self.risk.to_dict()
        self.validate()
        actor = None if self.actor_id is None else {"id": self.actor_id, "role": self.actor_role}
        return {
            "schema_version": self.schema_version,
            "event_id": self.event_id,
            "event_type": self.event_type,
            "session_id": self.session_id,
            "procedure_id": self.procedure_id,
            "step_id": self.step_id,
            "device_id": self.device_id,
            "timestamp": self.timestamp,
            "source": self.source,
            "actor": actor,
            "risk": risk,
            "location": self.location.to_dict(),
            "evidence": {"detection_id": self.detection_id, "image_id": self.image_id,
                         "storage_uri": self.storage_uri},
            "message": self.message,
            "details": dict(self.details),
        }


# ---------------------------------------------------------------------------
# Validation de JSON reçus (utile pour les tests de conformité INT-03 / INT-04)
# ---------------------------------------------------------------------------

_DETECTION_KEYS = ("schema_version", "detection_id", "device_id", "timestamp", "image", "model",
                   "detections", "scene_analysis", "processing_status", "error")
_INCIDENT_KEYS = ("schema_version", "incident_id", "detection_id", "device_id", "timestamp",
                  "incident_type", "title", "description", "risk", "evidence", "location",
                  "status", "alert", "synchronization")
_ALERT_KEYS = ("schema_version", "alert_id", "incident_id", "device_id", "timestamp", "priority",
               "channels", "message", "acknowledgement_required")


def validate_detection_dict(data: Dict[str, Any]) -> None:
    """Vérifie qu'un dictionnaire JSON est une détection conforme (section 4)."""
    for key in _DETECTION_KEYS:
        _require(key in data, f"champ obligatoire manquant : {key}")
    img, mdl = data["image"], data["model"]
    err = data["error"]
    Detection(
        detection_id=data["detection_id"],
        device_id=data["device_id"],
        timestamp=data["timestamp"],
        schema_version=data["schema_version"],
        image=ImageRef(img["image_id"], img["captured_at"], img["width"], img["height"],
                       img.get("storage_uri")),
        model=ModelInfo(mdl["name"], mdl["version"], mdl["inference_time_ms"]),
        detections=[
            DetectedObject(d["class_id"], d["class_name"], d["confidence"], BBox(**d["bbox"]),
                           d.get("attributes") or {})
            for d in data["detections"]
        ],
        scene_analysis=SceneAnalysis(**data["scene_analysis"]),
        processing_status=data["processing_status"],
        error=ProcessingError(**err) if err else None,
    ).validate()


def validate_incident_dict(data: Dict[str, Any]) -> None:
    """Vérifie qu'un dictionnaire JSON est un incident conforme (section 5)."""
    for key in _INCIDENT_KEYS:
        _require(key in data, f"champ obligatoire manquant : {key}")
    r = data["risk"]
    Risk(score=r["score"], level=r["level"], rule_id=r["rule_id"],
         rule_version=r.get("rule_version", "1.0")).validate()
    Incident(
        incident_id=data["incident_id"],
        detection_id=data["detection_id"],
        device_id=data["device_id"],
        timestamp=data["timestamp"],
        schema_version=data["schema_version"],
        incident_type=data["incident_type"],
        title=data["title"],
        description=data["description"],
        risk=Risk(score=r["score"], level=r["level"], rule_id=r["rule_id"]),
        image_id=data["evidence"]["image_id"],
        storage_uri=data["evidence"].get("storage_uri"),
        location=Location(**data["location"]),
        status=data["status"],
        sync_state=data["synchronization"]["state"],
    ).validate()


def validate_alert_dict(data: Dict[str, Any]) -> None:
    """Vérifie qu'un dictionnaire JSON est une demande d'alerte conforme (section 8.3)."""
    for key in _ALERT_KEYS:
        _require(key in data, f"champ obligatoire manquant : {key}")
    AlertRequest(**{k: data[k] for k in _ALERT_KEYS}).validate()
