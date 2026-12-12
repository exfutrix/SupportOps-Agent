"""Models, seed data, idempotent create, and ticket state machine."""

from __future__ import annotations

import pytest
from sqlalchemy import inspect, select
from sqlalchemy.orm import Session

from supportops.domain.exceptions import InvalidStateTransitionError
from supportops.domain.ticket_service import TicketService
from supportops.models import AuditLog, Customer, Order, Ticket
from supportops.seed import seed_demo_data


def test_four_tables_created(engine) -> None:
    names = set(inspect(engine).get_table_names())
    assert {"customers", "orders", "tickets", "audit_logs"} <= names


def test_seed_demo_data_runs(session: Session) -> None:
    seed_demo_data(session)
    session.commit()

    customers = session.scalars(select(Customer)).all()
    orders = session.scalars(select(Order)).all()
    tickets = session.scalars(select(Ticket)).all()

    assert len(customers) >= 1
    assert len(orders) >= 1
    assert len(tickets) >= 1


def test_idempotent_ticket_create(session: Session) -> None:
    seed_demo_data(session)
    session.commit()
    customer = session.scalars(select(Customer)).first()
    assert customer is not None

    svc = TicketService(session)
    key = "idem-key-create-001"
    t1 = svc.create_ticket(
        customer_id=customer.id,
        subject="Refund request",
        description="Want refund for order",
        idempotency_key=key,
    )
    session.commit()

    t2 = svc.create_ticket(
        customer_id=customer.id,
        subject="Refund request again",
        description="Duplicate submit",
        idempotency_key=key,
    )
    session.commit()

    assert t1.id == t2.id
    rows = session.scalars(select(Ticket).where(Ticket.idempotency_key == key)).all()
    assert len(rows) == 1


def test_illegal_state_transition_blocked(session: Session) -> None:
    seed_demo_data(session)
    session.commit()
    customer = session.scalars(select(Customer)).first()
    assert customer is not None

    svc = TicketService(session)
    ticket = svc.create_ticket(
        customer_id=customer.id,
        subject="Close then reopen",
        description="State machine test",
        idempotency_key="idem-key-sm-001",
    )
    svc.transition(ticket, "CLOSED")
    session.commit()

    with pytest.raises(InvalidStateTransitionError):
        svc.transition(ticket, "IN_PROGRESS")

    session.refresh(ticket)
    assert ticket.status == "CLOSED"


def test_write_creates_audit_log(session: Session) -> None:
    seed_demo_data(session)
    session.commit()
    customer = session.scalars(select(Customer)).first()
    assert customer is not None

    svc = TicketService(session)
    before = len(session.scalars(select(AuditLog)).all())
    svc.create_ticket(
        customer_id=customer.id,
        subject="Audited create",
        description="Should write audit",
        idempotency_key="idem-key-audit-001",
    )
    session.commit()
    after = len(session.scalars(select(AuditLog)).all())
    assert after > before
