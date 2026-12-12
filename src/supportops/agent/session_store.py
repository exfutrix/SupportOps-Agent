"""In-memory multi-turn session state (history, context, pending confirm)."""

from __future__ import annotations

import threading
import uuid
from dataclasses import dataclass, field
from typing import Any


@dataclass
class PendingConfirmation:
    confirmation_token: str
    tool_name: str
    tool_args: dict[str, Any]
    preview: Any = None


@dataclass
class SessionState:
    sid: str
    messages: list[dict[str, Any]] = field(default_factory=list)
    context: dict[str, Any] = field(default_factory=dict)
    pending_confirmation: PendingConfirmation | None = None
    customer_uid: str | None = None


class InMemorySessionStore:
    """Process-local session index keyed by conversation id."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._sessions: dict[str, SessionState] = {}

    def create(self, sid: str | None = None) -> SessionState:
        key = sid or uuid.uuid4().hex
        with self._lock:
            state = SessionState(sid=key)
            self._sessions[key] = state
            return state

    def get(self, sid: str) -> SessionState | None:
        with self._lock:
            return self._sessions.get(sid)

    def get_or_create(self, sid: str | None = None) -> SessionState:
        if sid:
            existing = self.get(sid)
            if existing is not None:
                return existing
            return self.create(sid)
        return self.create()

    def save(self, state: SessionState) -> None:
        with self._lock:
            self._sessions[state.sid] = state
