"""Spec 007: Feishu bot event callback (url_verification + im.message.receive_v1)."""

from __future__ import annotations

import json
import logging
from typing import Any
from unittest.mock import MagicMock

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from supportops.agent.llm_client import BaseLLMClient, LLMCompletion
from supportops.agent.session_store import InMemorySessionStore
from supportops.api.app import create_app
from supportops.db import Base
from supportops.integrations import feishu_bot
from supportops.seed import seed_demo_data


API_KEY = "test-supportops-api-key-not-secret"
# Obvious test placeholders — must not look like real Feishu credentials.
FEISHU_APP_ID = "cli_test_app_id_placeholder"
FEISHU_APP_SECRET = "test-feishu-app-secret-not-real"
FEISHU_VERIFICATION_TOKEN = "test-feishu-verification-token-not-real"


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


@pytest.fixture(autouse=True)
def _reset_feishu_deduper() -> None:
    feishu_bot.reset_event_deduper()
    yield
    feishu_bot.reset_event_deduper()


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
def feishu_env(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("SUPPORTOPS_API_KEY", API_KEY)
    monkeypatch.setenv("FEISHU_APP_ID", FEISHU_APP_ID)
    monkeypatch.setenv("FEISHU_APP_SECRET", FEISHU_APP_SECRET)
    monkeypatch.setenv("FEISHU_VERIFICATION_TOKEN", FEISHU_VERIFICATION_TOKEN)


@pytest.fixture()
def client_factory(feishu_env, db_session: Session):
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


def _url_verification(challenge: str = "challenge-abc", token: str | None = None) -> dict:
    return {
        "challenge": challenge,
        "token": token if token is not None else FEISHU_VERIFICATION_TOKEN,
        "type": "url_verification",
    }


def _message_event_v2(
    *,
    event_id: str = "evt-001",
    text: str = "@_user_1 查询订单 ORD-DEMO-1001",
    chat_id: str = "oc_chat_demo",
    open_id: str = "ou_user_demo",
    message_type: str = "text",
    sender_type: str = "user",
    token: str | None = None,
    content_raw: str | None = None,
) -> dict[str, Any]:
    if content_raw is None:
        content_raw = json.dumps({"text": text}, ensure_ascii=False)
    return {
        "schema": "2.0",
        "header": {
            "event_id": event_id,
            "event_type": "im.message.receive_v1",
            "token": token if token is not None else FEISHU_VERIFICATION_TOKEN,
            "create_time": "1600000000000",
            "app_id": FEISHU_APP_ID,
        },
        "event": {
            "sender": {
                "sender_id": {"open_id": open_id},
                "sender_type": sender_type,
            },
            "message": {
                "message_id": "om_msg_demo",
                "chat_id": chat_id,
                "chat_type": "group",
                "message_type": message_type,
                "content": content_raw,
            },
        },
    }


def test_url_verification_returns_challenge(client_factory) -> None:
    make, _, _ = client_factory
    client = make(ScriptedLLM([]))
    resp = client.post(
        "/api/v1/im/feishu/events",
        json=_url_verification(challenge="ping-xyz"),
    )
    assert resp.status_code == 200
    assert resp.json() == {"challenge": "ping-xyz"}


def test_url_verification_rejects_bad_token(client_factory) -> None:
    make, _, _ = client_factory
    client = make(ScriptedLLM([]))
    resp = client.post(
        "/api/v1/im/feishu/events",
        json=_url_verification(token="wrong-token"),
    )
    assert resp.status_code == 401


def test_url_verification_accepts_header_token_style(client_factory) -> None:
    """Event 2.0 style: token may only appear under header (not top-level)."""
    make, _, _ = client_factory
    client = make(ScriptedLLM([]))
    # url_verification is normally top-level; simulate mixed payload with header.token
    payload = {
        "challenge": "from-header",
        "type": "url_verification",
        "header": {"token": FEISHU_VERIFICATION_TOKEN},
    }
    resp = client.post("/api/v1/im/feishu/events", json=payload)
    assert resp.status_code == 200
    assert resp.json() == {"challenge": "from-header"}


def test_message_strips_mention_calls_orch_and_replies(
    client_factory, monkeypatch: pytest.MonkeyPatch
) -> None:
    make, store, _ = client_factory
    llm = ScriptedLLM(
        [LLMCompletion(content="订单状态：已发货", tool_calls=[])]
    )
    client = make(llm)

    reply_calls: list[dict[str, Any]] = []

    def _fake_reply(*, chat_id: str, text: str, **kwargs: Any) -> bool:
        reply_calls.append({"chat_id": chat_id, "text": text, **kwargs})
        return True

    monkeypatch.setattr(
        "supportops.integrations.feishu_bot.reply_text_to_chat",
        _fake_reply,
    )
    # Also patch where app may import/bind the symbol
    monkeypatch.setattr(
        "supportops.api.app.reply_text_to_chat",
        _fake_reply,
        raising=False,
    )

    resp = client.post(
        "/api/v1/im/feishu/events",
        json=_message_event_v2(),
    )
    assert resp.status_code == 200
    # Immediate 200 body is ack (empty or ok); BackgroundTasks run before TestClient returns
    assert reply_calls, "expected Feishu reply after background task"
    assert reply_calls[0]["chat_id"] == "oc_chat_demo"
    assert "已发货" in reply_calls[0]["text"]

    expected_sid = "feishu:oc_chat_demo:ou_user_demo"
    state = store.get(expected_sid)
    assert state is not None
    user_msgs = [m for m in state.messages if m.get("role") == "user"]
    assert user_msgs, "orchestrator should have received a user message"
    assert "@_user_" not in user_msgs[0]["content"]
    assert "查询订单 ORD-DEMO-1001" in user_msgs[0]["content"]


def test_duplicate_event_id_is_idempotent(
    client_factory, monkeypatch: pytest.MonkeyPatch
) -> None:
    make, store, _ = client_factory
    llm = ScriptedLLM(
        [
            LLMCompletion(content="第一次回复", tool_calls=[]),
            LLMCompletion(content="不应出现", tool_calls=[]),
        ]
    )
    client = make(llm)

    reply_calls: list[dict[str, Any]] = []

    def _fake_reply(*, chat_id: str, text: str, **kwargs: Any) -> bool:
        reply_calls.append({"chat_id": chat_id, "text": text})
        return True

    monkeypatch.setattr(
        "supportops.integrations.feishu_bot.reply_text_to_chat",
        _fake_reply,
    )
    monkeypatch.setattr(
        "supportops.api.app.reply_text_to_chat",
        _fake_reply,
        raising=False,
    )

    payload = _message_event_v2(event_id="evt-dup-1")
    r1 = client.post("/api/v1/im/feishu/events", json=payload)
    r2 = client.post("/api/v1/im/feishu/events", json=payload)
    assert r1.status_code == 200
    assert r2.status_code == 200
    assert len(reply_calls) == 1

    expected_sid = "feishu:oc_chat_demo:ou_user_demo"
    state = store.get(expected_sid)
    assert state is not None
    user_msgs = [m for m in state.messages if m.get("role") == "user"]
    assert len(user_msgs) == 1


def test_other_api_still_requires_api_key(client_factory) -> None:
    make, _, _ = client_factory
    client = make(ScriptedLLM([]))
    # Feishu callback works without X-API-Key
    ok = client.post(
        "/api/v1/im/feishu/events",
        json=_url_verification(),
    )
    assert ok.status_code == 200

    denied = client.post("/api/v1/chat", json={"message": "hi"})
    assert denied.status_code == 401


def test_ignores_non_text_and_bot_sender(
    client_factory, monkeypatch: pytest.MonkeyPatch
) -> None:
    make, store, _ = client_factory
    client = make(ScriptedLLM([LLMCompletion(content="should-not-run", tool_calls=[])]))

    reply_calls: list[Any] = []
    monkeypatch.setattr(
        "supportops.integrations.feishu_bot.reply_text_to_chat",
        lambda **kw: reply_calls.append(kw) or True,
    )
    monkeypatch.setattr(
        "supportops.api.app.reply_text_to_chat",
        lambda **kw: reply_calls.append(kw) or True,
        raising=False,
    )

    # image message
    r1 = client.post(
        "/api/v1/im/feishu/events",
        json=_message_event_v2(
            event_id="evt-img",
            message_type="image",
            content_raw=json.dumps({"image_key": "img_x"}),
        ),
    )
    assert r1.status_code == 200

    # bot / app sender (prevent reply loops)
    r2 = client.post(
        "/api/v1/im/feishu/events",
        json=_message_event_v2(
            event_id="evt-bot",
            sender_type="app",
            text="我是机器人自己的消息",
        ),
    )
    assert r2.status_code == 200

    # empty text after mention strip
    r3 = client.post(
        "/api/v1/im/feishu/events",
        json=_message_event_v2(event_id="evt-empty", text="@_user_1   "),
    )
    assert r3.status_code == 200

    assert reply_calls == []
    assert store.get("feishu:oc_chat_demo:ou_user_demo") is None


def test_message_event_rejects_bad_header_token(client_factory) -> None:
    make, _, _ = client_factory
    client = make(ScriptedLLM([]))
    resp = client.post(
        "/api/v1/im/feishu/events",
        json=_message_event_v2(token="bad-header-token"),
    )
    assert resp.status_code == 401


def test_reply_degrades_when_credentials_missing(
    client_factory, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.delenv("FEISHU_APP_ID", raising=False)
    monkeypatch.delenv("FEISHU_APP_SECRET", raising=False)
    make, store, _ = client_factory
    llm = ScriptedLLM([LLMCompletion(content="回复内容", tool_calls=[])])
    client = make(llm)

    with caplog.at_level(logging.WARNING):
        resp = client.post(
            "/api/v1/im/feishu/events",
            json=_message_event_v2(event_id="evt-no-cred"),
        )
    assert resp.status_code == 200
    # Orchestrator still ran
    state = store.get("feishu:oc_chat_demo:ou_user_demo")
    assert state is not None
    # Logs must not contain real-looking secrets (we use placeholders anyway)
    joined = "\n".join(r.message for r in caplog.records)
    assert FEISHU_APP_SECRET not in joined


def test_strip_mention_helpers() -> None:
    stripped = feishu_bot.strip_mention_placeholders("@_user_1 查一下 @_user_2 订单")
    assert "@_user_" not in stripped
    assert "查一下" in stripped and "订单" in stripped
    cleaned = feishu_bot.normalize_inbound_text("@_user_1 查一下 @_user_2 订单")
    assert cleaned == "查一下 订单"
    assert feishu_bot.extract_text_from_content('{"text":"@_user_1 hi"}') == "@_user_1 hi"
    assert feishu_bot.extract_text_from_content("not-json") is None


def test_redact_secret_for_logs() -> None:
    hint = feishu_bot.redact_secret("abcdefghijklmnop")
    assert "abcdefghijklmnop" not in hint
    assert "…" in hint or "***" in hint


def test_get_tenant_token_and_reply_http_mocked(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FEISHU_APP_ID", FEISHU_APP_ID)
    monkeypatch.setenv("FEISHU_APP_SECRET", FEISHU_APP_SECRET)

    calls: list[tuple[str, dict[str, Any]]] = []

    class _FakeResp:
        def __init__(self, data: dict[str, Any], status: int = 200) -> None:
            self._data = data
            self.status_code = status

        def raise_for_status(self) -> None:
            if self.status_code >= 400:
                raise httpx.HTTPStatusError(
                    "err", request=MagicMock(), response=MagicMock()
                )

        def json(self) -> dict[str, Any]:
            return self._data

    class _FakeClient:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            pass

        def __enter__(self) -> _FakeClient:
            return self

        def __exit__(self, *args: Any) -> None:
            return None

        def post(self, url: str, **kwargs: Any) -> _FakeResp:
            calls.append((url, kwargs))
            if "tenant_access_token" in url:
                return _FakeResp(
                    {"code": 0, "tenant_access_token": "t-test-token-not-real", "expire": 7200}
                )
            return _FakeResp({"code": 0, "data": {"message_id": "om_x"}})

    monkeypatch.setattr(
        "supportops.integrations.feishu_bot.httpx.Client",
        _FakeClient,
    )

    token = feishu_bot.get_tenant_access_token()
    assert token == "t-test-token-not-real"
    ok = feishu_bot.reply_text_to_chat(chat_id="oc_x", text="hello")
    assert ok is True
    assert any("messages" in u for u, _ in calls)
