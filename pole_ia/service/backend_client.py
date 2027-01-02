"""
SafeSite Africa — Pôle IA
Client HTTP vers l'API commune (contrat SAFESITE-INT-001 §6). Bibliothèque standard uniquement.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
import uuid
from pathlib import Path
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
    def __init__(self, base_url: str, timeout: float = 2.0, token: Optional[str] = None,
                 device_id: Optional[str] = None, device_secret: Optional[str] = None,
                 device_matricule: Optional[str] = None):
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.token = token
        self.device_id = device_id
        self.device_secret = device_secret
        # Matricule de la lunette (ex. SSA-LUN-000007) généré par le backend : prioritaire sur device_id
        self.device_matricule = device_matricule

    @classmethod
    def from_config(cls, cfg: dict) -> "BackendClient":
        token = os.environ.get(cfg.get("api_token_env", ""), None) if cfg.get("api_token_env") else None
        device_id = os.environ.get(cfg.get("device_id_env", "SAFESITE_DEVICE_ID")) or cfg.get("device_id")
        device_secret = os.environ.get(cfg.get("device_secret_env", "SAFESITE_DEVICE_SECRET"))
        matricule = os.environ.get(cfg.get("device_matricule_env", "SAFESITE_DEVICE_MATRICULE")) or cfg.get("device_matricule")
        return cls(
            cfg["base_url"],
            float(cfg.get("timeout_seconds", 2.0)),
            token=token or None,
            device_id=device_id or None,
            device_secret=device_secret or None,
            device_matricule=matricule or None,
        )

    def _request(self, method: str, path: str, payload: Optional[dict] = None,
                 raw: Optional[bytes] = None, content_type: Optional[str] = None) -> SendResult:
        data = raw if raw is not None else (
            None if payload is None else json.dumps(payload, ensure_ascii=False).encode("utf-8"))
        req = urllib.request.Request(f"{self.base_url}{path}", data=data, method=method)
        req.add_header("Accept", "application/json")
        if data is not None:
            req.add_header("Content-Type", content_type or "application/json; charset=utf-8")
        # Le backend publié n'authentifie que par X-Device-Id : on l'envoie toujours, matricule en plus.
        if self.device_secret and (self.device_id or self.device_matricule):
            if self.device_id:
                req.add_header("X-Device-Id", self.device_id)
            if self.device_matricule:
                req.add_header("X-Device-Matricule", self.device_matricule)
            req.add_header("X-Device-Secret", self.device_secret)
        if self.token:
            req.add_header("Authorization", f"Bearer {self.token}")
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                return SendResult(SENT, resp.status, _json(resp.read()))
        except urllib.error.HTTPError as err:
            body = _json(err.read())
            if err.code == 409:          # déjà enregistré : l'envoi est idempotent
                return SendResult(SENT, 409, body)
            # 404/405 : la route n'existe pas (backend absent, pas encore déployé ou autre serveur
            # sur le même port) → on garde l'objet en attente au lieu de le perdre.
            if err.code in (404, 405, 408, 429) or err.code >= 500:
                return SendResult(OFFLINE, err.code, body, f"HTTP {err.code}")
            return SendResult(REJECTED, err.code, body, f"HTTP {err.code}")
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as err:
            return SendResult(OFFLINE, None, None, str(getattr(err, "reason", err)))

    def post_image(self, path: str, fields: dict, file_path, filename: str, mime: str) -> SendResult:
        """Envoi multipart/form-data (contrat §6.3 : image_id, device_id, captured_at, image)."""
        boundary = "----safesite" + uuid.uuid4().hex
        parts = []
        for k, v in fields.items():
            parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode())
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="image"; filename="{filename}"\r\n'
                     f'Content-Type: {mime}\r\n\r\n'.encode())
        parts.append(Path(file_path).read_bytes())
        parts.append(f"\r\n--{boundary}--\r\n".encode())
        return self._request("POST", path, raw=b"".join(parts),
                             content_type=f"multipart/form-data; boundary={boundary}")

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
