"""Read-only agent tools — execute immediately, no confirmation gate."""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from supportops.models import Order, Ticket
from supportops.tools.response import tool_err, tool_ok
from supportops.tools.schemas import (
    GetOrderByNoIn,
    GetTicketDetailIn,
    ListCustomerTicketsIn,
)


def _order_dict(order: Order) -> dict[str, Any]:
    return {
        "id": order.id,
        "order_no": order.order_no,
        "customer_id": order.customer_id,
        "amount_cents": order.amount_cents,
        "currency": order.currency,
        "status": order.status,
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
