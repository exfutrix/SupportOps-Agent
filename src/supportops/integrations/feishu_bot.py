"""Feishu Event 2.0 bot callback helpers (token, parse, reply, idempotency)."""

from __future__ import annotations

import json
import logging
import os
import re
import threading
from typing import Any

import httpx

from supportops.config import load_env

logger = logging.getLogger(__name__)

_DEFAULT_TIMEOUT_S = 8.0
_FEISHU_TOKEN_URL = (
    "https://open.feishu.cn/open-apis/auth/v3/tenant_access_token/internal"
)
_FEISHU_SEND_MSG_URL = "https://open.feishu.cn/open-apis/im/v1/messages"
_MENTION_RE = re.compile(r"@_user_\d+")
_WS_COLLAPSE_RE = re.compile(r"[ \t]+")

# Process-local idempotency for Feishu retries (demo / single-instance).
_seen_event_ids: set[str] = set()
_seen_lock = threading.Lock()
_MAX_SEEN = 4096


def reset_event_deduper() -> None:
    """Clear in-memory event_id set (tests only)."""
    with _seen_lock:
        _seen_event_ids.clear()


def register_event_id(event_id: str | None) -> bool:
    """Record ``event_id``; return True if first seen, False if duplicate.

    Empty / missing ids are treated as first-seen (no idempotency key).
    """
    if not event_id:
        return True
    with _seen_lock:
        if event_id in _seen_event_ids:
            return False
        if len(_seen_event_ids) >= _MAX_SEEN:
            # Drop an arbitrary half to bound memory (order not required).
            for i, key in enumerate(list(_seen_event_ids)):
                if i % 2 == 0:
                    _seen_event_ids.discard(key)
        _seen_event_ids.add(event_id)
        return True


def redact_secret(value: str | None) -> str:
    """Mask credentials for logs (never echo full secret)."""
    if not value:
        return ""
    if len(value) <= 8:
        return value[:2] + "…"
    return value[:4] + "…" + value[-2:]


def strip_mention_placeholders(text: str) -> str:
    """Remove Feishu ``@_user_N`` mention placeholders from message text."""
    return _MENTION_RE.sub("", text)


def normalize_inbound_text(text: str) -> str:
    """Strip mentions and collapse leftover whitespace."""
    cleaned = strip_mention_placeholders(text)
    cleaned = _WS_COLLAPSE_RE.sub(" ", cleaned).strip()
    return cleaned


def extract_text_from_content(content: str | None) -> str | None:
    """Parse Feishu ``message.content`` JSON and return the ``text`` field."""
    if not content:
        return None
    try:
        data = json.loads(content)
    except (json.JSONDecodeError, TypeError):
        return None
    if not isinstance(data, dict):
        return None
    text = data.get("text")
    if text is None:
        return None
    return str(text)


def extract_verification_token(payload: dict[str, Any]) -> str | None:
    """Prefer top-level ``token`` (url_verification); else Event 2.0 ``header.token``."""
    top = payload.get("token")
    if isinstance(top, str) and top:
        return top
    header = payload.get("header")
    if isinstance(header, dict):
        ht = header.get("token")
        if isinstance(ht, str) and ht:
            return ht
    return None


def verification_token_ok(payload: dict[str, Any]) -> bool:
    """Validate Feishu verification token when ``FEISHU_VERIFICATION_TOKEN`` is set.

    If the env token is empty, accept (local/dev without challenge secret).
    """
    load_env()
    expected = (os.environ.get("FEISHU_VERIFICATION_TOKEN") or "").strip()
    if not expected:
        return True
    got = extract_verification_token(payload)
    return bool(got) and got == expected


def is_url_verification(payload: dict[str, Any]) -> bool:
    if payload.get("type") == "url_verification":
        return True
    # Some consoles send challenge without type
    return "challenge" in payload and "event" not in payload


