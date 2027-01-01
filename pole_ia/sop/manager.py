"""Sessions SOP : chargement des règles, persistance sur disque, une session active par appareil.

Le moteur (engine.py) reste sans entrée/sortie ; ce module sauvegarde chaque
changement pour survivre à une coupure du Raspberry Pi et transmet les événements.
"""
from __future__ import annotations

import json
import re
import threading
from pathlib import Path
from typing import Callable, Dict, List, Optional

from .engine import (ABORTED, COMPLETED, Actor, Result, SequenceEngine, Session, build_session,
                     ppe_states)

_SAFE_ID = re.compile(r"^[A-Za-z0-9_-]+$")


class SessionError(ValueError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


class SopManager:
    def __init__(self, rules_dir, state_dir, on_events: Optional[Callable[[List[dict]], None]] = None,
                 config: Optional[dict] = None, profiles_dir=None):
        self.rules_dir = Path(rules_dir)
        self.state_dir = Path(state_dir)
        self.profiles_dir = Path(profiles_dir) if profiles_dir else None
        self.on_events = on_events or (lambda events: None)
        self.engine = SequenceEngine(config)
        self.sessions: Dict[str, Session] = {}
        self._lock = threading.RLock()
        self._load()

    def _load(self) -> None:
        for path in sorted(self.state_dir.glob("*.json")):
            session = Session.from_dict(json.loads(path.read_text(encoding="utf-8")))
            self.sessions[session.session_id] = session

    def _save(self, session: Session) -> None:
        self.state_dir.mkdir(parents=True, exist_ok=True)
        path = self.state_dir / f"{session.session_id}.json"
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(session.to_dict(), ensure_ascii=False), encoding="utf-8")
        tmp.replace(path)

    def _commit(self, session: Session, result: Result) -> Result:
        self._save(session)
        if result.events:
            self.on_events(result.events)
        return result

    # ------------------------------------------------------------------ règles
    def _read(self, folder: Path, procedure_id: str) -> Optional[dict]:
        path = folder / f"{procedure_id}.json"
        if not _SAFE_ID.match(procedure_id or "") or not path.is_file():
            return None
        return json.loads(path.read_text(encoding="utf-8"))

    def procedures(self) -> List[str]:
        return sorted(p.stem for p in (self.rules_dir / "procedures").glob("*.json"))

    # ------------------------------------------------------------------ sessions
    def active_for(self, device_id: str) -> Optional[Session]:
        return next((s for s in self.sessions.values()
                     if s.device_id == device_id and s.status not in (COMPLETED, ABORTED)), None)

    def get(self, session_id: str) -> Session:
        session = self.sessions.get(session_id)
        if session is None:
            raise SessionError("SESSION_NOT_FOUND", "Session SOP inconnue.")
        return session

    def open(self, procedure_id: str, device_id: str, site_id: str, zone_id: Optional[str],
             actor: Actor):
        with self._lock:
            procedure = self._read(self.rules_dir / "procedures", procedure_id)
            if procedure is None:
                raise SessionError("PROCEDURE_NOT_FOUND", f"Procédure inconnue : {procedure_id}.")
            if self.active_for(device_id):
                raise SessionError("SESSION_ALREADY_ACTIVE", "Une session est déjà ouverte sur cet appareil.")
            profile = self._read(self.profiles_dir, procedure_id) if self.profiles_dir else None
            session = build_session(procedure, device_id, site_id, zone_id, profile)
            self.sessions[session.session_id] = session
            return session, self._commit(session, self.engine.start(session, actor))

    def act(self, session_id: str, action: str, actor: Actor, step_id: Optional[str] = None,
            precondition: Optional[str] = None, reason: Optional[str] = None) -> Result:
        with self._lock:
            session = self.get(session_id)
            engine = self.engine
            calls = {
                "confirm_precondition": lambda: engine.confirm_precondition(session, precondition, actor),
                "report_step": lambda: engine.report_step(session, step_id, actor),
                "approve": lambda: engine.approve(session, step_id, actor),
                "reject": lambda: engine.reject(session, step_id, actor, reason or ""),
                "waive": lambda: engine.waive(session, step_id, actor, reason or ""),
                "abort": lambda: engine.abort(session, actor, reason or ""),
            }
            if action not in calls:
                raise SessionError("UNKNOWN_ACTION", f"Action inconnue : {action}.")
            return self._commit(session, calls[action]())

    def observe(self, device_id: str, persons, now: float, evidence: Optional[dict] = None) -> List[dict]:
        """Appelé après chaque image analysée."""
        with self._lock:
            session = self.active_for(device_id)
            if session is None:
                return []
            before = (dict(session.preconditions), session.status)
            result = self.engine.observe_ppe(session, ppe_states(persons), now, evidence)
            # Pas d'écriture à chaque image (carte SD) : seulement quand quelque chose change.
            if result.events or before != (session.preconditions, session.status):
                self._commit(session, result)
            return result.events
