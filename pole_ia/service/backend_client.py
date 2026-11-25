"""
SafeSite Africa — Pôle IA
Client HTTP vers l'API commune (contrat SAFESITE-INT-001 §6). Bibliothèque standard uniquement.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any, Optional

# Résultats d'un envoi
SENT = "sent"            # accepté (200 / 201 / 202) ou déjà présent (409 idempotent)
REJECTED = "rejected"    # refusé définitivement (400, 422…) : ne pas renvoyer tel quel
OFFLINE = "offline"      # réseau ou serveur indisponible : à réessayer plus tard


@dataclass
class SendResult:
    outcome: str
    status: Optional[int]
    body: Any = None
    error: Optional[str] = None


class BackendClient:
    def __init__(self, base_url: str, timeout: float = 2.0, token: Optional[str] = None):
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.token = token

    @classmethod
    def from_config(cls, cfg: dict) -> "BackendClient":
        token = os.environ.get(cfg.get("api_token_env", ""), None) if cfg.get("api_token_env") else None
        return cls(cfg["base_url"], float(cfg.get("timeout_seconds", 2.0)), token)

    def _request(self, method: str, path: str, payload: Optional[dict] = None) -> SendResult:
        data = None if payload is None else json.dumps(payload, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(f"{self.base_url}{path}", data=data, method=method)
        req.add_header("Accept", "application/json")
        if data is not None:
            req.add_header("Content-Type", "application/json; charset=utf-8")
        if self.token:
            req.add_header("Authorization", f"Bearer {self.token}")
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                return SendResult(SENT, resp.status, _json(resp.read()))
        except urllib.error.HTTPError as err:
            body = _json(err.read())
            if err.code == 409:          # déjà enregistré : l'envoi est idempotent
                return SendResult(SENT, 409, body)
            # 404 / 405 : la route n'existe pas sur ce serveur (API commune pas encore déployée,
            # ou autre service sur le port). Ce n'est pas une erreur de format : on garde l'objet
            # en attente au lieu de l'isoler définitivement.
            if err.code in (404, 405, 408, 429) or err.code >= 500:
                return SendResult(OFFLINE, err.code, body, f"HTTP {err.code}")
            return SendResult(REJECTED, err.code, body, f"HTTP {err.code}")
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as err:
            return SendResult(OFFLINE, None, None, str(getattr(err, "reason", err)))

    def post(self, path: str, payload: dict) -> SendResult:
        return self._request("POST", path, payload)

    def get(self, path: str) -> SendResult:
        return self._request("GET", path)

    def health(self) -> bool:
        return self.get("/health").outcome == SENT


def _json(raw: bytes):
    try:
        return json.loads(raw.decode("utf-8")) if raw else None
    except (ValueError, UnicodeDecodeError):
        return None
