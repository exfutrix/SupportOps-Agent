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


def _is_local_ollama(base: str) -> bool:
    """True for local Ollama OpenAI-compatible endpoints (not example placeholders)."""
    lowered = base.lower()
    return ("127.0.0.1:11434" in lowered) or ("localhost:11434" in lowered)


def _looks_like_llm_placeholder(base: str, key: str) -> bool:
    """Detect example.com / replace-me placeholders; allow Ollama ``api_key=ollama``."""
    if "example.com" in base.lower() or base.endswith("api.example.com/v1"):
        return True
    if not key or key == "replace-me":
        return True
    # Explicit non-secret local Ollama sentinel is configured, not a missing key.
    if key == "ollama" and _is_local_ollama(base):
        return False
    return False


def app_host() -> str:
    """Bind address for the API process (default loopback).

    Containers / Cloudflare Tunnel demos should set ``APP_HOST=0.0.0.0``.
    """
    load_env()
    host = (os.environ.get("APP_HOST") or "").strip()
    return host or "127.0.0.1"


def demo_ui_auto_auth() -> bool:
    """When true, ``/ui`` may auto-fill the configured API key (demo only).

    Default is false. ``/api/v1/*`` always requires ``X-API-Key`` regardless.
    """
    load_env()
    raw = (os.environ.get("DEMO_UI_AUTO_AUTH") or "false").strip().lower()
    return raw in {"1", "true", "yes", "on"}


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
        "looks_like_placeholder": str(_looks_like_llm_placeholder(base, key)),
    }


def assert_live_llm_configured() -> None:
    """Fail fast for live eval when .env still has placeholders / missing values.

    Local Ollama (``http://127.0.0.1:11434/v1`` + ``LLM_API_KEY=ollama``) is allowed.
    """
    load_env()
    base = (os.environ.get("LLM_BASE_URL") or "").rstrip("/")
    key = os.environ.get("LLM_API_KEY") or ""
    if not base:
        raise RuntimeError(
            "LLM_BASE_URL is not configured; copy .env.example to .env and set a real endpoint"
        )
    if _is_local_ollama(base) and key == "ollama":
        return
    if not key or key == "replace-me":
        raise RuntimeError(
            "LLM_API_KEY is not configured (still missing or placeholder replace-me)"
        )
    if "example.com" in base.lower():
        raise RuntimeError(
            "LLM_BASE_URL still points at api.example.com placeholder; "
            "set your real OpenAI-compatible base (e.g. https://api.deepseek.com/v1) "
            "or local Ollama http://127.0.0.1:11434/v1"
        )
