"""Spec 005: Ollama eval CLI/latency isolation + IM webhook closed loop (offline)."""

from __future__ import annotations

import json
import logging
import subprocess
import sys
from pathlib import Path
from typing import Any
import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from supportops.agent.llm_client import (
    BaseLLMClient,
    LLMCompletion,
    LLMToolCall,
    OpenAICompatibleLLMClient,
)
from supportops.agent.orchestrator import AgentOrchestrator
from supportops.agent.session_store import InMemorySessionStore
from supportops.config import assert_live_llm_configured, llm_settings
from supportops.integrations.im_webhook import (
    build_payload,
    notify_im,
    redact_webhook_url,
)
from supportops.models import Customer


ROOT = Path(__file__).resolve().parents[1]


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


def _extract_metrics_json(stdout: str) -> dict[str, Any] | None:
    text = stdout.strip()
    if not text:
        return None
    try:
        data = json.loads(text)
        if isinstance(data, dict) and "tool_accuracy" in data:
            return data
    except json.JSONDecodeError:
        pass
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


# ---------------------------------------------------------------------------
# Eval / Ollama CLI
# ---------------------------------------------------------------------------


def test_llm_client_default_timeout_at_least_60s() -> None:
    client = OpenAICompatibleLLMClient(
        base_url="http://127.0.0.1:11434/v1",
        api_key="ollama",
        model="qwen2.5:7b",
    )
    assert client.timeout >= 60.0


