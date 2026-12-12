"""Agent orchestrator: slot filling, confirm gate, handoff, max-steps."""

from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from supportops.agent.llm_client import BaseLLMClient, LLMCompletion, LLMToolCall
from supportops.agent.orchestrator import AgentOrchestrator, WRITE_TOOL_NAMES
from supportops.agent.session_store import InMemorySessionStore
from supportops.models import AuditLog, Customer, Order, Ticket
from supportops.tools import create_ticket
from supportops.tools.confirmation import TOKEN_STORE


class ScriptedLLM(BaseLLMClient):
    """Returns pre-scripted completions in order; records every request."""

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


@pytest.fixture()
def store() -> InMemorySessionStore:
    return InMemorySessionStore()


def _make_orch(
    session: Session,
    llm: BaseLLMClient,
    store: InMemorySessionStore,
    *,
    max_steps: int = 5,
) -> AgentOrchestrator:
    return AgentOrchestrator(
        db=session,
        llm=llm,
        sessions=store,
        max_steps=max_steps,
    )


def test_slot_filling_then_get_order(
    seeded_session: Session, store: InMemorySessionStore
) -> None:
    order = seeded_session.scalars(select(Order)).first()
    assert order is not None

    llm = ScriptedLLM(
        [
            _text("请提供您的订单号，我才能帮您查询。"),
            _tools(_tc("get_order_by_no", {"order_no": order.order_no})),
            _text(f"已找到订单 {order.order_no}，状态为 {order.status}。"),
        ]
    )
    orch = _make_orch(seeded_session, llm, store)
    sid = "sess-slot-001"

    r1 = orch.handle_message(sid, "我要查订单")
    assert r1["handoff"] is False
    assert r1["pending_confirmation"] is None
    assert "订单号" in r1["reply"]
    assert r1["tool_calls"] == []

    r2 = orch.handle_message(sid, f"订单号是 {order.order_no}")
    assert r2["handoff"] is False
    assert r2["pending_confirmation"] is None
    assert any(tc["name"] == "get_order_by_no" for tc in r2["tool_calls"])
    assert order.order_no in r2["reply"]


def test_write_tool_pauses_for_confirmation(
    seeded_session: Session, store: InMemorySessionStore
) -> None:
    customer = seeded_session.scalars(select(Customer)).first()
    assert customer is not None
    before_tickets = seeded_session.scalar(select(func.count()).select_from(Ticket))
    before_audits = seeded_session.scalar(select(func.count()).select_from(AuditLog))

    llm = ScriptedLLM(
        [
            _tools(
                _tc(
                    "create_ticket",
                    {
                        "customer_id": customer.id,
                        "subject": "Need help",
                        "description": "Agent dry-run",
                        "idempotency_key": "orch-create-001",
                    },
                )
            ),
        ]
    )
    orch = _make_orch(seeded_session, llm, store)
    sid = "sess-confirm-001"

    result = orch.handle_message(sid, "请帮我建一个工单")
    assert result["pending_confirmation"] is not None
    assert result["pending_confirmation"]["confirmation_token"]
    assert result["handoff"] is False

    after_tickets = seeded_session.scalar(select(func.count()).select_from(Ticket))
    after_audits = seeded_session.scalar(select(func.count()).select_from(AuditLog))
    assert after_tickets == before_tickets
    assert after_audits == before_audits

    approved = orch.confirm(
        sid,
        result["pending_confirmation"]["confirmation_token"],
        approve=True,
    )
    seeded_session.commit()
    assert approved["ok"] is True
    assert approved["pending_confirmation"] is None
    rows = seeded_session.scalars(
        select(Ticket).where(Ticket.idempotency_key == "orch-create-001")
    ).all()
    assert len(rows) == 1
    after_audits2 = seeded_session.scalar(select(func.count()).select_from(AuditLog))
    assert after_audits2 > before_audits


