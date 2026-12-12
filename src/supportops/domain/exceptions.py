"""Domain exceptions."""

from __future__ import annotations


class SupportOpsError(Exception):
    """Base domain error."""


class InvalidStateTransitionError(SupportOpsError):
    """Raised when a ticket status transition is not allowed."""

    def __init__(self, current: str, target: str) -> None:
        self.current = current
        self.target = target
        super().__init__(f"Illegal ticket transition: {current} -> {target}")


class ConfirmationError(SupportOpsError):
    """Raised when confirmation token is missing, invalid, expired, or reused."""
