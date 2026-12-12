"""Ticket domain service: idempotent create, state machine, audit logging."""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from supportops.domain.state_machine import assert_transition
from supportops.models import AuditLog, Ticket


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


class TicketService:
    def __init__(self, session: Session) -> None:
        self.session = session

    def create_ticket(
        self,
        *,
        customer_id: int,
        subject: str,
        description: str | None = None,
        idempotency_key: str,
        order_id: int | None = None,
        priority: str = "NORMAL",
        actor: str = "agent",
    ) -> Ticket:
        existing = self.session.scalar(
            select(Ticket).where(Ticket.idempotency_key == idempotency_key)
        )
        if existing is not None:
            return existing

        ticket = Ticket(
            ticket_no=f"TKT-{uuid.uuid4().hex[:12].upper()}",
            customer_id=customer_id,
            order_id=order_id,
            status="OPEN",
            subject=subject,
            description=description,
            idempotency_key=idempotency_key,
            priority=priority,
        )
        self.session.add(ticket)
        self.session.flush()
        self._audit(
            action="ticket.create",
            entity_type="ticket",
            entity_id=str(ticket.id),
            detail={
                "ticket_no": ticket.ticket_no,
                "customer_id": customer_id,
                "order_id": order_id,
                "idempotency_key": idempotency_key,
            },
            actor=actor,
        )
        return ticket

    def transition(
        self,
        ticket: Ticket,
        target_status: str,
        *,
        actor: str = "agent",
        detail: dict[str, Any] | None = None,
    ) -> Ticket:
        assert_transition(ticket.status, target_status)
        previous = ticket.status
        ticket.status = target_status
        ticket.updated_at = _utcnow()
        self.session.flush()
        payload = {"from": previous, "to": target_status}
        if detail:
            payload.update(detail)
        self._audit(
            action="ticket.transition",
            entity_type="ticket",
            entity_id=str(ticket.id),
            detail=payload,
            actor=actor,
        )
        return ticket

    def request_refund(
        self,
        *,
        order_id: int,
        order_no: str,
        amount_cents: int,
        reason: str,
        actor: str = "agent",
    ) -> AuditLog:
        """Record a refund request as an audited write (order status update)."""
        from supportops.models import Order

        order = self.session.get(Order, order_id)
        if order is None:
            raise ValueError(f"Order not found: {order_id}")
        previous = order.status
        order.status = "REFUND_REQUESTED"
        self.session.flush()
        return self._audit(
            action="order.refund_request",
            entity_type="order",
            entity_id=str(order.id),
            detail={
                "order_no": order_no,
                "amount_cents": amount_cents,
                "reason": reason,
                "from_status": previous,
                "to_status": order.status,
            },
            actor=actor,
        )

    def _audit(
        self,
        *,
        action: str,
        entity_type: str,
        entity_id: str,
        detail: dict[str, Any] | None,
        actor: str,
    ) -> AuditLog:
        log = AuditLog(
            action=action,
            entity_type=entity_type,
            entity_id=entity_id,
            detail=json.dumps(detail, ensure_ascii=False) if detail else None,
            actor=actor,
        )
        self.session.add(log)
        self.session.flush()
        return log