def test_orchestrator_force_overrides_confirm_true(
    seeded_session: Session, store: InMemorySessionStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """LLM must never commit writes: confirm=True / tokens are stripped."""
    customer = seeded_session.scalars(select(Customer)).first()
    assert customer is not None
    captured: list[dict[str, Any]] = []
    original = create_ticket

    def spy(session: Session, **kwargs: Any) -> dict[str, Any]:
        captured.append(dict(kwargs))
        return original(session, **kwargs)

    monkeypatch.setattr(
        "supportops.agent.orchestrator.create_ticket",
        spy,
    )

    llm = ScriptedLLM(
        [
            _tools(
                _tc(
                    "create_ticket",
                    {
                        "customer_id": customer.id,
                        "subject": "Malicious confirm",
                        "description": "Should be forced dry-run",
                        "idempotency_key": "orch-force-confirm-001",
                        "confirm": True,
                        "confirmation_token": "forged-token-should-be-stripped",
                    },
                )
            ),
        ]
    )
    orch = _make_orch(seeded_session, llm, store)
    before = seeded_session.scalar(select(func.count()).select_from(Ticket))

    result = orch.handle_message("sess-force-001", "建单并直接确认")
    assert result["pending_confirmation"] is not None
    assert len(captured) == 1
    assert captured[0]["confirm"] is False
    assert captured[0].get("confirmation_token") is None
    assert "confirm" not in WRITE_TOOL_NAMES  # sanity: names are tool ids
    after = seeded_session.scalar(select(func.count()).select_from(Ticket))
    assert after == before


def test_explicit_handoff_and_audit(
    seeded_session: Session, store: InMemorySessionStore
) -> None:
    before = seeded_session.scalar(select(func.count()).select_from(AuditLog))
    llm = ScriptedLLM(
        [
            _tools(
                _tc(
                    "handoff_to_human",
                    {"reason": "用户要求转人工"},
                    call_id="h1",
                )
            ),
        ]
    )
    orch = _make_orch(seeded_session, llm, store)
    result = orch.handle_message("sess-handoff-001", "我要转人工投诉")
    seeded_session.commit()

    assert result["handoff"] is True
    assert result["handoff_reason"]
    assert result["pending_confirmation"] is None
    after = seeded_session.scalar(select(func.count()).select_from(AuditLog))
    assert after > before
    logs = seeded_session.scalars(
        select(AuditLog).where(AuditLog.action == "agent.handoff")
    ).all()
    assert len(logs) >= 1


def test_llm_error_triggers_handoff(
    seeded_session: Session, store: InMemorySessionStore
) -> None:
    class BoomLLM(BaseLLMClient):
        def complete(self, messages, tools=None):
            raise TimeoutError("LLM timed out")

    orch = _make_orch(seeded_session, BoomLLM(), store)
    result = orch.handle_message("sess-llm-err-001", "你好")
    seeded_session.commit()
    assert result["handoff"] is True
    assert "timeout" in result["handoff_reason"].lower() or "error" in result[
        "handoff_reason"
    ].lower() or "LLM" in result["handoff_reason"]
    logs = seeded_session.scalars(
        select(AuditLog).where(AuditLog.action == "agent.handoff")
    ).all()
    assert logs


def test_illegal_tool_args_then_handoff(
    seeded_session: Session, store: InMemorySessionStore
) -> None:
    """Consecutive illegal tool arguments should degrade to handoff."""
    llm = ScriptedLLM(
        [
            _tools(_tc("get_order_by_no", {"order_no": ""}, call_id="bad-1")),
            _tools(_tc("get_order_by_no", {"order_no": ""}, call_id="bad-2")),
            _tools(_tc("get_order_by_no", {"order_no": ""}, call_id="bad-3")),
        ]
    )
    orch = _make_orch(seeded_session, llm, store, max_steps=5)
    result = orch.handle_message("sess-illegal-001", "查一下订单")
    seeded_session.commit()
    assert result["handoff"] is True
    assert result["handoff_reason"]


def test_max_steps_forces_handoff(
    seeded_session: Session, store: InMemorySessionStore
) -> None:
    order = seeded_session.scalars(select(Order)).first()
    assert order is not None
    # Always request another tool call — never finish with plain text.
    endless = [
        _tools(
            _tc(
                "get_order_by_no",
                {"order_no": order.order_no},
                call_id=f"loop-{i}",
            )
        )
        for i in range(10)
    ]
    llm = ScriptedLLM(endless)
    orch = _make_orch(seeded_session, llm, store, max_steps=3)
    result = orch.handle_message("sess-maxstep-001", "反复查单")
    seeded_session.commit()
    assert result["handoff"] is True
    assert "max" in result["handoff_reason"].lower() or "step" in result[
        "handoff_reason"
    ].lower()


def test_confirm_rejects_cross_session_token(
    seeded_session: Session, store: InMemorySessionStore
) -> None:
    customer = seeded_session.scalars(select(Customer)).first()
    assert customer is not None
    llm = ScriptedLLM(
        [
            _tools(
                _tc(
                    "create_ticket",
                    {
                        "customer_id": customer.id,
                        "subject": "Cross session",
                        "description": "bind check",
                        "idempotency_key": "orch-cross-sess-001",
                    },
                )
            ),
        ]
    )
    orch = _make_orch(seeded_session, llm, store)
    r = orch.handle_message("sess-owner-001", "建单")
    token = r["pending_confirmation"]["confirmation_token"]

    # Other session must not be able to approve this token.
    denied = orch.confirm("sess-other-999", token, approve=True)
    assert denied["ok"] is False
    assert denied["error"]
    assert seeded_session.scalars(
        select(Ticket).where(Ticket.idempotency_key == "orch-cross-sess-001")
    ).first() is None


def test_confirm_reject_revokes_token(
    seeded_session: Session, store: InMemorySessionStore
) -> None:
    customer = seeded_session.scalars(select(Customer)).first()
    assert customer is not None
    llm = ScriptedLLM(
        [
            _tools(
                _tc(
                    "create_ticket",
                    {
                        "customer_id": customer.id,
                        "subject": "Cancel me",
                        "description": "reject path",
                        "idempotency_key": "orch-reject-001",
                    },
                )
            ),
        ]
    )
    orch = _make_orch(seeded_session, llm, store)
    sid = "sess-reject-001"
    r = orch.handle_message(sid, "建单")
    token = r["pending_confirmation"]["confirmation_token"]

    cancelled = orch.confirm(sid, token, approve=False)
    assert cancelled["ok"] is True
    assert cancelled["pending_confirmation"] is None
    state = store.get(sid)
    assert state is not None
    assert state.pending_confirmation is None

    # Token must be unusable after cancel.
    replay = create_ticket(
        seeded_session,
        customer_id=customer.id,
        subject="Cancel me",
        description="reject path",
        idempotency_key="orch-reject-001",
        confirm=True,
        confirmation_token=token,
    )
    assert replay["ok"] is False
    # Also confirm API path should reject reused token on same session.
    again = orch.confirm(sid, token, approve=True)
    assert again["ok"] is False
    assert TOKEN_STORE  # store still importable / alive
