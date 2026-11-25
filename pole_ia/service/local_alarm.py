"""
SafeSite Africa — Pôle IA
Alerte de secours quand le backend est injoignable (contrat §8.5) :

  * ``IotFallback``  : envoie directement la demande d'alerte au dispositif IoT
                       sur le réseau local (URL configurable, fournie par le pôle IoT) ;
  * ``LocalBuzzer`` : fait sonner un buzzer branché sur un GPIO du Raspberry Pi.

Le déclenchement normal reste : IA → backend (POST /alerts) → IoT.
Ces mécanismes ne servent que si cette chaîne est coupée, pour les alertes graves.
"""

from __future__ import annotations

import json
import logging
import threading
import urllib.request
from typing import Optional

from pole_ia.core.contracts import RISK_LEVEL_NAMES

log = logging.getLogger("safesite.alarm")


def _at_least(priority: str, minimum: str) -> bool:
    return RISK_LEVEL_NAMES.index(priority) >= RISK_LEVEL_NAMES.index(minimum)


class IotFallback:
    def __init__(self, cfg: dict):
        self.enabled = bool(cfg.get("enabled"))
        self.url = cfg.get("alert_url")
        self.timeout = float(cfg.get("timeout_seconds", 1.0))
        self.min_priority = cfg.get("min_priority", "HIGH")

    def send(self, alert: dict) -> Optional[str]:
        """Retourne 'sent', 'failed' ou None (non concerné)."""
        if not (self.enabled and self.url and _at_least(alert["priority"], self.min_priority)):
            return None
        req = urllib.request.Request(self.url, data=json.dumps(alert).encode("utf-8"), method="POST",
                                     headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                return "sent" if resp.status < 300 else "failed"
        except Exception as exc:
            log.warning("Alerte IoT directe impossible : %s", exc)
            return "failed"


class LocalBuzzer:
    def __init__(self, cfg: dict):
        self.enabled = bool(cfg.get("enabled"))
        self.min_priority = cfg.get("min_priority", "CRITICAL")
        self.duration = float(cfg.get("duration_seconds", 3))
        self._buzzer = None
        if self.enabled:
            try:
                from gpiozero import Buzzer  # disponible sur Raspberry Pi OS
                self._buzzer = Buzzer(int(cfg.get("buzzer_gpio_pin", 17)))
            except Exception as exc:
                log.warning("Buzzer GPIO indisponible (%s) : alerte sonore locale désactivée.", exc)
                self.enabled = False

    def trigger(self, alert: dict) -> Optional[str]:
        if not (self.enabled and "local_sound" in alert.get("channels", [])
                and _at_least(alert["priority"], self.min_priority)):
            return None
        self._buzzer.beep(on_time=0.3, off_time=0.2, n=max(1, int(self.duration / 0.5)), background=True)
        return "sent"