def test_ollama_localhost_not_treated_as_placeholder(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("LLM_BASE_URL", "http://127.0.0.1:11434/v1")
    monkeypatch.setenv("LLM_API_KEY", "ollama")
    monkeypatch.setenv("LLM_MODEL", "qwen2.5:7b")
    assert_live_llm_configured()  # must not raise
    snap = llm_settings()
    assert snap["looks_like_placeholder"] == "False"
    assert "11434" in snap["base_url"]


def test_run_eval_output_isolation_and_latency_metrics(tmp_path: Path) -> None:
    live_path = ROOT / "eval" / "last_metrics_live.json"
    sentinel = {"mode": "live", "sentinel": "do-not-clobber", "total_cases": 0}
    previous: str | None = None
    if live_path.is_file():
        previous = live_path.read_text(encoding="utf-8")
    live_path.parent.mkdir(parents=True, exist_ok=True)
    live_path.write_text(json.dumps(sentinel) + "\n", encoding="utf-8")

    out_path = tmp_path / "last_metrics_ollama.json"
    try:
        proc = subprocess.run(
            [
                sys.executable,
                str(ROOT / "eval" / "run_eval.py"),
                "--mode",
                "mock",
                "--case",
                "RO-01",
                "--model",
                "qwen2.5:7b",
                "--base-url",
                "http://127.0.0.1:11434/v1",
                "--api-key",
                "ollama",
                "--output",
                str(out_path),
            ],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc.returncode == 0, f"stdout={proc.stdout!r} stderr={proc.stderr!r}"

        metrics = _extract_metrics_json(proc.stdout)
        assert metrics is not None
        assert out_path.is_file(), "--output must write the target JSON file"
        file_metrics = json.loads(out_path.read_text(encoding="utf-8"))
        assert file_metrics.get("model") == "qwen2.5:7b"
        for key in ("avg_latency_ms", "p95_latency_ms", "total_duration_s", "model"):
            assert key in metrics, f"missing metric: {key}"
            assert key in file_metrics, f"missing in output file: {key}"
        assert isinstance(metrics["avg_latency_ms"], (int, float))
        assert isinstance(metrics["p95_latency_ms"], (int, float))
        assert isinstance(metrics["total_duration_s"], (int, float))
        assert metrics["avg_latency_ms"] >= 0
        assert metrics["p95_latency_ms"] >= 0
        assert metrics["total_duration_s"] >= 0
        assert metrics["model"] == "qwen2.5:7b"

        # --output must not clobber the live metrics file.
        after = json.loads(live_path.read_text(encoding="utf-8"))
        assert after.get("sentinel") == "do-not-clobber"
        assert after.get("mode") == "live"
    finally:
        if previous is None:
            if live_path.is_file() and "do-not-clobber" in live_path.read_text(
                encoding="utf-8"
            ):
                live_path.unlink()
        else:
            live_path.write_text(previous, encoding="utf-8")


# ---------------------------------------------------------------------------
# IM webhook formatting / redaction
# ---------------------------------------------------------------------------


def test_redact_webhook_url_hides_token() -> None:
    raw = "https://open.feishu.cn/open-apis/bot/v2/hook/abc123tokenSECRET"
    redacted = redact_webhook_url(raw)
    assert "abc123tokenSECRET" not in redacted
    assert "open.feishu.cn" in redacted
    assert "***" in redacted or "REDACTED" in redacted.upper() or "…" in redacted


def test_build_payload_feishu_and_wecom() -> None:
    event = {
        "title": "待人工审批",
        "body": "工具 create_ticket 等待确认",
        "fields": {
            "sid": "sess-1",
            "tool_name": "create_ticket",
            "token_hint": "abcd1234…",
        },
    }
    feishu = build_payload("feishu", event)
    assert feishu["msg_type"] in ("interactive", "text")
    wecom = build_payload("wecom", event)
    assert wecom["msgtype"] == "markdown"
    assert "content" in wecom["markdown"]
    assert "create_ticket" in json.dumps(feishu, ensure_ascii=False)
    assert "create_ticket" in wecom["markdown"]["content"]


def test_notify_im_network_failure_degrades_silently(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setenv("IM_WEBHOOK_PROVIDER", "feishu")
    monkeypatch.setenv(
        "IM_WEBHOOK_URL",
        "https://open.feishu.cn/open-apis/bot/v2/hook/supersecrettokenXYZ",
    )

    class _BoomClient:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            pass

        def __enter__(self) -> "_BoomClient":
            return self

        def __exit__(self, *args: Any) -> None:
            return None

        def post(self, *args: Any, **kwargs: Any) -> Any:
            raise httpx.ConnectError("connection refused")

    monkeypatch.setattr(
        "supportops.integrations.im_webhook.httpx.Client",
        _BoomClient,
    )

    with caplog.at_level(logging.WARNING):
        ok = notify_im(
            "pending_confirmation",
            {
                "title": "待人工审批",
                "body": "preview",
                "fields": {"sid": "s1", "tool_name": "create_ticket"},
            },
        )
    assert ok is False
    joined = " ".join(r.getMessage() for r in caplog.records)
    assert "supersecrettokenXYZ" not in joined


# ---------------------------------------------------------------------------
# Closed-loop hooks: pending / confirm / handoff
# ---------------------------------------------------------------------------


@pytest.fixture()
def notify_spy(monkeypatch: pytest.MonkeyPatch):
    calls: list[tuple[str, dict[str, Any]]] = []

    def _spy(event_type: str, event: dict[str, Any], **kwargs: Any) -> bool:
        calls.append((event_type, event))
        return True

    monkeypatch.setattr(
        "supportops.integrations.im_webhook.notify_im",
        _spy,
    )
    return calls


def test_pending_confirmation_triggers_im_notify(
    seeded_session: Session, notify_spy: list
) -> None:
    customer = seeded_session.scalars(select(Customer)).first()
    assert customer is not None
    store = InMemorySessionStore()
    llm = ScriptedLLM(
        [
            _tools(
                _tc(
                    "create_ticket",
                    {
                        "customer_id": customer.id,
                        "subject": "IM pending",
                        "description": "notify",
                        "idempotency_key": "im-pending-001",
                    },
                )
            )
        ]
    )
    orch = AgentOrchestrator(db=seeded_session, llm=llm, sessions=store)
    result = orch.handle_message("im-pending", "请创建工单", customer_uid=customer.customer_no)
    assert result["pending_confirmation"] is not None
    types = [c[0] for c in notify_spy]
    assert "pending_confirmation" in types


def test_confirm_approve_and_cancel_trigger_im_notify(
    seeded_session: Session, notify_spy: list
) -> None:
    customer = seeded_session.scalars(select(Customer)).first()
    assert customer is not None
    store = InMemorySessionStore()

    # Approve path
    llm = ScriptedLLM(
        [
            _tools(
                _tc(
                    "create_ticket",
                    {
                        "customer_id": customer.id,
                        "subject": "IM confirm",
                        "description": "approve",
                        "idempotency_key": "im-confirm-approve-001",
                    },
                )
            )
        ]
    )
    orch = AgentOrchestrator(db=seeded_session, llm=llm, sessions=store)
    pending = orch.handle_message(
        "im-confirm-a", "创建", customer_uid=customer.customer_no
    )["pending_confirmation"]
    assert pending is not None
    notify_spy.clear()
    approved = orch.confirm(
        "im-confirm-a", pending["confirmation_token"], approve=True
    )
    assert approved["ok"] is True
    assert any(t == "confirm_result" for t, _ in notify_spy)

    # Cancel path
    store2 = InMemorySessionStore()
    llm2 = ScriptedLLM(
        [
            _tools(
                _tc(
                    "create_ticket",
                    {
                        "customer_id": customer.id,
                        "subject": "IM cancel",
                        "description": "cancel",
                        "idempotency_key": "im-confirm-cancel-001",
                    },
                )
            )
        ]
    )
    orch2 = AgentOrchestrator(db=seeded_session, llm=llm2, sessions=store2)
    pending2 = orch2.handle_message(
        "im-confirm-c", "创建", customer_uid=customer.customer_no
    )["pending_confirmation"]
    assert pending2 is not None
    notify_spy.clear()
    cancelled = orch2.confirm(
        "im-confirm-c", pending2["confirmation_token"], approve=False
    )
    assert cancelled["ok"] is True
    assert any(t == "confirm_result" for t, _ in notify_spy)


def test_handoff_triggers_im_notify(seeded_session: Session, notify_spy: list) -> None:
    store = InMemorySessionStore()
    llm = ScriptedLLM(
        [_tools(_tc("handoff_to_human", {"reason": "客户情绪激动，需人工介入"}))]
    )
    orch = AgentOrchestrator(db=seeded_session, llm=llm, sessions=store)
    result = orch.handle_message(
        "im-handoff", "转人工", customer_uid="CUST-DEMO-001"
    )
    assert result["handoff"] is True
    types = [c[0] for c in notify_spy]
    assert "handoff" in types
    payload = next(e for t, e in notify_spy if t == "handoff")
    blob = json.dumps(payload, ensure_ascii=False)
    assert "im-handoff" in blob
    assert "人工" in blob or "handoff" in blob.lower()
