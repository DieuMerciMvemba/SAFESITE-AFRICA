"""Moteur de séquence : suit une procédure SOP étape par étape (machine à états).

    préconditions ──► étape 1 ──► étape 2 ──► … ──► terminée
                        │  point d'arrêt : un superviseur valide avant la suite

Le moteur ne fait aucune entrée/sortie. Il reçoit des faits (déclaration humaine,
état des EPI vu par la caméra, activité reconnue) et renvoie des événements
``SopEvent``. Une action refusée ne change pas l'état.

Règles :
  * une étape ``checklist`` n'est validée que par un humain ;
  * une étape ``camera`` peut l'être par la caméra ou par un humain (le modèle
    actuel ne reconnaît pas encore les activités) ;
  * on ne saute pas d'étape ; un superviseur peut en dispenser une, avec un motif,
    sauf un point d'arrêt ;
  * un EPI vu manquant sur plusieurs images suspend la procédure ; un EPI non
    visible (``unknown``) n'est jamais considéré comme manquant (contrat §4.4).
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Optional

from pole_ia.core.contracts import Location, Risk, SopEvent, new_uuid, to_iso

RULE_VERSION = "1.0"

# Session
AWAITING_PRECONDITIONS = "awaiting_preconditions"
IN_PROGRESS = "in_progress"
COMPLETED = "completed"
ABORTED = "aborted"
# Étape
PENDING = "pending"
AWAITING_APPROVAL_BEFORE = "awaiting_approval_before"
ACTIVE = "active"
AWAITING_APPROVAL_AFTER = "awaiting_approval_after"
DONE = "done"
WAIVED = "waived"

OPERATOR = "operator"
SUPERVISOR = "supervisor"

#: EPI des règles SOP → attribut vu par la caméra. Les autres sont déclarés par un humain.
CAMERA_PPE = {"casque": "helmet", "gilet_haute_visibilite": "safety_vest"}
TOOLBOX = "toolbox_meeting"
INSTRUCTIONS = "consignes_prealables"

DEFAULT_CONFIG = {
    "minimum_frames": 3,           # images consécutives pour confirmer
    "time_window_seconds": 5.0,    # au-delà, la série d'images repart de zéro
    "minimum_confidence": 0.6,     # reconnaissance d'activité
    # Scores provisoires, à valider par le HSE.
    "risk": {
        "info": 0,
        "step_rejected": 30,
        "step_waived": 30,
        "step_out_of_order": 55,
        "ppe_violation": 60,
        "hold_point_violation": 80,
        "session_aborted": 25,
    },
}


@dataclass
class Actor:
    id: str
    role: str = OPERATOR


@dataclass
class Result:
    accepted: bool
    reason: Optional[str] = None
    events: List[dict] = field(default_factory=list)


@dataclass
class Step:
    id: str
    ordre: int
    texte: str
    detection: str                       # camera | checklist
    epi_requis: List[str]
    point_arret: bool = False
    arret: str = "apres"                 # validation superviseur : avant ou apres l'étape
    state: str = PENDING


@dataclass
class Session:
    procedure_id: str
    titre: str
    device_id: str
    site_id: str
    zone_id: Optional[str]
    steps: List[Step]
    preconditions: Dict[str, Optional[str]]      # nom → None, "camera" ou identifiant de l'acteur
    validation_status: str = "a_valider"
    session_id: str = field(default_factory=new_uuid)
    status: str = AWAITING_PRECONDITIONS
    ppe_violations: List[str] = field(default_factory=list)
    streaks: Dict[str, List[float]] = field(default_factory=dict)   # clé → [nombre, dernier instant]

    def to_dict(self) -> Dict[str, Any]:
        data = asdict(self)
        current = self.current_step()
        data["current_step_id"] = current.id if current else None
        data["missing_preconditions"] = self.missing_preconditions()
        return data

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Session":
        data = dict(data)
        data.pop("current_step_id", None)
        data.pop("missing_preconditions", None)
        data["steps"] = [Step(**s) for s in data["steps"]]
        return cls(**data)

    def current_step(self) -> Optional[Step]:
        return next((s for s in self.steps if s.state not in (DONE, WAIVED)), None)

    def missing_preconditions(self) -> List[str]:
        return [name for name, by in self.preconditions.items() if by is None]


def build_session(procedure: dict, device_id: str, site_id: str, zone_id: Optional[str] = None,
                  profile: Optional[dict] = None) -> Session:
    """Crée une session depuis un fichier de règles (voir generate_rules.py).

    ``profile`` corrige les règles générées, étape par étape, sans les modifier :
    ``{"etapes": {"<id>": {"detection": "checklist", "point_arret": true, "arret": "avant"}}}``.
    """
    overrides = (profile or {}).get("etapes", {})
    unknown = set(overrides) - {s["id"] for s in procedure["etapes"]}
    if unknown:
        raise ValueError(f"Profil : étapes inconnues {sorted(unknown)}")
    steps = []
    for raw in sorted(procedure["etapes"], key=lambda s: s["ordre"]):
        merged = {**raw, **overrides.get(raw["id"], {})}
        step = Step(id=merged["id"], ordre=merged["ordre"], texte=merged["texte"],
                    detection=merged["detection"], epi_requis=list(merged.get("epi_requis", [])),
                    point_arret=bool(merged.get("point_arret")), arret=merged.get("arret", "apres"))
        if step.detection not in ("camera", "checklist") or step.arret not in ("avant", "apres"):
            raise ValueError(f"Étape invalide : {step.id}")
        steps.append(step)
    if not steps:
        raise ValueError("Procédure sans étape")

    pre = procedure.get("preconditions", {})
    names = [TOOLBOX] if pre.get("toolbox_meeting") else []
    if pre.get("consignes_prealables"):
        names.append(INSTRUCTIONS)
    ppe = list(pre.get("epi_base", []))
    for step in steps:
        ppe += step.epi_requis
    names += [f"epi:{p}" for p in dict.fromkeys(ppe)]
    return Session(procedure_id=procedure["id"], titre=procedure.get("titre", procedure["id"]),
                   device_id=device_id, site_id=site_id, zone_id=zone_id, steps=steps,
                   preconditions={n: None for n in names},
                   validation_status=procedure.get("statut_validation", "a_valider"))


class SequenceEngine:
    def __init__(self, config: Optional[dict] = None):
        config = config or {}
        self.cfg = {**DEFAULT_CONFIG, **config,
                    "risk": {**DEFAULT_CONFIG["risk"], **config.get("risk", {})}}

    # ------------------------------------------------------------------ événements
    def _event(self, session: Session, event_type: str, message: str, now: Optional[float],
               step: Optional[Step] = None, actor: Optional[Actor] = None, source: str = "system",
               evidence: Optional[dict] = None, details: Optional[dict] = None) -> dict:
        kwargs = {}
        if now is not None:
            kwargs["timestamp"] = to_iso(datetime.fromtimestamp(now, tz=timezone.utc))
        evidence = evidence or {}
        return SopEvent(
            event_type=event_type,
            session_id=session.session_id,
            procedure_id=session.procedure_id,
            device_id=session.device_id,
            message=message,
            risk=Risk(score=int(self.cfg["risk"].get(event_type, self.cfg["risk"]["info"])),
                      rule_id=f"SOP-{event_type.upper()}", rule_version=RULE_VERSION),
            location=Location(site_id=session.site_id, zone_id=session.zone_id),
            step_id=step.id if step else None,
            source=source,
            actor_id=actor.id if actor else None,
            actor_role=actor.role if actor else None,
            detection_id=evidence.get("detection_id"),
            image_id=evidence.get("image_id"),
            storage_uri=evidence.get("storage_uri"),
            details=details or {},
            **kwargs,
        ).to_dict()

    # ------------------------------------------------------------------ cycle de vie
    def start(self, session: Session, actor: Actor, now: Optional[float] = None) -> Result:
        events = [self._event(session, "session_started", f"Procédure « {session.titre} » ouverte.",
                              now, actor=actor, source="human",
                              details={"statut_validation": session.validation_status})]
        return Result(True, events=events + self._advance(session, now))

    def abort(self, session: Session, actor: Actor, reason: str, now: Optional[float] = None) -> Result:
        if refused := self._closed(session) or self._need_supervisor(actor) or self._need_reason(reason):
            return refused
        session.status = ABORTED
        return Result(True, events=[self._event(session, "session_aborted", "Procédure interrompue.", now,
                                                step=session.current_step(), actor=actor,
                                                source="human", details={"motif": reason})])

    # ------------------------------------------------------------------ actions humaines
    def confirm_precondition(self, session: Session, name: str, actor: Actor,
                             now: Optional[float] = None) -> Result:
        if refused := self._closed(session):
            return refused
        if name not in session.preconditions:
            return Result(False, f"Précondition inconnue : {name}")
        ppe = name[4:] if name.startswith("epi:") else None
        lifting = ppe in session.ppe_violations
        # La caméra a vu l'EPI manquant : seule une personne habilitée peut passer outre.
        if lifting and actor.role != SUPERVISOR:
            return Result(False, "EPI vu manquant : seul un superviseur peut lever l'alerte.")
        session.preconditions[name] = actor.id
        events = []
        if lifting:
            session.ppe_violations.remove(ppe)
            events.append(self._event(session, "ppe_restored", f"EPI confirmé par le superviseur : {ppe}.",
                                      now, actor=actor, source="human", details={"epi": ppe}))
        events.append(self._event(session, "precondition_confirmed", f"Précondition confirmée : {name}.",
                                  now, actor=actor, source="human", details={"precondition": name}))
        return Result(True, events=events + self._advance(session, now))

    def report_step(self, session: Session, step_id: str, actor: Actor,
                    now: Optional[float] = None) -> Result:
        """Un opérateur ou un superviseur déclare l'étape réalisée."""
        return self._complete(session, step_id, "human", now, actor=actor)

    def approve(self, session: Session, step_id: str, actor: Actor, now: Optional[float] = None) -> Result:
        step, refused = self._awaiting(session, step_id, actor)
        if refused:
            return refused
        if session.ppe_violations:
            return Result(False, "Validation impossible tant qu'un EPI est manquant.")
        after = step.state == AWAITING_APPROVAL_AFTER
        step.state = DONE if after else ACTIVE
        events = [self._event(session, "step_approved", f"Point d'arrêt levé : étape {step.ordre}.", now,
                              step=step, actor=actor, source="human",
                              details={"moment": "apres" if after else "avant"})]
        return Result(True, events=events + (self._advance(session, now) if after else []))

    def reject(self, session: Session, step_id: str, actor: Actor, reason: str,
               now: Optional[float] = None) -> Result:
        step, refused = self._awaiting(session, step_id, actor)
        refused = refused or self._need_reason(reason)
        if refused:
            return refused
        if step.state == AWAITING_APPROVAL_AFTER:
            step.state = ACTIVE                       # à refaire
        return Result(True, events=[self._event(
            session, "step_rejected", f"Étape {step.ordre} refusée par le superviseur.", now,
            step=step, actor=actor, source="human", details={"motif": reason})])

    def waive(self, session: Session, step_id: str, actor: Actor, reason: str,
              now: Optional[float] = None) -> Result:
        """Dispense motivée de l'étape courante (ex. blindage inutile sur sol stable)."""
        if refused := self._closed(session) or self._need_supervisor(actor) or self._need_reason(reason):
            return refused
        step = session.current_step()
        if session.status != IN_PROGRESS or step is None or step.id != step_id:
            return Result(False, "Seule l'étape courante peut être dispensée.")
        if step.point_arret:
            return Result(False, "Un point d'arrêt ne peut pas être dispensé.")
        if session.ppe_violations:
            return Result(False, "Dispense impossible tant qu'un EPI est manquant.")
        step.state = WAIVED
        events = [self._event(session, "step_waived", f"Étape {step.ordre} dispensée.", now, step=step,
                              actor=actor, source="human", details={"motif": reason})]
        return Result(True, events=events + self._advance(session, now))

    # ------------------------------------------------------------------ observations caméra
    def observe_ppe(self, session: Session, states: Dict[str, str], now: float,
                    evidence: Optional[dict] = None) -> Result:
        """``states`` : {"helmet": "present|missing|unknown", "safety_vest": …} pour une image."""
        if refused := self._closed(session):
            return refused
        events: List[dict] = []
        for ppe, attribute in CAMERA_PPE.items():
            name = f"epi:{ppe}"
            if name not in session.preconditions:
                continue
            state = states.get(attribute, "unknown")
            missing = self._streak(session, f"missing:{ppe}", state == "missing", now)
            present = self._streak(session, f"present:{ppe}", state == "present", now)
            if missing and ppe not in session.ppe_violations:
                session.ppe_violations.append(ppe)
                session.preconditions[name] = None
                events.append(self._event(
                    session, "ppe_violation", f"EPI manquant : {ppe}. Procédure suspendue.", now,
                    step=session.current_step(), source="camera", evidence=evidence,
                    details={"epi": ppe}))
            elif present:
                if ppe in session.ppe_violations:
                    session.ppe_violations.remove(ppe)
                    events.append(self._event(
                        session, "ppe_restored", f"EPI de nouveau porté : {ppe}.", now,
                        source="camera", evidence=evidence, details={"epi": ppe}))
                if session.preconditions[name] is None:
                    session.preconditions[name] = "camera"
        return Result(True, events=events + self._advance(session, now))

    def observe_step(self, session: Session, step_id: str, confidence: float, now: float,
                     evidence: Optional[dict] = None) -> Result:
        """Activité reconnue par la vision. Confirmée sur plusieurs images consécutives."""
        if refused := self._closed(session):
            return refused
        seen = confidence >= self.cfg["minimum_confidence"]
        if not self._streak(session, f"step:{step_id}", seen, now):
            return Result(False, "En attente de confirmation.")
        session.streaks.pop(f"step:{step_id}", None)
        return self._complete(session, step_id, "camera", now, evidence=evidence)

    # ------------------------------------------------------------------ interne
    def _complete(self, session: Session, step_id: str, source: str, now: Optional[float],
                  actor: Optional[Actor] = None, evidence: Optional[dict] = None) -> Result:
        if refused := self._closed(session):
            return refused
        step = next((s for s in session.steps if s.id == step_id), None)
        if step is None:
            return Result(False, f"Étape inconnue : {step_id}")
        if step.state in (DONE, WAIVED):
            return Result(False, "Étape déjà close.")
        if source == "camera" and step.detection == "checklist":
            return Result(False, "Étape checklist : validation humaine obligatoire.")

        current = session.current_step()
        held = current.state in (AWAITING_APPROVAL_BEFORE, AWAITING_APPROVAL_AFTER)
        early = session.status == AWAITING_PRECONDITIONS
        if early or step is not current or current.state == AWAITING_APPROVAL_BEFORE:
            if early:
                reason = "Préconditions non remplies : " + ", ".join(session.missing_preconditions())
            elif held:
                reason = f"Point d'arrêt non levé à l'étape {current.ordre}."
            else:
                reason = f"Étape {current.ordre} attendue avant l'étape {step.ordre}."
            kind = "hold_point_violation" if held else "step_out_of_order"
            skipped = [s.id for s in session.steps
                       if current.ordre <= s.ordre < step.ordre and s.state not in (DONE, WAIVED)]
            return Result(False, reason, [self._event(
                session, kind, reason, now, step=step, actor=actor, source=source, evidence=evidence,
                details={"etape_attendue": current.id, "etapes_sautees": skipped})])
        if current.state == AWAITING_APPROVAL_AFTER:
            return Result(False, "Étape déjà déclarée, en attente du superviseur.")
        if session.ppe_violations:
            return Result(False, "Procédure suspendue : EPI manquant.")

        events = [self._event(session, "step_completed", f"Étape {step.ordre} réalisée.", now, step=step,
                              actor=actor, source=source, evidence=evidence)]
        if step.point_arret and step.arret == "apres":
            step.state = AWAITING_APPROVAL_AFTER
            events.append(self._approval_request(session, step, now))
        else:
            step.state = DONE
            events += self._advance(session, now)
        return Result(True, events=events)

    def _approval_request(self, session: Session, step: Step, now: Optional[float]) -> dict:
        return self._event(session, "approval_requested",
                           f"Point d'arrêt : validation superviseur requise, étape {step.ordre}.",
                           now, step=step, details={"moment": step.arret})

    def _advance(self, session: Session, now: Optional[float]) -> List[dict]:
        events: List[dict] = []
        if session.status == AWAITING_PRECONDITIONS:
            if session.missing_preconditions():
                return events
            session.status = IN_PROGRESS
            events.append(self._event(session, "preconditions_met", "Préconditions remplies.", now))
        if session.status != IN_PROGRESS:
            return events
        step = session.current_step()
        if step is None:
            session.status = COMPLETED
            events.append(self._event(session, "session_completed", "Procédure terminée.", now))
        elif step.state == PENDING:
            if step.point_arret and step.arret == "avant":
                step.state = AWAITING_APPROVAL_BEFORE
                events.append(self._approval_request(session, step, now))
            else:
                step.state = ACTIVE
        return events

    def _streak(self, session: Session, key: str, seen: bool, now: float) -> bool:
        """Vrai quand le fait a été vu sur assez d'images consécutives et rapprochées."""
        if not seen:
            session.streaks.pop(key, None)
            return False
        count, last = session.streaks.get(key, [0, now])
        count = 1 if now - last > self.cfg["time_window_seconds"] else count + 1
        session.streaks[key] = [count, now]
        return count >= self.cfg["minimum_frames"]

    @staticmethod
    def _closed(session: Session) -> Optional[Result]:
        if session.status in (COMPLETED, ABORTED):
            return Result(False, "Session close.")
        return None

    @staticmethod
    def _need_supervisor(actor: Actor) -> Optional[Result]:
        return None if actor.role == SUPERVISOR else Result(False, "Action réservée au superviseur.")

    @staticmethod
    def _need_reason(reason: str) -> Optional[Result]:
        return None if reason and reason.strip() else Result(False, "Un motif est obligatoire.")

    def _awaiting(self, session: Session, step_id: str, actor: Actor):
        if refused := self._closed(session) or self._need_supervisor(actor):
            return None, refused
        step = session.current_step()
        if step is None or step.id != step_id or step.state not in (
                AWAITING_APPROVAL_BEFORE, AWAITING_APPROVAL_AFTER):
            return None, Result(False, "Aucune validation attendue pour cette étape.")
        return step, None


def ppe_states(persons: Iterable[Any]) -> Dict[str, str]:
    """Résume une image : un seul EPI manquant suffit, ``present`` exige que tous le portent."""
    persons = list(persons)
    result = {}
    for attribute in CAMERA_PPE.values():
        states = [getattr(p, attribute).state for p in persons]
        if "missing" in states:
            result[attribute] = "missing"
        elif states and all(s == "present" for s in states):
            result[attribute] = "present"
        else:
            result[attribute] = "unknown"
    return result
