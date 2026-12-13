"""Spec 006: APP_HOST / DEMO_UI_AUTO_AUTH defaults and /ui demo injection."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from supportops.agent.llm_client import BaseLLMClient, LLMCompletion
from supportops.agent.session_store import InMemorySessionStore
from supportops.api.app import create_app
from supportops.config import app_host, demo_ui_auto_auth
from supportops.db import Base
from supportops.seed import seed_demo_data

# Obvious test placeholders — must not trip secret_scan heuristics.
API_KEY = "test-demo-ui-key-not-a-real-secret"
OTHER_KEY = "other-test-key-not-a-real-secret"


class _EmptyLLM(BaseLLMClient):
    def complete(self, messages, tools=None) -> LLMCompletion:
        return LLMCompletion(content="noop", tool_calls=[])


def _make_client(monkeypatch: pytest.MonkeyPatch, **env: str) -> TestClient:
    monkeypatch.setenv("SUPPORTOPS_API_KEY", API_KEY)
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    eng = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(eng)
    factory = sessionmaker(bind=eng, autoflush=False, autocommit=False)
    sess = factory()
    seed_demo_data(sess)
    sess.commit()
    app = create_app(
        db_session=sess,
        llm=_EmptyLLM(),
        sessions=InMemorySessionStore(),
        api_key=API_KEY,
    )
    return TestClient(app)


def test_default_app_host_and_demo_flag(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("APP_HOST", raising=False)
    monkeypatch.delenv("DEMO_UI_AUTO_AUTH", raising=False)
    # Avoid a local .env re-injecting values after delenv.
    import supportops.config as config_mod

    monkeypatch.setattr(config_mod, "_LOADED", True)
    assert app_host() == "127.0.0.1"
    assert demo_ui_auto_auth() is False


def test_ui_default_does_not_leak_api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    client = _make_client(
        monkeypatch,
        APP_HOST="127.0.0.1",
        DEMO_UI_AUTO_AUTH="false",
    )
    resp = client.get("/ui")
    assert resp.status_code == 200
    html = resp.text
    assert API_KEY not in html
    assert "公开演示模式" not in html
    assert '"api_key"' not in html
    assert "__DEMO_UI_CONFIG_JSON__" not in html
    assert '"auto_auth":false' in html.replace(" ", "")
    denied = client.post("/api/v1/chat", json={"message": "hi"})
    assert denied.status_code == 401


def test_ui_demo_auto_auth_injects_banner_and_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = _make_client(
        monkeypatch,
        APP_HOST="0.0.0.0",
        DEMO_UI_AUTO_AUTH="true",
    )
    resp = client.get("/ui")
    assert resp.status_code == 200
    html = resp.text
    assert "公开演示模式" in html
    assert API_KEY in html
    assert '"auto_auth":true' in html.replace(" ", "")
    assert "__DEMO_UI_CONFIG_JSON__" not in html

    denied = client.post("/api/v1/chat", json={"message": "hi"})
    assert denied.status_code == 401
    ok = client.post(
        "/api/v1/chat",
        json={"message": "hi"},
        headers={"X-API-Key": API_KEY},
    )
    assert ok.status_code == 200

    wrong = client.post(
        "/api/v1/chat",
        json={"message": "hi"},
        headers={"X-API-Key": OTHER_KEY},
    )
    assert wrong.status_code == 401
