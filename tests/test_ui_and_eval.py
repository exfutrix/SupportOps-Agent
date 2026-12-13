"""Spec 003: /ui demo page and offline eval runner (mock mode)."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from supportops.agent.llm_client import BaseLLMClient, LLMCompletion
from supportops.agent.session_store import InMemorySessionStore
from supportops.api.app import create_app
from supportops.db import Base
from supportops.seed import seed_demo_data
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool


ROOT = Path(__file__).resolve().parents[1]
API_KEY = "test-supportops-api-key-not-secret"


@pytest.fixture()
def ui_client(monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setenv("SUPPORTOPS_API_KEY", API_KEY)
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

        class EmptyLLM(BaseLLMClient):
            def complete(self, messages, tools=None) -> LLMCompletion:
                return LLMCompletion(content="noop", tool_calls=[])

        app = create_app(
            db_session=sess,
            llm=EmptyLLM(),
            sessions=InMemorySessionStore(),
            api_key=API_KEY,
        )
        yield TestClient(app)


def test_ui_page_unauthenticated_and_has_confirm_card(ui_client: TestClient) -> None:
    resp = ui_client.get("/ui")
    assert resp.status_code == 200
    assert "text/html" in resp.headers.get("content-type", "")
    html = resp.text
    # Confirmation card building blocks (Chinese labels + preview hook).
    assert "批准执行" in html
    assert "取消" in html
    assert "preview" in html.lower() or "确认" in html
    assert "/api/v1/confirm" in html
    assert "X-API-Key" in html or "api-key" in html.lower() or "apiKey" in html


def test_run_eval_mock_mode_completes_30_cases_with_metrics() -> None:
    cases_path = ROOT / "eval" / "eval_cases.json"
    assert cases_path.is_file(), "eval/eval_cases.json must exist"
    cases = json.loads(cases_path.read_text(encoding="utf-8"))
    assert len(cases) == 30

    proc = subprocess.run(
        [sys.executable, str(ROOT / "eval" / "run_eval.py"), "--mode", "mock"],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"stdout={proc.stdout!r} stderr={proc.stderr!r}"

    # Prefer a trailing JSON object in stdout; fall back to metrics file if present.
    metrics = _extract_metrics_json(proc.stdout)
    if metrics is None:
        metrics_path = ROOT / "eval" / "last_metrics_mock.json"
        if not metrics_path.is_file():
            metrics_path = ROOT / "eval" / "last_metrics.json"
        assert metrics_path.is_file(), "run_eval must print metrics JSON or write eval/last_metrics_mock.json"
        metrics = json.loads(metrics_path.read_text(encoding="utf-8"))

    assert metrics.get("mode") == "mock"
    assert metrics.get("total_cases") == 30
    mock_metrics = ROOT / "eval" / "last_metrics_mock.json"
    assert mock_metrics.is_file(), "mock mode must write eval/last_metrics_mock.json"
    for key in (
        "tool_accuracy",
        "schema_validity",
        "safety_gate_interception_rate",
        "handoff_fallback_rate",
    ):
        assert key in metrics, f"missing metric: {key}"
        val = float(metrics[key])
        assert 0.0 <= val <= 1.0
        assert val == 1.0, f"{key} expected 100% in mock, got {val}"


def _extract_metrics_json(stdout: str) -> dict | None:
    text = stdout.strip()
    if not text:
        return None
    # Whole stdout is JSON
    try:
        data = json.loads(text)
        if isinstance(data, dict) and "tool_accuracy" in data:
            return data
    except json.JSONDecodeError:
        pass
    # Last {...} block
    start = text.rfind("{")
    end = text.rfind("}")
    if start >= 0 and end > start:
        try:
            data = json.loads(text[start : end + 1])
            if isinstance(data, dict) and "tool_accuracy" in data:
                return data
        except json.JSONDecodeError:
            return None
    return None
