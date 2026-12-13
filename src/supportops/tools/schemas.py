"""Pydantic input schemas for agent tools."""

from __future__ import annotations

from pydantic import BaseModel, Field


class GetOrderByNoIn(BaseModel):
    order_no: str = Field(min_length=1, max_length=64)


class ListCustomerTicketsIn(BaseModel):
    customer_id: int = Field(gt=0)


class GetTicketDetailIn(BaseModel):
    ticket_id: int = Field(gt=0)


class CreateTicketIn(BaseModel):
    customer_id: int = Field(gt=0)
    subject: str = Field(min_length=1, max_length=255)
    description: str | None = None
    idempotency_key: str = Field(min_length=1, max_length=128)
    order_id: int | None = Field(default=None, gt=0)
    confirm: bool = False
    confirmation_token: str | None = None


class EscalateTicketIn(BaseModel):
    ticket_id: int = Field(gt=0)
    reason: str = Field(min_length=1, max_length=512)
    confirm: bool = False
    confirmation_token: str | None = None


class RequestRefundIn(BaseModel):
    order_no: str = Field(min_length=1, max_length=64)
    reason: str = Field(min_length=1, max_length=512)
    amount_cents: int = Field(gt=0)
    confirm: bool = False
    confirmation_token: str | None = None


class SearchPolicyIn(BaseModel):
    query: str = Field(min_length=1, max_length=512)
    top_k: int = Field(default=3, ge=1, le=10)


class CheckReturnEligibilityIn(BaseModel):
    order_no: str = Field(min_length=1, max_length=64)
    reason_type: str = Field(
        min_length=1,
        max_length=32,
        description="no_reason | quality",
    )
