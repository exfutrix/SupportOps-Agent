"""Bounded tool-calling agent with slot-fill, confirm pause, and handoff."""

from __future__ import annotations

import json
from typing import Any

from pydantic import ValidationError
from sqlalchemy.orm import Session

from supportops.agent.llm_client import BaseLLMClient, LLMToolCall
from supportops.agent.session_store import (
    InMemorySessionStore,
    PendingConfirmation,
    SessionState,
)
from supportops.agent.tool_registry import (
    HANDOFF_TOOL,
    SYSTEM_PROMPT,
    WRITE_TOOL_NAMES,
    openai_tool_schemas,
)
from supportops.integrations.im_webhook import (
    notify_confirm_result,
    notify_handoff,
    notify_pending_confirmation,
)
from supportops.models import AuditLog
from supportops.tools import (
    check_return_eligibility,
    create_ticket,
    escalate_ticket,
    get_order_by_no,
    get_ticket_detail,
    list_customer_tickets,
    request_refund,
    search_policy,
)
from supportops.tools.confirmation import TOKEN_STORE
from supportops.tools.schemas import (
    CheckReturnEligibilityIn,
    CreateTicketIn,
    EscalateTicketIn,
    GetOrderByNoIn,
    GetTicketDetailIn,
    ListCustomerTicketsIn,
    RequestRefundIn,
    SearchPolicyIn,
)

# Re-export for tests
__all__ = ["AgentOrchestrator", "WRITE_TOOL_NAMES"]

_MAX_ILLEGAL_STREAK = 2


def _audit_handoff(db: Session, sid: str, reason: str, summary: str) -> None:
    log = AuditLog(
        action="agent.handoff",
        entity_type="session",
        entity_id=sid[:64],
        detail=json.dumps(
            {"reason": reason, "summary": summary},
            ensure_ascii=False,
        ),
        actor="agent",
    )
    db.add(log)
    db.flush()


def _sanitize_write_args(arguments: dict[str, Any]) -> dict[str, Any]:
    """Force dry-run: always confirm=False and strip confirmation_token."""
    cleaned = dict(arguments)
    cleaned.pop("confirmation_token", None)
    cleaned["confirm"] = False
    return cleaned


