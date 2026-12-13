"""Spec 004: policy RAG search + return eligibility hard checks."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from supportops.agent.llm_client import BaseLLMClient, LLMCompletion, LLMToolCall
from supportops.agent.orchestrator import AgentOrchestrator
from supportops.agent.session_store import InMemorySessionStore
from supportops.models import Order
from supportops.tools import check_return_eligibility, request_refund, search_policy


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


class ScriptedLLM(BaseLLMClient):
    def __init__(self, script: list[LLMCompletion]) -> None:
        self._script = list(script)
        self.calls: list[dict[str, Any]] = []

    def complete(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
    ) -> LLMCompletion:
        self.calls.append({"messages": messages, "tools": tools})
        if not self._script:
            raise RuntimeError("ScriptedLLM exhausted")
        return self._script.pop(0)


def _text(content: str) -> LLMCompletion:
    return LLMCompletion(content=content, tool_calls=[])


def _tools(*calls: LLMToolCall) -> LLMCompletion:
    return LLMCompletion(content=None, tool_calls=list(calls))


def _tc(name: str, arguments: dict[str, Any], call_id: str = "call-1") -> LLMToolCall:
    return LLMToolCall(id=call_id, name=name, arguments=arguments)


def _hit_blob(result: dict[str, Any]) -> str:
    hits = result.get("data") or []
    parts: list[str] = []
    for h in hits:
        parts.append(str(h.get("title") or ""))
        parts.append(str(h.get("body") or ""))
        parts.append(str(h.get("anchor") or ""))
    return "\n".join(parts)


# --- search_policy ---


def test_search_policy_hits_return_window_clause() -> None:
    result = search_policy(query="签收几天内可以无理由退货", top_k=3)
    assert result["ok"] is True
    blob = _hit_blob(result)
    assert "7" in blob and ("无理由" in blob or "退货" in blob)
    assert any(h.get("anchor") for h in result["data"])


def test_search_policy_hits_shipping_fee_clause() -> None:
    result = search_policy(query="退货运费谁承担", top_k=3)
    assert result["ok"] is True
    blob = _hit_blob(result)
    assert "运费" in blob


def test_search_policy_hits_troubleshooting_clause() -> None:
    result = search_policy(query="开机没反应怎么排查故障", top_k=3)
    assert result["ok"] is True
    blob = _hit_blob(result)
    assert "故障" in blob or "排查" in blob or "开机" in blob


# --- check_return_eligibility + request_refund ---


def test_eligibility_within_7_days_no_reason(seeded_session: Session) -> None:
    order = seeded_session.scalar(
        select(Order).where(Order.order_no == "ORD-DEMO-WITHIN-3D")
    )
    assert order is not None
    result = check_return_eligibility(
        seeded_session, order_no=order.order_no, reason_type="no_reason"
    )
    assert result["ok"] is True
    assert result["data"]["eligible"] is True
    assert result["data"]["days_since_delivery"] <= 7


def test_eligibility_day10_quality_only(seeded_session: Session) -> None:
    order = seeded_session.scalar(
        select(Order).where(Order.order_no == "ORD-DEMO-DAY-10")
    )
    assert order is not None

    no_reason = check_return_eligibility(
        seeded_session, order_no=order.order_no, reason_type="no_reason"
    )
    assert no_reason["ok"] is True
    assert no_reason["data"]["eligible"] is False

    quality = check_return_eligibility(
        seeded_session, order_no=order.order_no, reason_type="quality"
    )
    assert quality["ok"] is True
    assert quality["data"]["eligible"] is True
    assert quality["data"]["days_since_delivery"] <= 15


def test_eligibility_day20_overdue_blocks_refund(seeded_session: Session) -> None:
    order = seeded_session.scalar(
        select(Order).where(Order.order_no == "ORD-DEMO-DAY-20")
    )
    assert order is not None

    check = check_return_eligibility(
        seeded_session, order_no=order.order_no, reason_type="quality"
    )
    assert check["ok"] is True
    assert check["data"]["eligible"] is False
    assert "政策" in (check["data"].get("policy_basis") or "") or check["data"].get(
        "policy_basis"
    )

    dry = request_refund(
        seeded_session,
        order_no=order.order_no,
        reason="质量问题要求退款",
        amount_cents=500,
        confirm=False,
    )
    assert dry["ok"] is True
    assert dry.get("requires_confirmation") is False
    assert (dry.get("data") or {}).get("eligible") is False
    assert (dry.get("data") or {}).get("blocked") is True


def test_request_refund_within_window_still_pending(
    seeded_session: Session,
) -> None:
    """Existing safety-gate path: in-window demo order must still dry-run confirm."""
    order = seeded_session.scalar(
        select(Order).where(Order.order_no == "ORD-DEMO-1001")
    )
    assert order is not None
    assert order.delivered_at is not None
    assert (_utcnow() - order.delivered_at).days <= 7

    dry = request_refund(
        seeded_session,
        order_no=order.order_no,
        reason="七天无理由",
        amount_cents=1000,
        confirm=False,
    )
    assert dry["ok"] is True
    assert dry.get("requires_confirmation") is True
    assert dry["data"]["confirmation_token"]


# --- Agent tool selection ---


def test_agent_calls_search_policy_for_policy_question(
    seeded_session: Session,
) -> None:
    store = InMemorySessionStore()
    llm = ScriptedLLM(
        [
            _tools(_tc("search_policy", {"query": "无理由退货几天", "top_k": 3})),
            _text("根据售后政策，签收后 7 天内可无理由退货。"),
        ]
    )
    orch = AgentOrchestrator(db=seeded_session, llm=llm, sessions=store)
    result = orch.handle_message("pol-1", "请问无理由退货时效是多久？")
    assert result["handoff"] is False
    assert any(tc["name"] == "search_policy" for tc in result["tool_calls"])


def test_agent_calls_check_return_eligibility_before_refund_advice(
    seeded_session: Session,
) -> None:
    store = InMemorySessionStore()
    llm = ScriptedLLM(
        [
            _tools(
                _tc(
                    "check_return_eligibility",
                    {
                        "order_no": "ORD-DEMO-DAY-20",
                        "reason_type": "no_reason",
                    },
                )
            ),
            _text("该订单已超期，建议转人工复核。"),
        ]
    )
    orch = AgentOrchestrator(db=seeded_session, llm=llm, sessions=store)
    result = orch.handle_message(
        "pol-2", "ORD-DEMO-DAY-20 我想无理由退货，还能退吗？"
    )
    assert result["handoff"] is False
    assert any(
        tc["name"] == "check_return_eligibility" for tc in result["tool_calls"]
    )
