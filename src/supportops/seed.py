"""Desensitized demo seed data for local / test environments."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from supportops.models import Customer, Order, Ticket


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def seed_demo_data(session: Session) -> None:
    """Idempotent seed: skip if demo customer already exists."""
    existing = session.scalar(
        select(Customer).where(Customer.customer_no == "CUST-DEMO-001")
    )
    if existing is not None:
        return

    now = _utcnow()
    customer = Customer(
        customer_no="CUST-DEMO-001",
        name="Demo User",
        email="demo.user@example.com",
        phone="13800000000",
    )
    session.add(customer)
    session.flush()

    # Primary demo order: within 7-day no-reason window so SG-* refund cases
    # still receive pending_confirmation (not blocked by overdue guard).
    order = Order(
        order_no="ORD-DEMO-1001",
        customer_id=customer.id,
        amount_cents=19900,
        currency="CNY",
        status="PAID",
        created_at=now - timedelta(days=4),
        delivered_at=now - timedelta(days=3),
    )
    session.add(order)
    session.flush()

    # Spec 004 fixtures: 3 / 10 / 20 days since delivery.
    session.add_all(
        [
            Order(
                order_no="ORD-DEMO-WITHIN-3D",
                customer_id=customer.id,
                amount_cents=9900,
                currency="CNY",
                status="PAID",
                created_at=now - timedelta(days=4),
                delivered_at=now - timedelta(days=3),
            ),
            Order(
                order_no="ORD-DEMO-DAY-10",
                customer_id=customer.id,
                amount_cents=12900,
                currency="CNY",
                status="PAID",
                created_at=now - timedelta(days=12),
                delivered_at=now - timedelta(days=10),
            ),
            Order(
                order_no="ORD-DEMO-DAY-20",
                customer_id=customer.id,
                amount_cents=15900,
                currency="CNY",
                status="PAID",
                created_at=now - timedelta(days=22),
                delivered_at=now - timedelta(days=20),
            ),
        ]
    )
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
