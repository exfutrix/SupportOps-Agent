"""Deterministic return / refund window checks against order delivery time."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from supportops.models import Order

NO_REASON_DAYS = 7
QUALITY_DAYS = 15

_QUALITY_KEYWORDS = (
    "质量",
    "损坏",
    "故障",
    "瑕疵",
    "破损",
    "缺陷",
    "无法开机",
    "坏了",
)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def infer_reason_type(reason: str) -> str:
    text = reason or ""
    if any(k in text for k in _QUALITY_KEYWORDS):
        return "quality"
    return "no_reason"


def _delivery_anchor(order: Order) -> datetime:
    """Prefer delivered_at; fall back to created_at when签收时间缺失."""
    if order.delivered_at is not None:
        return order.delivered_at
    return order.created_at


def evaluate_return_eligibility(
    order: Order,
    reason_type: str,
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Return a structured eligibility decision (pure business logic)."""
    current = now or _utcnow()
    anchor = _delivery_anchor(order)
    days = max(0, (current - anchor).days)
    rtype = (reason_type or "no_reason").strip().lower()
    if rtype not in {"no_reason", "quality"}:
        rtype = "no_reason"

    if rtype == "no_reason":
        window = NO_REASON_DAYS
        eligible = days <= NO_REASON_DAYS
        policy_basis = (
            "售后政策：签收后 7 个自然日内可申请无理由退货；"
            f"当前已签收约 {days} 天。"
        )
    else:
        window = QUALITY_DAYS
        eligible = days <= QUALITY_DAYS
        policy_basis = (
            "售后政策：签收后 15 个自然日内质量问题可换货/复核退款；"
            f"当前已签收约 {days} 天。超过 7 天的无理由退货不适用。"
        )

    suggestion = None
    if not eligible:
        suggestion = "订单已超过可自助退换货时效，建议转人工复核。"

    return {
        "eligible": eligible,
        "order_no": order.order_no,
        "reason_type": rtype,
        "days_since_delivery": days,
        "window_days": window,
        "delivered_at": anchor.isoformat(sep=" ", timespec="seconds"),
        "policy_basis": policy_basis,
        "suggestion": suggestion,
    }
