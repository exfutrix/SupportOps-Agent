"""Environment loading helpers (never log secret values)."""

from __future__ import annotations

import os
from pathlib import Path

_LOADED = False


def load_env(*, override: bool = False) -> Path | None:
    """Load project `.env` into process env once.

    Search order:
    1. ``$PWD/.env``
    2. repo root inferred from this file (``src/supportops/config.py`` → parents[2])
    """
    global _LOADED
    if _LOADED and not override:
        return None

    try:
        from dotenv import load_dotenv
    except ImportError:  # pragma: no cover - dependency declared in pyproject
        _LOADED = True
        return None

    candidates = [
        Path.cwd() / ".env",
        Path(__file__).resolve().parents[2] / ".env",
    ]
    chosen: Path | None = None
    for path in candidates:
        if path.is_file():
            load_dotenv(path, override=override)
            chosen = path
            break

    _LOADED = True
    return chosen


def llm_settings() -> dict[str, str]:
    """Return non-secret LLM settings snapshot for diagnostics."""
    load_env()
    base = (os.environ.get("LLM_BASE_URL") or "").rstrip("/")
    key = os.environ.get("LLM_API_KEY") or ""
    model = os.environ.get("LLM_MODEL") or "deepseek-chat"
    return {
        "base_url": base,
        "base_url_set": str(bool(base)),
        "api_key_set": str(bool(key)),
        "model": model,
        "looks_like_placeholder": str(
            ("example.com" in base.lower())
            or key in {"", "replace-me"}
            or base.endswith("api.example.com/v1")
        ),
    }


def assert_live_llm_configured() -> None:
    """Fail fast for live eval when .env still has placeholders / missing values."""
    load_env()
    base = (os.environ.get("LLM_BASE_URL") or "").rstrip("/")
    key = os.environ.get("LLM_API_KEY") or ""
    if not base:
        raise RuntimeError(
            "LLM_BASE_URL is not configured; copy .env.example to .env and set a real endpoint"
        )
    if not key or key == "replace-me":
        raise RuntimeError(
            "LLM_API_KEY is not configured (still missing or placeholder replace-me)"
        )
    if "example.com" in base.lower():
        raise RuntimeError(
            "LLM_BASE_URL still points at api.example.com placeholder; "
            "set your real OpenAI-compatible base (e.g. https://api.deepseek.com/v1)"
        )