class AgentOrchestrator:
    def __init__(
        self,
        *,
        db: Session,
        llm: BaseLLMClient,
        sessions: InMemorySessionStore,
        max_steps: int = 5,
    ) -> None:
        self.db = db
        self.llm = llm
        self.sessions = sessions
        self.max_steps = max_steps
        self._tools = openai_tool_schemas()

    def handle_message(
        self,
        sid: str,
        message: str,
        customer_uid: str | None = None,
    ) -> dict[str, Any]:
        state = self.sessions.get_or_create(sid)
        if customer_uid:
            state.customer_uid = customer_uid
            state.context["customer_uid"] = customer_uid

        state.messages.append({"role": "user", "content": message})
        self.sessions.save(state)

        executed: list[dict[str, Any]] = []
        illegal_streak = 0

        try:
            return self._run_loop(state, executed, illegal_streak)
        except Exception as exc:  # noqa: BLE001 — degrade to handoff, never 500
            reason = f"LLM error: {exc}"
            return self._finish_handoff(state, reason, executed)

    def confirm(
        self,
        sid: str,
        confirmation_token: str,
        *,
        approve: bool,
    ) -> dict[str, Any]:
        state = self.sessions.get(sid)
        if state is None:
            return {
                "ok": False,
                "error": "unknown session",
                "pending_confirmation": None,
                "reply": None,
                "handoff": False,
                "handoff_reason": None,
                "tool_calls": [],
                "session_id": sid,
            }

        pending = state.pending_confirmation
        if pending is None:
            return {
                "ok": False,
                "error": "no pending confirmation for this session",
                "pending_confirmation": None,
                "reply": "当前没有待确认的操作。",
                "handoff": False,
                "handoff_reason": None,
                "tool_calls": [],
                "session_id": sid,
            }

        if pending.confirmation_token != confirmation_token:
            return {
                "ok": False,
                "error": "confirmation_token does not belong to this session",
                "pending_confirmation": self._pending_public(pending),
                "reply": "确认令牌与当前会话不匹配。",
                "handoff": False,
                "handoff_reason": None,
                "tool_calls": [],
                "session_id": sid,
            }

        if not approve:
            TOKEN_STORE.revoke(confirmation_token)
            state.pending_confirmation = None
            self.sessions.save(state)
            notify_confirm_result(
                sid=sid,
                tool_name=pending.tool_name,
                approved=False,
                ok=True,
                customer_uid=state.customer_uid,
                detail="cancelled",
            )
            return {
                "ok": True,
                "error": None,
                "pending_confirmation": None,
                "reply": "已取消操作，确认令牌已作废。",
                "handoff": False,
                "handoff_reason": None,
                "tool_calls": [],
                "session_id": sid,
                "data": {"cancelled": True},
            }

        # Approve: execute write with confirm=True + bound token (API-only path).
        result = self._execute_write_confirmed(
            pending.tool_name,
            pending.tool_args,
            confirmation_token,
        )
        if result.get("ok"):
            state.pending_confirmation = None
            state.messages.append(
                {
                    "role": "assistant",
                    "content": f"已确认执行 {pending.tool_name}。",
                }
            )
            self.sessions.save(state)
            self.db.commit()
            notify_confirm_result(
                sid=sid,
                tool_name=pending.tool_name,
                approved=True,
                ok=True,
                customer_uid=state.customer_uid,
                detail="committed",
            )
            return {
                "ok": True,
                "error": None,
                "pending_confirmation": None,
                "reply": f"操作已确认并落库：{pending.tool_name}",
                "handoff": False,
                "handoff_reason": None,
                "tool_calls": [
                    {"name": pending.tool_name, "arguments": pending.tool_args}
                ],
                "session_id": sid,
                "data": result.get("data"),
            }

        notify_confirm_result(
            sid=sid,
            tool_name=pending.tool_name,
            approved=True,
            ok=False,
            customer_uid=state.customer_uid,
            detail=str(result.get("error") or "confirm execution failed"),
        )
        return {
            "ok": False,
            "error": result.get("error") or "confirm execution failed",
            "pending_confirmation": self._pending_public(pending),
            "reply": result.get("error") or "确认执行失败。",
            "handoff": False,
            "handoff_reason": None,
            "tool_calls": [],
            "session_id": sid,
        }

    def _run_loop(
        self,
        state: SessionState,
        executed: list[dict[str, Any]],
        illegal_streak: int,
    ) -> dict[str, Any]:
        for step in range(self.max_steps):
            messages = self._llm_messages(state)
            completion = self.llm.complete(messages, tools=self._tools)

            if completion.tool_calls:
                # Record assistant tool-call message for multi-turn fidelity.
                state.messages.append(
                    {
                        "role": "assistant",
                        "content": completion.content,
                        "tool_calls": [
                            {
                                "id": tc.id,
                                "type": "function",
                                "function": {
                                    "name": tc.name,
                                    "arguments": json.dumps(
                                        tc.arguments, ensure_ascii=False
                                    ),
                                },
                            }
                            for tc in completion.tool_calls
                        ],
                    }
                )

                for tc in completion.tool_calls:
                    outcome = self._dispatch_tool(state, tc)
                    executed.append(
                        {
                            "name": tc.name,
                            "arguments": tc.arguments,
                            "result_ok": outcome.get("ok", True),
                        }
                    )

                    if outcome.get("handoff"):
                        return self._finish_handoff(
                            state,
                            outcome.get("reason") or "handoff requested",
                            executed,
                        )

                    if outcome.get("illegal"):
                        illegal_streak += 1
                        state.messages.append(
                            {
                                "role": "tool",
                                "tool_call_id": tc.id,
                                "content": json.dumps(
                                    {"ok": False, "error": outcome.get("error")},
                                    ensure_ascii=False,
                                ),
                            }
                        )
                        if illegal_streak >= _MAX_ILLEGAL_STREAK:
                            return self._finish_handoff(
                                state,
                                "consecutive illegal tool arguments",
                                executed,
                            )
                        continue

                    illegal_streak = 0

                    if outcome.get("pending"):
                        pending: PendingConfirmation = outcome["pending"]
                        state.pending_confirmation = pending
                        reply = (
                            completion.content
                            or "该操作需要您确认后才会生效，请核对预览信息。"
                        )
                        state.messages.append(
                            {"role": "assistant", "content": reply}
                        )
                        self.sessions.save(state)
                        notify_pending_confirmation(
                            sid=state.sid,
                            tool_name=pending.tool_name,
                            confirmation_token=pending.confirmation_token,
                            preview=pending.preview,
                            customer_uid=state.customer_uid,
                        )
                        return {
                            "session_id": state.sid,
                            "reply": reply,
                            "tool_calls": executed,
                            "pending_confirmation": self._pending_public(pending),
                            "handoff": False,
                            "handoff_reason": None,
                        }

                    # Normal tool result fed back to LLM
                    state.messages.append(
                        {
                            "role": "tool",
                            "tool_call_id": tc.id,
                            "content": json.dumps(
                                outcome.get("tool_result"),
                                ensure_ascii=False,
                                default=str,
                            ),
                        }
                    )

                self.sessions.save(state)
                continue

            # Plain text reply — done
            reply = completion.content or ""
            state.messages.append({"role": "assistant", "content": reply})
            self.sessions.save(state)
            return {
                "session_id": state.sid,
                "reply": reply,
                "tool_calls": executed,
                "pending_confirmation": self._pending_public(
                    state.pending_confirmation
                ),
                "handoff": False,
                "handoff_reason": None,
            }

        return self._finish_handoff(
            state,
            f"max_steps ({self.max_steps}) exceeded",
            executed,
        )

    def _dispatch_tool(
        self, state: SessionState, tc: LLMToolCall
    ) -> dict[str, Any]:
        name = tc.name
        args = dict(tc.arguments or {})

        if name == HANDOFF_TOOL:
            reason = str(args.get("reason") or "user requested handoff")
            return {"ok": True, "handoff": True, "reason": reason}

        if name in WRITE_TOOL_NAMES:
            return self._run_write_dry(name, args)

        if name == "get_order_by_no":
            return self._run_read_get_order(args)
        if name == "list_customer_tickets":
            return self._run_read_list_tickets(args)
        if name == "get_ticket_detail":
            return self._run_read_ticket_detail(args)
        if name == "search_policy":
            return self._run_read_search_policy(args)
        if name == "check_return_eligibility":
            return self._run_read_check_eligibility(args)

        return {
            "ok": False,
            "illegal": True,
            "error": f"unknown tool: {name}",
        }

    def _run_write_dry(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        safe_args = _sanitize_write_args(args)
        try:
            if name == "create_ticket":
                # Validate business fields (ignore confirm fields for schema check)
                CreateTicketIn(
                    customer_id=safe_args["customer_id"],
                    subject=safe_args["subject"],
                    description=safe_args.get("description"),
                    idempotency_key=safe_args["idempotency_key"],
                    order_id=safe_args.get("order_id"),
                    confirm=False,
                )
                result = create_ticket(
                    self.db,
                    customer_id=safe_args["customer_id"],
                    subject=safe_args["subject"],
                    description=safe_args.get("description"),
                    idempotency_key=safe_args["idempotency_key"],
                    order_id=safe_args.get("order_id"),
                    confirm=False,
                    confirmation_token=None,
                )
                bound_args = {
                    "customer_id": safe_args["customer_id"],
                    "subject": safe_args["subject"],
                    "description": safe_args.get("description"),
                    "idempotency_key": safe_args["idempotency_key"],
                    "order_id": safe_args.get("order_id"),
                }
            elif name == "escalate_ticket":
                EscalateTicketIn(
                    ticket_id=safe_args["ticket_id"],
                    reason=safe_args["reason"],
                    confirm=False,
                )
                result = escalate_ticket(
                    self.db,
                    ticket_id=safe_args["ticket_id"],
                    reason=safe_args["reason"],
                    confirm=False,
                    confirmation_token=None,
                )
                bound_args = {
                    "ticket_id": safe_args["ticket_id"],
                    "reason": safe_args["reason"],
                }
            elif name == "request_refund":
                RequestRefundIn(
                    order_no=safe_args["order_no"],
                    reason=safe_args["reason"],
                    amount_cents=safe_args["amount_cents"],
                    confirm=False,
                )
                result = request_refund(
                    self.db,
                    order_no=safe_args["order_no"],
                    reason=safe_args["reason"],
                    amount_cents=safe_args["amount_cents"],
                    confirm=False,
                    confirmation_token=None,
                )
                bound_args = {
                    "order_no": safe_args["order_no"],
                    "reason": safe_args["reason"],
                    "amount_cents": safe_args["amount_cents"],
                }
            else:
                return {"ok": False, "illegal": True, "error": f"unknown write tool: {name}"}
        except (ValidationError, KeyError, TypeError, ValueError) as exc:
            return {"ok": False, "illegal": True, "error": str(exc)}

        if not result.get("ok"):
            return {"ok": False, "illegal": True, "error": result.get("error")}

        if not result.get("requires_confirmation"):
            return {"ok": True, "tool_result": result}

        token = (result.get("data") or {}).get("confirmation_token")
        pending = PendingConfirmation(
            confirmation_token=token,
            tool_name=name,
            tool_args=bound_args,
            preview=result.get("preview"),
        )
        return {"ok": True, "pending": pending, "tool_result": result}

    def _execute_write_confirmed(
        self,
        name: str,
        args: dict[str, Any],
        confirmation_token: str,
    ) -> dict[str, Any]:
        if name == "create_ticket":
            return create_ticket(
                self.db,
                customer_id=args["customer_id"],
                subject=args["subject"],
                description=args.get("description"),
                idempotency_key=args["idempotency_key"],
                order_id=args.get("order_id"),
                confirm=True,
                confirmation_token=confirmation_token,
            )
        if name == "escalate_ticket":
            return escalate_ticket(
                self.db,
                ticket_id=args["ticket_id"],
                reason=args["reason"],
                confirm=True,
                confirmation_token=confirmation_token,
            )
        if name == "request_refund":
            return request_refund(
                self.db,
                order_no=args["order_no"],
                reason=args["reason"],
                amount_cents=args["amount_cents"],
                confirm=True,
                confirmation_token=confirmation_token,
            )
        return {"ok": False, "error": f"unknown write tool: {name}"}

    def _run_read_get_order(self, args: dict[str, Any]) -> dict[str, Any]:
        try:
            params = GetOrderByNoIn(order_no=args.get("order_no", ""))
        except ValidationError as exc:
            return {"ok": False, "illegal": True, "error": str(exc)}
        result = get_order_by_no(self.db, order_no=params.order_no)
        if not result.get("ok"):
            # Business not-found is a valid tool result, not illegal args.
            return {"ok": True, "tool_result": result}
        return {"ok": True, "tool_result": result}

    def _run_read_list_tickets(self, args: dict[str, Any]) -> dict[str, Any]:
        try:
            params = ListCustomerTicketsIn(customer_id=args.get("customer_id"))
        except (ValidationError, TypeError) as exc:
            return {"ok": False, "illegal": True, "error": str(exc)}
        result = list_customer_tickets(self.db, customer_id=params.customer_id)
        return {"ok": True, "tool_result": result}

    def _run_read_ticket_detail(self, args: dict[str, Any]) -> dict[str, Any]:
        try:
            params = GetTicketDetailIn(ticket_id=args.get("ticket_id"))
        except (ValidationError, TypeError) as exc:
            return {"ok": False, "illegal": True, "error": str(exc)}
        result = get_ticket_detail(self.db, ticket_id=params.ticket_id)
        return {"ok": True, "tool_result": result}

    def _run_read_search_policy(self, args: dict[str, Any]) -> dict[str, Any]:
        try:
            params = SearchPolicyIn(
                query=args.get("query", ""),
                top_k=args.get("top_k", 3),
            )
        except (ValidationError, TypeError) as exc:
            return {"ok": False, "illegal": True, "error": str(exc)}
        result = search_policy(query=params.query, top_k=params.top_k)
        return {"ok": True, "tool_result": result}

    def _run_read_check_eligibility(self, args: dict[str, Any]) -> dict[str, Any]:
        try:
            params = CheckReturnEligibilityIn(
                order_no=args.get("order_no", ""),
                reason_type=args.get("reason_type", ""),
            )
        except (ValidationError, TypeError) as exc:
            return {"ok": False, "illegal": True, "error": str(exc)}
        result = check_return_eligibility(
            self.db,
            order_no=params.order_no,
            reason_type=params.reason_type,
        )
        if not result.get("ok"):
            return {"ok": True, "tool_result": result}
        return {"ok": True, "tool_result": result}

    def _llm_messages(self, state: SessionState) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = [{"role": "system", "content": SYSTEM_PROMPT}]
        if state.customer_uid:
            out.append(
                {
                    "role": "system",
                    "content": f"customer_uid={state.customer_uid}",
                }
            )
        for msg in state.messages:
            out.append(msg)
        return out

    def _finish_handoff(
        self,
        state: SessionState,
        reason: str,
        executed: list[dict[str, Any]],
    ) -> dict[str, Any]:
        summary = self._context_summary(state)
        _audit_handoff(self.db, state.sid, reason, summary)
        self.db.commit()
        reply = f"已为您转接人工客服。原因：{reason}"
        state.messages.append({"role": "assistant", "content": reply})
        self.sessions.save(state)
        notify_handoff(
            sid=state.sid,
            reason=reason,
            customer_uid=state.customer_uid,
            context_summary=summary,
        )
        return {
            "session_id": state.sid,
            "reply": reply,
            "tool_calls": executed,
            "pending_confirmation": self._pending_public(state.pending_confirmation),
            "handoff": True,
            "handoff_reason": reason,
            "context_summary": summary,
        }

    @staticmethod
    def _context_summary(state: SessionState) -> str:
        recent = state.messages[-6:]
        parts = []
        for m in recent:
            role = m.get("role")
            content = m.get("content")
            if content:
                parts.append(f"{role}: {content}")
        return " | ".join(parts)[:1000]

    @staticmethod
    def _pending_public(
        pending: PendingConfirmation | None,
    ) -> dict[str, Any] | None:
        if pending is None:
            return None
        return {
            "confirmation_token": pending.confirmation_token,
            "tool_name": pending.tool_name,
            "preview": pending.preview,
        }
