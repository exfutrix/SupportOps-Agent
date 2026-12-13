"""Read-only agent tools — execute immediately, no confirmation gate."""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from supportops.models import Order, Ticket
from supportops.policy.eligibility import evaluate_return_eligibility
from supportops.policy.retrieve import search_policy_sections
from supportops.tools.response import tool_err, tool_ok
from supportops.tools.schemas import (
    CheckReturnEligibilityIn,
    GetOrderByNoIn,
    GetTicketDetailIn,
    ListCustomerTicketsIn,
    SearchPolicyIn,
)


def _order_dict(order: Order) -> dict[str, Any]:
    return {
        "id": order.id,
        "order_no": order.order_no,
        "customer_id": order.customer_id,
        "amount_cents": order.amount_cents,
        "currency": order.currency,
        "status": order.status,
        "created_at": order.created_at.isoformat(sep=" ", timespec="seconds")
        if order.created_at
        else None,
        "delivered_at": order.delivered_at.isoformat(sep=" ", timespec="seconds")
        if order.delivered_at
        else None,
    }


def _ticket_dict(ticket: Ticket) -> dict[str, Any]:
    return {
        "id": ticket.id,
        "ticket_no": ticket.ticket_no,
        "customer_id": ticket.customer_id,
        "order_id": ticket.order_id,
        "status": ticket.status,
        "subject": ticket.subject,
        "description": ticket.description,
        "idempotency_key": ticket.idempotency_key,
        "priority": ticket.priority,
    }


def get_order_by_no(session: Session, *, order_no: str) -> dict[str, Any]:
    params = GetOrderByNoIn(order_no=order_no)
    order = session.scalar(select(Order).where(Order.order_no == params.order_no))
    if order is None:
        return tool_err(f"Order not found: {params.order_no}")
    return tool_ok(_order_dict(order))


def list_customer_tickets(session: Session, *, customer_id: int) -> dict[str, Any]:
    params = ListCustomerTicketsIn(customer_id=customer_id)
    tickets = session.scalars(
        select(Ticket)
        .where(Ticket.customer_id == params.customer_id)
        .order_by(Ticket.id.desc())
    ).all()
    return tool_ok([_ticket_dict(t) for t in tickets])


def get_ticket_detail(session: Session, *, ticket_id: int) -> dict[str, Any]:
    params = GetTicketDetailIn(ticket_id=ticket_id)
    ticket = session.get(Ticket, params.ticket_id)
    if ticket is None:
        return tool_err(f"Ticket not found: {params.ticket_id}")
    return tool_ok(_ticket_dict(ticket))


def search_policy(*, query: str, top_k: int = 3) -> dict[str, Any]:
    """Retrieve after-sales / product-manual clauses (no DB)."""
    params = SearchPolicyIn(query=query, top_k=top_k)
    hits = search_policy_sections(params.query, top_k=params.top_k)
    return tool_ok(hits)


def check_return_eligibility(
    session: Session, *, order_no: str, reason_type: str
) -> dict[str, Any]:
    params = CheckReturnEligibilityIn(order_no=order_no, reason_type=reason_type)
    order = session.scalar(select(Order).where(Order.order_no == params.order_no))
    if order is None:
        return tool_err(f"Order not found: {params.order_no}")
    decision = evaluate_return_eligibility(order, params.reason_type)
    return tool_ok(decision)
