"""Ticket status transition rules."""

from __future__ import annotations

from supportops.domain.exceptions import InvalidStateTransitionError

ALLOWED_TRANSITIONS: dict[str, frozenset[str]] = {
    "OPEN": frozenset({"IN_PROGRESS", "ESCALATED", "CLOSED"}),
    "IN_PROGRESS": frozenset({"ESCALATED", "CLOSED"}),
    "ESCALATED": frozenset({"IN_PROGRESS", "CLOSED"}),
    "CLOSED": frozenset(),
}


def assert_transition(current: str, target: str) -> None:
    allowed = ALLOWED_TRANSITIONS.get(current)
    if allowed is None:
        raise InvalidStateTransitionError(current, target)
    if target not in allowed:
        raise InvalidStateTransitionError(current, target)