def parse_receive_v1(payload: dict[str, Any]) -> dict[str, Any] | None:
    """Parse ``im.message.receive_v1`` Event 2.0 body into a normalized dict.

    Returns None when the event should be ignored (wrong type, non-text,
    non-user sender, empty text after mention strip).
    """
    header = payload.get("header") if isinstance(payload.get("header"), dict) else {}
    event_type = header.get("event_type") or payload.get("type")
    if event_type != "im.message.receive_v1":
        return None

    event = payload.get("event")
    if not isinstance(event, dict):
        return None

    sender = event.get("sender") if isinstance(event.get("sender"), dict) else {}
    sender_type = str(sender.get("sender_type") or "").lower()
    if sender_type and sender_type != "user":
        return None

    sender_id = sender.get("sender_id") if isinstance(sender.get("sender_id"), dict) else {}
    open_id = str(sender_id.get("open_id") or "").strip()

    message = event.get("message") if isinstance(event.get("message"), dict) else {}
    message_type = str(message.get("message_type") or "")
    if message_type != "text":
        return None

    chat_id = str(message.get("chat_id") or "").strip()
    raw_text = extract_text_from_content(message.get("content"))
    if raw_text is None:
        return None
    text = normalize_inbound_text(raw_text)
    if not text:
        return None
    if not chat_id or not open_id:
        return None

    event_id = str(header.get("event_id") or "").strip() or None
    return {
        "event_id": event_id,
        "chat_id": chat_id,
        "open_id": open_id,
        "text": text,
        "message_id": str(message.get("message_id") or ""),
    }


def session_key(chat_id: str, open_id: str) -> str:
    """Build orchestrator sid as feishu:{chat_id}:{open_id}."""
    return f"feishu:{chat_id}:{open_id}"


def _app_credentials() -> tuple[str, str]:
    load_env()
    app_id = (os.environ.get("FEISHU_APP_ID") or "").strip()
    app_secret = (os.environ.get("FEISHU_APP_SECRET") or "").strip()
    return app_id, app_secret


def get_tenant_access_token(
    *,
    app_id: str | None = None,
    app_secret: str | None = None,
    timeout: float = _DEFAULT_TIMEOUT_S,
) -> str | None:
    """Fetch tenant_access_token; return None on missing creds / failure."""
    try:
        aid = app_id
        secret = app_secret
        if aid is None or secret is None:
            env_id, env_secret = _app_credentials()
            aid = aid if aid is not None else env_id
            secret = secret if secret is not None else env_secret
        if not aid or not secret:
            logger.warning(
                "feishu_bot skip tenant_token: missing credentials app_id_set=%s",
                bool(aid),
            )
            return None
        with httpx.Client(timeout=timeout) as client:
            resp = client.post(
                _FEISHU_TOKEN_URL,
                json={"app_id": aid, "app_secret": secret},
            )
            resp.raise_for_status()
            data = resp.json()
        if int(data.get("code", -1)) != 0:
            logger.warning(
                "feishu_bot tenant_token api code=%s msg=%s",
                data.get("code"),
                data.get("msg"),
            )
            return None
        token = data.get("tenant_access_token")
        return str(token) if token else None
    except Exception as exc:  # noqa: BLE001 — fail-open
        logger.warning(
            "feishu_bot tenant_token degraded err=%s",
            type(exc).__name__,
        )
        return None


def reply_text_to_chat(
    *,
    chat_id: str,
    text: str,
    timeout: float = _DEFAULT_TIMEOUT_S,
    access_token: str | None = None,
) -> bool:
    """Send a text message to a Feishu chat. Never raises; returns False on skip/fail."""
    try:
        if not chat_id or not text:
            return False
        token = access_token or get_tenant_access_token(timeout=timeout)
        if not token:
            logger.warning(
                "feishu_bot reply skip: no token chat=%s text_len=%s",
                chat_id[:12] + "…" if len(chat_id) > 12 else chat_id,
                len(text),
            )
            return False
        body = {
            "receive_id": chat_id,
            "msg_type": "text",
            "content": json.dumps({"text": text}, ensure_ascii=False),
        }
        headers = {"Authorization": f"Bearer {token}"}
        with httpx.Client(timeout=timeout) as client:
            resp = client.post(
                _FEISHU_SEND_MSG_URL,
                params={"receive_id_type": "chat_id"},
                json=body,
                headers=headers,
            )
            resp.raise_for_status()
            data = resp.json()
        if int(data.get("code", -1)) != 0:
            logger.warning(
                "feishu_bot reply api code=%s msg=%s",
                data.get("code"),
                data.get("msg"),
            )
            return False
        return True
    except Exception as exc:  # noqa: BLE001 — fail-open
        logger.warning(
            "feishu_bot reply degraded chat=%s err=%s token_hint=%s",
            chat_id[:12] + "…" if len(chat_id) > 12 else chat_id,
            type(exc).__name__,
            redact_secret(access_token),
        )
        return False
