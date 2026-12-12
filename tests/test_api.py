"""FastAPI surface: auth, chat/confirm loop, health."""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from supportops.agent.llm_client import BaseLLMClient, LLMCompletion, LLMToolCall
from supportops.agent.session_store import InMemorySessionStore
from supportops.api.app import create_app
from supportops.db import Base
from supportops.models import AuditLog, Customer, Ticket
from supportops.seed import seed_demo_data


API_KEY = "test-supportops-api-key-not-secret"


class ScriptedLLM(BaseLLMClient):
    def __init__(self, script: list[LLMCompletion]) -> None:
        self._script = list(script)

    def complete(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
    ) -> LLMCompletion:
        if not self._script:
            raise RuntimeError("ScriptedLLM exhausted")
        return self._script.pop(0)


def _tools(*calls: LLMToolCall) -> LLMCompletion:
    return LLMCompletion(content=None, tool_calls=list(calls))


def _tc(name: str, arguments: dict[str, Any], call_id: str = "c1") -> LLMToolCall:
    return LLMToolCall(id=call_id, name=name, arguments=arguments)


@pytest.fixture()
def api_env(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("SUPPORTOPS_API_KEY", API_KEY)


@pytest.fixture()
def db_session() -> Session:
    eng = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(eng)
    factory = sessionmaker(bind=eng, autoflush=False, autocommit=False)
    with factory() as sess:
        seed_demo_data(sess)
        sess.commit()
        yield sess


@pytest.fixture()
def client_factory(api_env, db_session: Session):
    store = InMemorySessionStore()

    def _make(llm: BaseLLMClient) -> TestClient:
        app = create_app(
            db_session=db_session,
            llm=llm,
            sessions=store,
            api_key=API_KEY,
        )
        return TestClient(app)

    return _make, store, db_session


def test_health_no_auth(client_factory) -> None:
    make, _, _ = client_factory
    llm = ScriptedLLM([])
    client = make(llm)
    resp = client.get("/health")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] in ("ok", "degraded")
    assert "database" in body


def test_chat_requires_api_key(client_factory) -> None:
    make, _, _ = client_factory
    client = make(ScriptedLLM([]))
    resp = client.post("/api/v1/chat", json={"message": "hi"})
    assert resp.status_code == 401

    bad = client.post(
        "/api/v1/chat",
        json={"message": "hi"},
        headers={"X-API-Key": "wrong-key"},
    )
    assert bad.status_code == 401


def test_confirm_requires_api_key(client_factory) -> None:
    make, _, _ = client_factory
    client = make(ScriptedLLM([]))
    resp = client.post(
        "/api/v1/confirm",
        json={
            "session_id": "s1",
            "confirmation_token": "tok",
            "approve": True,
        },
    )
    assert resp.status_code == 401


def test_chat_confirm_approve_and_reject_loop(client_factory) -> None:
    make, store, db = client_factory
    customer = db.scalars(select(Customer)).first()
    assert customer is not None

    llm = ScriptedLLM(
        [
            _tools(
                _tc(
                    "create_ticket",
                    {
                        "customer_id": customer.id,
                        "subject": "API create",
                        "description": "via chat",
                        "idempotency_key": "api-create-001",
                    },
                )
            ),
        ]
    )
    client = make(llm)
    headers = {"X-API-Key": API_KEY}

    before = db.scalar(select(func.count()).select_from(Ticket))
    chat = client.post(
        "/api/v1/chat",
        json={"message": "请创建工单", "customer_uid": customer.customer_no},
        headers=headers,
    )
    assert chat.status_code == 200
    body = chat.json()
    assert body["session_id"]
    assert body["pending_confirmation"] is not None
    token = body["pending_confirmation"]["confirmation_token"]
    sid = body["session_id"]
    assert db.scalar(select(func.count()).select_from(Ticket)) == before

    # Reject path first on a second pending — build another session for reject.
    llm2 = ScriptedLLM(
        [
            _tools(
                _tc(
                    "create_ticket",
                    {
                        "customer_id": customer.id,
                        "subject": "API reject",
                        "description": "cancel",
                        "idempotency_key": "api-reject-001",
                    },
                )
            ),
        ]
    )
    # Re-bind app with new llm for reject session (same store/db).
    from supportops.api.app import create_app

    app2 = create_app(db_session=db, llm=llm2, sessions=store, api_key=API_KEY)
    client2 = TestClient(app2)
    chat2 = client2.post(
        "/api/v1/chat",
        json={"message": "再建一个", "session_id": "sess-api-reject"},
        headers=headers,
    )
    assert chat2.status_code == 200
    tok2 = chat2.json()["pending_confirmation"]["confirmation_token"]
    reject = client2.post(
        "/api/v1/confirm",
        json={
            "session_id": "sess-api-reject",
            "confirmation_token": tok2,
            "approve": False,
        },
        headers=headers,
    )
    assert reject.status_code == 200
    assert reject.json()["ok"] is True
    assert reject.json()["pending_confirmation"] is None
    # Token dead: approve again fails
    reject_again = client2.post(
        "/api/v1/confirm",
        json={
            "session_id": "sess-api-reject",
            "confirmation_token": tok2,
            "approve": True,
        },
        headers=headers,
    )
    assert reject_again.status_code == 200
    assert reject_again.json()["ok"] is False

    # Cross-session reject: token from sid cannot be approved under another sid.
    cross = client.post(
        "/api/v1/confirm",
        json={
            "session_id": "someone-else",
            "confirmation_token": token,
            "approve": True,
        },
        headers=headers,
    )
    assert cross.status_code == 200
    assert cross.json()["ok"] is False

    # Approve original pending on its owning session.
    ok = client.post(
        "/api/v1/confirm",
        json={
            "session_id": sid,
            "confirmation_token": token,
            "approve": True,
        },
        headers=headers,
    )
    assert ok.status_code == 200
    assert ok.json()["ok"] is True
    db.commit()
    rows = db.scalars(
        select(Ticket).where(Ticket.idempotency_key == "api-create-001")
    ).all()
    assert len(rows) == 1
    assert db.scalar(select(func.count()).select_from(AuditLog)) >= 1

    # Session inspect endpoint
    sess = client.get(f"/api/v1/sessions/{sid}", headers=headers)
    assert sess.status_code == 200
    assert sess.json()["session_id"] == sid
    assert isinstance(sess.json()["messages"], list)
