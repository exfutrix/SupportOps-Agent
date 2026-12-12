"""Unified structured tool response helpers."""

from __future__ import annotations

from typing import Any


def tool_ok(
    data: Any = None,
    *,
    requires_confirmation: bool = False,
    preview: Any = None,
) -> dict[str, Any]:
    return {
        "ok": True,
        "data": data,
        "requires_confirmation": requires_confirmation,
        "preview": preview,
        "error": None,
    }


def tool_err(message: str, *, data: Any = None) -> dict[str, Any]:
    return {
        "ok": False,
        "data": data,
        "requires_confirmation": False,
        "preview": None,
        "error": message,
    }
