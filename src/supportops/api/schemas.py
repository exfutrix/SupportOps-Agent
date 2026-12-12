"""Request/response models. Python attrs use sid; JSON field is session_id."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class ChatRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    sid: str | None = Field(default=None, alias="session_id")
    message: str
    customer_uid: str | None = None


class ConfirmRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    sid: str = Field(alias="session_id")
    confirmation_token: str
    approve: bool


class ChatResponse(BaseModel):
    model_config = ConfigDict(populate_by_name=True, serialize_by_alias=True)

    sid: str = Field(alias="session_id")
    reply: str | None = None
    tool_calls: list[dict[str, Any]] = Field(default_factory=list)
    pending_confirmation: dict[str, Any] | None = None
    handoff: bool = False
    handoff_reason: str | None = None


class ConfirmResponse(BaseModel):
    model_config = ConfigDict(populate_by_name=True, serialize_by_alias=True)

    ok: bool
    error: str | None = None
    sid: str = Field(alias="session_id")
    reply: str | None = None
    pending_confirmation: dict[str, Any] | None = None
    handoff: bool = False
    handoff_reason: str | None = None
    tool_calls: list[dict[str, Any]] = Field(default_factory=list)
    data: Any = None


class SessionView(BaseModel):
    model_config = ConfigDict(populate_by_name=True, serialize_by_alias=True)

    sid: str = Field(alias="session_id")
    messages: list[dict[str, Any]]
    pending_confirmation: dict[str, Any] | None = None
    context: dict[str, Any] = Field(default_factory=dict)


class HealthResponse(BaseModel):
    status: str
    database: str
