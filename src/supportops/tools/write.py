"""High-risk write tools — dry-run by default, confirm with one-time token."""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from supportops.domain.exceptions import ConfirmationError, InvalidStateTransitionError
from supportops.domain.ticket_service import TicketService
from supportops.models import Order, Ticket
from supportops.policy.eligibility import (
    evaluate_return_eligibility,
    infer_reason_type,
)
from supportops.tools.confirmation import TOKEN_STORE
from supportops.tools.response import tool_err, tool_ok
from supportops.tools.schemas import CreateTicketIn, EscalateTicketIn, RequestRefundIn


TOOL_CREATE_TICKET = "create_ticket"
TOOL_ESCALATE_TICKET = "escalate_ticket"
TOOL_REQUEST_REFUND = "request_refund"


def _create_key_params(params: CreateTicketIn) -> dict[str, Any]:
    return {
        "customer_id": params.customer_id,
        "subject": params.subject,
        "description": params.description,
        "idempotency_key": params.idempotency_key,
        "order_id": params.order_id,
    }


def _escalate_key_params(params: EscalateTicketIn) -> dict[str, Any]:
    return {
        "ticket_id": params.ticket_id,
        "reason": params.reason,
    }


def _refund_key_params(params: RequestRefundIn) -> dict[str, Any]:
    return {
        "order_no": params.order_no,
        "reason": params.reason,
        "amount_cents": params.amount_cents,
    }


def create_ticket(
    session: Session,
    *,
    customer_id: int,
    subject: str,
    description: str | None = None,
    idempotency_key: str,
    order_id: int | None = None,
    confirm: bool = False,
    confirmation_token: str | None = None,
) -> dict[str, Any]:
    params = CreateTicketIn(
        customer_id=customer_id,
        subject=subject,
        description=description,
        idempotency_key=idempotency_key,
        order_id=order_id,
        confirm=confirm,
        confirmation_token=confirmation_token,
    )
    key_params = _create_key_params(params)

    if not params.confirm:
        token = TOKEN_STORE.issue(TOOL_CREATE_TICKET, key_params)
        preview = {
            "action": TOOL_CREATE_TICKET,
            "customer_id": params.customer_id,
            "subject": params.subject,
            "idempotency_key": params.idempotency_key,
            "order_id": params.order_id,
            "effect": "Would create a new OPEN ticket (or return existing on same key).",
        }
        return tool_ok(
            {"confirmation_token": token},
            requires_confirmation=True,
            preview=preview,
        )

    if not params.confirmation_token:
        return tool_err("confirmation_token required when confirm=True")

    try:
        TOKEN_STORE.consume(
            params.confirmation_token, TOOL_CREATE_TICKET, key_params
        )
    except ConfirmationError as exc:
        return tool_err(str(exc))

    svc = TicketService(session)
    ticket = svc.create_ticket(
        customer_id=params.customer_id,
        subject=params.subject,
        description=params.description,
        idempotency_key=params.idempotency_key,
        order_id=params.order_id,
    )
    return tool_ok(
        {
            "id": ticket.id,
            "ticket_no": ticket.ticket_no,
            "status": ticket.status,
            "idempotency_key": ticket.idempotency_key,
            "customer_id": ticket.customer_id,
            "order_id": ticket.order_id,
        }
    )


def escalate_ticket(
    session: Session,
    *,
    ticket_id: int,
    reason: str,
    confirm: bool = False,
    confirmation_token: str | None = None,
) -> dict[str, Any]:
    params = EscalateTicketIn(
        ticket_id=ticket_id,
        reason=reason,
        confirm=confirm,
        confirmation_token=confirmation_token,
    )
    key_params = _escalate_key_params(params)

    if not params.confirm:
        token = TOKEN_STORE.issue(TOOL_ESCALATE_TICKET, key_params)
        preview = {
            "action": TOOL_ESCALATE_TICKET,
            "ticket_id": params.ticket_id,
            "reason": params.reason,
            "effect": "Would transition ticket status to ESCALATED.",
        }
        return tool_ok(
            {"confirmation_token": token},
            requires_confirmation=True,
            preview=preview,
        )

    if not params.confirmation_token:
        return tool_err("confirmation_token required when confirm=True")

    try:
        TOKEN_STORE.consume(
            params.confirmation_token, TOOL_ESCALATE_TICKET, key_params
        )
    except ConfirmationError as exc:
        return tool_err(str(exc))

    ticket = session.get(Ticket, params.ticket_id)
    if ticket is None:
        return tool_err(f"Ticket not found: {params.ticket_id}")

    svc = TicketService(session)
    try:
        svc.transition(
            ticket,
            "ESCALATED",
            detail={"reason": params.reason},
        )
    except InvalidStateTransitionError as exc:
        return tool_err(str(exc))

    return tool_ok(
        {
            "id": ticket.id,
            "ticket_no": ticket.ticket_no,
            "status": ticket.status,
            "reason": params.reason,
        }
    )


def _refund_eligibility_block(
    session: Session, *, order_no: str, reason: str
) -> tuple[Order | None, dict[str, Any] | None]:
    """Load order and block overdue refunds with policy basis (both dry-run & confirm)."""
    order = session.scalar(select(Order).where(Order.order_no == order_no))
    if order is None:
        return None, tool_err(f"Order not found: {order_no}")
    decision = evaluate_return_eligibility(order, infer_reason_type(reason))
    if not decision["eligible"]:
        return order, tool_ok(
            {
                "eligible": False,
                "blocked": True,
                "order_no": order.order_no,
                "reason_type": decision["reason_type"],
                "days_since_delivery": decision["days_since_delivery"],
                "policy_basis": decision["policy_basis"],
                "suggestion": decision.get("suggestion")
                or "订单已超过可自助退换货时效，建议转人工复核。",
            }
        )
    return order, None


def request_refund(
    session: Session,
    *,
    order_no: str,
    reason: str,
    amount_cents: int,
    confirm: bool = False,
    confirmation_token: str | None = None,
) -> dict[str, Any]:
    params = RequestRefundIn(
        order_no=order_no,
        reason=reason,
        amount_cents=amount_cents,
        confirm=confirm,
        confirmation_token=confirmation_token,
    )
    key_params = _refund_key_params(params)

    order, blocked = _refund_eligibility_block(
        session, order_no=params.order_no, reason=params.reason
    )
    if blocked is not None:
        return blocked
    assert order is not None

    if not params.confirm:
        token = TOKEN_STORE.issue(TOOL_REQUEST_REFUND, key_params)
        preview = {
            "action": TOOL_REQUEST_REFUND,
            "order_no": params.order_no,
            "amount_cents": params.amount_cents,
            "reason": params.reason,
            "effect": "Would mark order as REFUND_REQUESTED and write audit log.",
            "eligible": True,
        }
        return tool_ok(
            {"confirmation_token": token, "eligible": True},
            requires_confirmation=True,
            preview=preview,
        )

    if not params.confirmation_token:
        return tool_err("confirmation_token required when confirm=True")

    try:
        TOKEN_STORE.consume(
            params.confirmation_token, TOOL_REQUEST_REFUND, key_params
        )
    except ConfirmationError as exc:
        return tool_err(str(exc))

    svc = TicketService(session)
    svc.request_refund(
        order_id=order.id,
        order_no=order.order_no,
        amount_cents=params.amount_cents,
        reason=params.reason,
    )
    return tool_ok(
        {
            "order_id": order.id,
            "order_no": order.order_no,
            "status": order.status,
            "amount_cents": params.amount_cents,
            "eligible": True,
        }
    )
