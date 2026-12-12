"""One-time confirmation tokens bound to tool name + key parameters."""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import threading
import time
from dataclasses import dataclass
from typing import Any, Mapping

from supportops.domain.exceptions import ConfirmationError


def _ttl_seconds() -> int:
    raw = os.environ.get("CONFIRMATION_TOKEN_TTL_SECONDS", "600")
    try:
        return max(1, int(raw))
    except ValueError:
        return 600


def binding_fingerprint(tool_name: str, key_params: Mapping[str, Any]) -> str:
    """Stable hash over tool name and sorted key params (anti-tamper binding)."""
    payload = {
        "tool": tool_name,
        "params": {k: key_params[k] for k in sorted(key_params)},
    }
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


@dataclass
class _TokenRecord:
    fingerprint: str
    expires_at: float
    consumed: bool = False


class ConfirmationTokenStore:
    """Process-local store: issue / validate / consume one-time tokens."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._tokens: dict[str, _TokenRecord] = {}

    def issue(self, tool_name: str, key_params: Mapping[str, Any]) -> str:
        token = secrets.token_urlsafe(32)
        record = _TokenRecord(
            fingerprint=binding_fingerprint(tool_name, key_params),
            expires_at=time.time() + _ttl_seconds(),
        )
        with self._lock:
            self._purge_unlocked()
            self._tokens[token] = record
        return token

    def consume(self, token: str, tool_name: str, key_params: Mapping[str, Any]) -> None:
        """Validate binding and mark consumed. Raises ConfirmationError on failure."""
        expected = binding_fingerprint(tool_name, key_params)
        with self._lock:
            self._purge_unlocked()
            record = self._tokens.get(token)
            if record is None:
                raise ConfirmationError("Invalid or unknown confirmation_token")
            if record.consumed:
                raise ConfirmationError("confirmation_token already consumed")
            if time.time() > record.expires_at:
                del self._tokens[token]
                raise ConfirmationError("confirmation_token expired")
            if record.fingerprint != expected:
                raise ConfirmationError(
                    "confirmation_token does not match tool/params binding"
                )
            record.consumed = True

    def revoke(self, token: str) -> bool:
        """Invalidate a token immediately (e.g. user rejected confirmation)."""
        with self._lock:
            self._purge_unlocked()
            record = self._tokens.pop(token, None)
            return record is not None

    def _purge_unlocked(self) -> None:
        now = time.time()
        dead = [
            k
            for k, v in self._tokens.items()
            if v.consumed or now > v.expires_at
        ]
        for k in dead:
            del self._tokens[k]


# Shared process store for tools
TOKEN_STORE = ConfirmationTokenStore()
