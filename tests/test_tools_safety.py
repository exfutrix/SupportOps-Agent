"""Agent tools: read path vs write safety gate (dry-run / confirmation token)."""

from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from supportops.models import AuditLog, Order, Ticket
from supportops.tools import (
    create_ticket,
    escalate_ticket,
    get_order_by_no,
    get_ticket_detail,
    list_customer_tickets,
    request_refund,
)


def test_readonly_get_order_by_no(seeded_session: Session) -> None:
    order = seeded_session.scalars(select(Order)).first()
    assert order is not None

    result = get_order_by_no(seeded_session, order_no=order.order_no)
    assert result["ok"] is True
    assert result["requires_confirmation"] is False
    assert result["data"]["order_no"] == order.order_no
    assert result["error"] is None


def test_readonly_list_and_detail(seeded_session: Session) -> None:
    ticket = seeded_session.scalars(select(Ticket)).first()
    assert ticket is not None

    listed = list_customer_tickets(seeded_session, customer_id=ticket.customer_id)
    assert listed["ok"] is True
    assert isinstance(listed["data"], list)
    assert any(t["id"] == ticket.id for t in listed["data"])

    detail = get_ticket_detail(seeded_session, ticket_id=ticket.id)
    assert detail["ok"] is True
    assert detail["data"]["id"] == ticket.id
    assert detail["requires_confirmation"] is False


def test_write_dry_run_does_not_mutate(seeded_session: Session) -> None:
    before_tickets = seeded_session.scalar(select(func.count()).select_from(Ticket))
    before_audits = seeded_session.scalar(select(func.count()).select_from(AuditLog))

    order = seeded_session.scalars(select(Order)).first()
    assert order is not None

    result = create_ticket(
        seeded_session,
        customer_id=order.customer_id,
        subject="Dry run ticket",
        description="Should not persist",
        idempotency_key="tool-dry-create-001",
        order_id=order.id,
        confirm=False,
    )

    assert result["ok"] is True
    assert result["requires_confirmation"] is True
    assert result["preview"] is not None
    assert result["data"]["confirmation_token"]
    token = result["data"]["confirmation_token"]

    after_tickets = seeded_session.scalar(select(func.count()).select_from(Ticket))
    after_audits = seeded_session.scalar(select(func.count()).select_from(AuditLog))
    assert after_tickets == before_tickets
    assert after_audits == before_audits

    # keep token usable for later tests via return value shape check
    assert isinstance(token, str) and len(token) > 8


def test_wrong_token_rejected(seeded_session: Session) -> None:
    order = seeded_session.scalars(select(Order)).first()
    assert order is not None

    preview = create_ticket(
        seeded_session,
        customer_id=order.customer_id,
        subject="Need confirm",
        description="Wrong token test",
        idempotency_key="tool-wrong-token-001",
        order_id=order.id,
        confirm=False,
    )
    assert preview["requires_confirmation"] is True

    before = seeded_session.scalar(select(func.count()).select_from(Ticket))
    denied = create_ticket(
        seeded_session,
        customer_id=order.customer_id,
        subject="Need confirm",
        description="Wrong token test",
        idempotency_key="tool-wrong-token-001",
        order_id=order.id,
        confirm=True,
        confirmation_token="definitely-invalid-token",
    )
    after = seeded_session.scalar(select(func.count()).select_from(Ticket))

    assert denied["ok"] is False
    assert denied["error"] is not None
    assert after == before


def test_valid_token_persists_and_audits(seeded_session: Session) -> None:
    order = seeded_session.scalars(select(Order)).first()
    assert order is not None
    before_audits = seeded_session.scalar(select(func.count()).select_from(AuditLog))

    dry = create_ticket(
        seeded_session,
        customer_id=order.customer_id,
        subject="Confirmed create",
        description="Should persist",
        idempotency_key="tool-confirm-create-001",
        order_id=order.id,
        confirm=False,
    )
    token = dry["data"]["confirmation_token"]

    committed = create_ticket(
        seeded_session,
        customer_id=order.customer_id,
        subject="Confirmed create",
        description="Should persist",
        idempotency_key="tool-confirm-create-001",
        order_id=order.id,
        confirm=True,
        confirmation_token=token,
    )
    seeded_session.commit()

    assert committed["ok"] is True
    assert committed["requires_confirmation"] is False
    assert committed["data"]["idempotency_key"] == "tool-confirm-create-001"

    rows = seeded_session.scalars(
        select(Ticket).where(Ticket.idempotency_key == "tool-confirm-create-001")
    ).all()
    assert len(rows) == 1

    after_audits = seeded_session.scalar(select(func.count()).select_from(AuditLog))
    assert after_audits > before_audits


def test_token_is_single_use_and_param_bound(seeded_session: Session) -> None:
    """Token is one-time and bound to tool + key params (anti-replay / anti-tamper)."""
    order = seeded_session.scalars(select(Order)).first()
    assert order is not None

    dry = create_ticket(
        seeded_session,
        customer_id=order.customer_id,
        subject="Replay guard",
        description="One-time token",
        idempotency_key="tool-replay-001",
        order_id=order.id,
        confirm=False,
    )
    token = dry["data"]["confirmation_token"]

    first = create_ticket(
        seeded_session,
        customer_id=order.customer_id,
        subject="Replay guard",
        description="One-time token",
        idempotency_key="tool-replay-001",
        order_id=order.id,
        confirm=True,
        confirmation_token=token,
    )
    seeded_session.commit()
    assert first["ok"] is True

    # Replay same token after successful commit must be rejected
    replay = create_ticket(
        seeded_session,
        customer_id=order.customer_id,
        subject="Replay guard",
        description="One-time token",
        idempotency_key="tool-replay-002",
        order_id=order.id,
        confirm=True,
        confirmation_token=token,
    )
    assert replay["ok"] is False
    assert replay["error"] is not None

    # Token from create_ticket must not authorize a different tool
    esc_dry = escalate_ticket(
        seeded_session,
        ticket_id=first["data"]["id"],
        reason="Need supervisor",
        confirm=False,
    )
    esc_token = esc_dry["data"]["confirmation_token"]

    refund = request_refund(
        seeded_session,
        order_no=order.order_no,
        reason="Wrong tool binding",
        amount_cents=100,
        confirm=True,
        confirmation_token=esc_token,
    )
    assert refund["ok"] is False
    assert refund["error"] is not None

    # Tampered key params with otherwise-valid escalate token should fail
    other = seeded_session.scalars(
        select(Ticket).where(Ticket.id != first["data"]["id"])
    ).first()
    if other is None:
        # seed always creates at least one; if only the new one exists, create another dry-run path
        other_id = first["data"]["id"]
    else:
        other_id = other.id

    # Use escalate token against a different ticket_id (param binding)
    if other_id != first["data"]["id"]:
        mistarget = escalate_ticket(
            seeded_session,
            ticket_id=other_id,
            reason="Need supervisor",
            confirm=True,
            confirmation_token=esc_token,
        )
        assert mistarget["ok"] is False
        assert mistarget["error"] is not None
