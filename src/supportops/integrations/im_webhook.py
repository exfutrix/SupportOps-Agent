"""Feishu / WeCom group webhook notifications (fail-open, never block business)."""

from __future__ import annotations

import logging
import os
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import httpx

from supportops.config import load_env

logger = logging.getLogger(__name__)

_DEFAULT_TIMEOUT_S = 5.0


def redact_webhook_url(url: str) -> str:
    """Mask webhook token path segment so logs never leak the full URL secret."""
    if not url:
        return ""
    parts = urlsplit(url)
    path = parts.path or ""
    segs = [s for s in path.split("/") if s]
    if segs:
        segs[-1] = "***"
        path = "/" + "/".join(segs)
    elif parts.query:
        # token only in query — drop query entirely
        return urlunsplit((parts.scheme, parts.netloc, path, "REDACTED", ""))
    return urlunsplit((parts.scheme, parts.netloc, path, "", ""))


def _provider_and_url(
    provider: str | None = None,
    url: str | None = None,
) -> tuple[str, str]:
    load_env()
    prov = (provider or os.environ.get("IM_WEBHOOK_PROVIDER") or "disabled").strip().lower()
    hook = url if url is not None else (os.environ.get("IM_WEBHOOK_URL") or "").strip()
    return prov, hook


def _token_hint(token: str | None) -> str:
    if not token:
        return ""
    if len(token) <= 8:
        return token[:2] + "…"
    return token[:8] + "…"


def build_payload(provider: str, event: dict[str, Any]) -> dict[str, Any]:
    """Format a provider-specific webhook body from a normalized event dict."""
    title = str(event.get("title") or "SupportOps 通知")
    body = str(event.get("body") or "")
    fields = dict(event.get("fields") or {})
    lines = [f"**{title}**", body] if body else [f"**{title}**"]
    for key, val in fields.items():
        if val is None or val == "":
            continue
        lines.append(f"- {key}: {val}")
    md = "\n".join(lines)

    if provider == "feishu":
        return {
            "msg_type": "interactive",
            "card": {
                "header": {
                    "title": {"tag": "plain_text", "content": title},
                    "template": "blue",
                },
                "elements": [
                    {
                        "tag": "div",
                        "text": {"tag": "lark_md", "content": md},
                    }
                ],
            },
        }
    if provider == "wecom":
        return {
            "msgtype": "markdown",
            "markdown": {"content": md},
        }
    raise ValueError(f"unsupported IM provider: {provider}")


def notify_im(
    event_type: str,
    event: dict[str, Any],
    *,
    provider: str | None = None,
    url: str | None = None,
    dry_run: bool = False,
    timeout: float = _DEFAULT_TIMEOUT_S,
) -> bool:
    """Send an IM notification. Returns False on skip/failure; never raises."""
    try:
        prov, hook = _provider_and_url(provider, url)
        if prov in {"", "disabled", "off", "none"}:
            return False
        if prov not in {"feishu", "wecom"}:
            logger.warning("im_webhook unknown provider=%s; skip", prov)
            return False
        if not hook and not dry_run:
            logger.warning("im_webhook provider=%s but IM_WEBHOOK_URL empty; skip", prov)
            return False

        # Enrich event with type for callers that only pass fields.
        enriched = dict(event)
        enriched.setdefault("fields", {})
        if isinstance(enriched["fields"], dict):
            enriched["fields"] = dict(enriched["fields"])
            enriched["fields"].setdefault("event_type", event_type)

        payload = build_payload(prov, enriched)
        if dry_run:
            logger.info(
                "im_webhook dry_run provider=%s event=%s payload_keys=%s",
                prov,
                event_type,
                sorted(payload.keys()),
            )
            return True

        with httpx.Client(timeout=timeout) as client:
            resp = client.post(hook, json=payload)
            resp.raise_for_status()
        return True
    except Exception as exc:  # noqa: BLE001 — fail-open
        safe_url = redact_webhook_url(
            url if url is not None else (os.environ.get("IM_WEBHOOK_URL") or "")
        )
        logger.warning(
            "im_webhook degraded event=%s url=%s err=%s",
            event_type,
            safe_url,
            type(exc).__name__,
        )
        return False


def notify_pending_confirmation(
    *,
    sid: str,
    tool_name: str,
    confirmation_token: str | None,
    preview: Any = None,
    customer_uid: str | None = None,
) -> bool:
    body = "写操作进入待确认，请在 /ui 核对后批准或取消。"
    return notify_im(
        "pending_confirmation",
        {
            "title": "待人工审批",
            "body": body,
            "fields": {
                "sid": sid,
                "tool_name": tool_name,
                "token_hint": _token_hint(confirmation_token),
                "customer_uid": customer_uid or "",
                "preview": str(preview)[:500] if preview is not None else "",
                "guide": "打开 /ui → 粘贴确认令牌 → 批准执行 / 取消",
            },
        },
    )


def notify_confirm_result(
    *,
    sid: str,
    tool_name: str,
    approved: bool,
    ok: bool,
    customer_uid: str | None = None,
    detail: str | None = None,
) -> bool:
    action = "已批准执行" if approved else "已取消"
    status = "成功" if ok else "失败"
    return notify_im(
        "confirm_result",
        {
            "title": f"确认回执 · {action}",
            "body": f"{tool_name} {action}（{status}）",
            "fields": {
                "sid": sid,
                "tool_name": tool_name,
                "approved": approved,
                "ok": ok,
                "customer_uid": customer_uid or "",
                "detail": detail or "",
            },
        },
    )


def notify_handoff(
    *,
    sid: str,
    reason: str,
    customer_uid: str | None = None,
    context_summary: str | None = None,
) -> bool:
    return notify_im(
        "handoff",
        {
            "title": "转人工告警",
            "body": reason,
            "fields": {
                "sid": sid,
                "customer_uid": customer_uid or "",
                "reason": reason,
                "context": (context_summary or "")[:500],
            },
        },
    )
