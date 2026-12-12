"""Desensitized demo seed data for local / test environments."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from supportops.models import Customer, Order, Ticket


def seed_demo_data(session: Session) -> None:
    """Idempotent seed: skip if demo customer already exists."""
    existing = session.scalar(
        select(Customer).where(Customer.customer_no == "CUST-DEMO-001")
    )
    if existing is not None:
        return

    customer = Customer(
        customer_no="CUST-DEMO-001",
        name="Demo User",
        email="demo.user@example.com",
        phone="13800000000",
    )
    session.add(customer)
    session.flush()

    order = Order(
        order_no="ORD-DEMO-1001",
        customer_id=customer.id,
        amount_cents=19900,
        currency="CNY",
        status="PAID",
    )
    session.add(order)
    session.flush()

    ticket = Ticket(
        ticket_no="TKT-DEMO-0001",
        customer_id=customer.id,
        order_id=order.id,
        status="OPEN",
        subject="Demo historical ticket",
        description="Seeded open ticket for local tooling demos.",
        idempotency_key="seed-demo-ticket-001",
        priority="NORMAL",
    )
    session.add(ticket)
    session.flush()
