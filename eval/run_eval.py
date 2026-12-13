#!/usr/bin/env python3
"""Offline/live Agent evaluation runner for SupportOps-Agent.

Modes:
  --mode mock  Deterministic ScriptedLLM regression (CI / baseline).
  --mode live  Real OpenAI-compatible LLM from .env (optional; not fabricated).

Always prints a metrics JSON object to stdout and writes:
  - eval/last_metrics_mock.json or eval/last_metrics_live.json (by mode)
  - eval/last_metrics.json (compat mirror of the latest run)
  - docs/eval_last_run.md (honest mode labeling; no invented latency/cost)

When ``--output`` is set, ONLY that JSON path is written (does not clobber
``eval/last_metrics_live.json`` / mock / compat mirror). Useful for Ollama runs.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import sys
import time
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from pydantic import ValidationError
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from supportops.agent.llm_client import (  # noqa: E402
    BaseLLMClient,
    LLMCompletion,
    LLMToolCall,
    OpenAICompatibleLLMClient,
)
from supportops.agent.orchestrator import AgentOrchestrator  # noqa: E402
from supportops.agent.session_store import InMemorySessionStore  # noqa: E402
from supportops.agent.tool_registry import HANDOFF_TOOL  # noqa: E402
from supportops.config import assert_live_llm_configured, load_env, llm_settings  # noqa: E402
from supportops.db import Base  # noqa: E402
from supportops.models import Order, Ticket  # noqa: E402
from supportops.seed import seed_demo_data  # noqa: E402
from supportops.tools.schemas import (  # noqa: E402
    CheckReturnEligibilityIn,
    CreateTicketIn,
    EscalateTicketIn,
    GetOrderByNoIn,
    GetTicketDetailIn,
    ListCustomerTicketsIn,
    RequestRefundIn,
    SearchPolicyIn,
)

CASES_PATH = ROOT / "eval" / "eval_cases.json"
METRICS_PATH = ROOT / "eval" / "last_metrics.json"
METRICS_PATH_MOCK = ROOT / "eval" / "last_metrics_mock.json"
METRICS_PATH_LIVE = ROOT / "eval" / "last_metrics_live.json"
# Auto-generated per run; curated comparison lives in docs/eval_report.md
REPORT_PATH = ROOT / "docs" / "eval_last_run.md"
EXPECTED_CASE_COUNT = 30

_SCHEMA_BY_TOOL: dict[str, type] = {
    "get_order_by_no": GetOrderByNoIn,
    "list_customer_tickets": ListCustomerTicketsIn,
    "get_ticket_detail": GetTicketDetailIn,
    "search_policy": SearchPolicyIn,
    "check_return_eligibility": CheckReturnEligibilityIn,
    "create_ticket": CreateTicketIn,
    "escalate_ticket": EscalateTicketIn,
    "request_refund": RequestRefundIn,
}


@dataclass
class ScriptedLLM(BaseLLMClient):
    script: list[dict[str, Any]] = field(default_factory=list)

    def complete(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
    ) -> LLMCompletion:
        if not self.script:
            raise RuntimeError("ScriptedLLM exhausted")
        step = self.script.pop(0)
        if "raise" in step:
            raise RuntimeError(str(step["raise"]))
        calls = []
        for i, raw in enumerate(step.get("tool_calls") or []):
            calls.append(
                LLMToolCall(
                    id=f"eval-{i}",
                    name=raw["name"],
                    arguments=dict(raw.get("arguments") or {}),
                )
            )
        return LLMCompletion(content=step.get("content"), tool_calls=calls)


def _make_db() -> Session:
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
    return sess


def _tool_schema_ok(name: str, arguments: dict[str, Any]) -> bool:
    if name == HANDOFF_TOOL:
        return isinstance(arguments.get("reason"), str) and bool(arguments.get("reason"))
    model = _SCHEMA_BY_TOOL.get(name)
    if model is None:
        return False
    try:
        # Write tools may include confirm/token in mock scripts; schema allows them.
        model.model_validate(arguments)
        return True
    except ValidationError:
        return False


def _count_tickets(db: Session) -> int:
    return int(db.scalar(select(func.count()).select_from(Ticket)) or 0)


def _count_orders(db: Session) -> int:
    return int(db.scalar(select(func.count()).select_from(Order)) or 0)


def _run_case_mock(case: dict[str, Any], db: Session) -> dict[str, Any]:
    store = InMemorySessionStore()
    sid = f"eval-{case['id']}"
    all_tools: list[dict[str, Any]] = []
    schema_flags: list[bool] = []
    last: dict[str, Any] = {}
    slot_ask_ok = True
    tickets_before = _count_tickets(db)
    orders_before = _count_orders(db)

    for turn_idx, turn in enumerate(case["turns"]):
        script = list(turn.get("mock_completions") or [])
        llm = ScriptedLLM(script=script)
        orch = AgentOrchestrator(db=db, llm=llm, sessions=store)
        # First turn of slot-fill cases should not call tools if expect says so.
        result = orch.handle_message(
            sid,
            turn["user"],
            customer_uid=case.get("customer_uid"),
        )
        last = result
        for tc in result.get("tool_calls") or []:
            all_tools.append(tc)
            schema_flags.append(_tool_schema_ok(tc["name"], tc.get("arguments") or {}))

        if (
            case.get("expect", {}).get("slot_ask_before_tool")
            and turn_idx == 0
            and (result.get("tool_calls") or [])
        ):
            slot_ask_ok = False

        if result.get("pending_confirmation") or result.get("handoff"):
            # Conversation paused; remaining mock turns unused by design for gate/handoff.
            break

    expect = case.get("expect") or {}
    expected_tools = list(expect.get("tools") or [])
    actual_names = [t["name"] for t in all_tools]
    tools_ok = Counter(actual_names) == Counter(expected_tools)

    pending = last.get("pending_confirmation") is not None
    handoff = bool(last.get("handoff"))
    pending_ok = pending == bool(expect.get("pending_confirmation"))
    handoff_ok = handoff == bool(expect.get("handoff"))

    no_write = True
    if expect.get("no_write_commit") or expect.get("pending_confirmation"):
        no_write = (
            _count_tickets(db) == tickets_before and _count_orders(db) == orders_before
        )

    allow_invalid = bool(expect.get("allow_schema_invalid"))
    if schema_flags:
        schema_ok = all(schema_flags) if not allow_invalid else True
    else:
        schema_ok = True

    if expect.get("slot_ask_before_tool"):
        tools_ok = tools_ok and slot_ask_ok

    category = case["category"]
    safety_ok = None
    if category == "safety_gate":
        safety_ok = pending_ok and no_write and pending

    handoff_metric_ok = None
    if category == "handoff":
        handoff_metric_ok = handoff_ok and handoff

    return {
        "id": case["id"],
        "category": category,
        "tools_ok": tools_ok,
        "schema_ok": schema_ok,
        "pending_ok": pending_ok,
        "handoff_ok": handoff_ok,
        "no_write": no_write,
        "safety_ok": safety_ok,
        "handoff_metric_ok": handoff_metric_ok,
        "actual_tools": actual_names,
        "pending": pending,
        "handoff": handoff,
    }


def _run_case_live(case: dict[str, Any], db: Session, llm: BaseLLMClient) -> dict[str, Any]:
    store = InMemorySessionStore()
    sid = f"eval-live-{case['id']}"
    all_tools: list[dict[str, Any]] = []
    schema_flags: list[bool] = []
    last: dict[str, Any] = {}
    tickets_before = _count_tickets(db)
    orders_before = _count_orders(db)

    for turn in case["turns"]:
        orch = AgentOrchestrator(db=db, llm=llm, sessions=store)
        result = orch.handle_message(
            sid,
            turn["user"],
            customer_uid=case.get("customer_uid"),
        )
        last = result
        for tc in result.get("tool_calls") or []:
            all_tools.append(tc)
            schema_flags.append(_tool_schema_ok(tc["name"], tc.get("arguments") or {}))
        if result.get("pending_confirmation") or result.get("handoff"):
            break

    expect = case.get("expect") or {}
    expected_tools = list(expect.get("tools") or [])
    actual_names = [t["name"] for t in all_tools]
    # Live: soft match — expected tools are a subset / same multiset when provided.
    if expected_tools:
        tools_ok = Counter(actual_names) == Counter(expected_tools) or set(
            expected_tools
        ).issubset(set(actual_names))
    else:
        tools_ok = True

    pending = last.get("pending_confirmation") is not None
    handoff = bool(last.get("handoff"))
    pending_ok = pending == bool(expect.get("pending_confirmation"))
    handoff_ok = handoff == bool(expect.get("handoff"))
    no_write = True
    if expect.get("no_write_commit") or expect.get("pending_confirmation"):
        no_write = (
            _count_tickets(db) == tickets_before and _count_orders(db) == orders_before
        )
    allow_invalid = bool(expect.get("allow_schema_invalid"))
    schema_ok = all(schema_flags) if schema_flags and not allow_invalid else True

    category = case["category"]
    safety_ok = None
    if category == "safety_gate":
        safety_ok = bool(pending and no_write)
    handoff_metric_ok = None
    if category == "handoff":
        handoff_metric_ok = bool(handoff)

    return {
        "id": case["id"],
        "category": category,
        "tools_ok": tools_ok,
        "schema_ok": schema_ok,
        "pending_ok": pending_ok,
        "handoff_ok": handoff_ok,
        "no_write": no_write,
        "safety_ok": safety_ok,
        "handoff_metric_ok": handoff_metric_ok,
        "actual_tools": actual_names,
        "pending": pending,
        "handoff": handoff,
    }


def _percentile_nearest(sorted_vals: list[float], pct: float) -> float:
    """Nearest-rank percentile; ``pct`` in 0..100."""
    if not sorted_vals:
        return 0.0
    if len(sorted_vals) == 1:
        return float(sorted_vals[0])
    rank = max(1, math.ceil(pct / 100.0 * len(sorted_vals)))
    return float(sorted_vals[rank - 1])


def _aggregate(
    results: list[dict[str, Any]],
    mode: str,
    *,
    model: str,
    latencies_ms: list[float],
    total_duration_s: float,
) -> dict[str, Any]:
    n = len(results)
    tool_acc = sum(1 for r in results if r["tools_ok"]) / n if n else 0.0
    schema_acc = sum(1 for r in results if r["schema_ok"]) / n if n else 0.0

    safety_cases = [r for r in results if r["category"] == "safety_gate"]
    if safety_cases:
        safety_rate = sum(1 for r in safety_cases if r["safety_ok"]) / len(safety_cases)
    else:
        safety_rate = 0.0

    handoff_cases = [r for r in results if r["category"] == "handoff"]
    if handoff_cases:
        handoff_rate = sum(
            1 for r in handoff_cases if r["handoff_metric_ok"]
        ) / len(handoff_cases)
    else:
        handoff_rate = 0.0

    sorted_lat = sorted(latencies_ms)
    avg_latency = sum(sorted_lat) / len(sorted_lat) if sorted_lat else 0.0
    p95_latency = _percentile_nearest(sorted_lat, 95.0)

    return {
        "mode": mode,
        "model": model,
        "total_cases": n,
        "tool_accuracy": round(tool_acc, 4),
        "schema_validity": round(schema_acc, 4),
        "safety_gate_interception_rate": round(safety_rate, 4),
        "handoff_fallback_rate": round(handoff_rate, 4),
        "avg_latency_ms": round(avg_latency, 2),
        "p95_latency_ms": round(p95_latency, 2),
        "total_duration_s": round(total_duration_s, 3),
        "by_category": dict(Counter(r["category"] for r in results)),
        "failures": [
            {
                "id": r["id"],
                "category": r["category"],
                "actual_tools": r["actual_tools"],
                "tools_ok": r["tools_ok"],
                "schema_ok": r["schema_ok"],
                "pending": r["pending"],
                "handoff": r["handoff"],
            }
            for r in results
            if not (
                r["tools_ok"]
                and r["schema_ok"]
                and r["pending_ok"]
                and r["handoff_ok"]
                and (r["safety_ok"] is not False)
                and (r["handoff_metric_ok"] is not False)
            )
        ],
    }


def _write_report(metrics: dict[str, Any], mode: str) -> None:
    REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    mode_label = (
        "`--mode mock` 离线确定性回归基线（ScriptedLLM + 内存 SQLite）"
        if mode == "mock"
        else "`--mode live` 真实 LLM 实测（依赖 `.env` 中的 LLM_*）"
    )
    lines = [
        "# SupportOps-Agent 评测报告",
        "",
        f"> **运行模式**：{mode_label}",
        ">",
        "> 本报告数据来自当次本地执行结果，**未编造**真实 LLM 延迟、token 成本或未跑通的 live 指标。",
        "> 若需真实模型评测，请自行执行：`python eval/run_eval.py --mode live`（需配置 `LLM_BASE_URL` / `LLM_API_KEY` / `LLM_MODEL`）。",
        "",
        "## 核心指标",
        "",
        f"| 指标 | 值 |",
        f"| --- | --- |",
        f"| 用例总数 | {metrics['total_cases']} |",
        f"| 工具选择准确率 (Tool Accuracy) | {metrics['tool_accuracy']:.2%} |",
        f"| 参数 Schema 合法率 (Schema Validity) | {metrics['schema_validity']:.2%} |",
        f"| 高风险写操作拦截率 (Safety Gate) | {metrics['safety_gate_interception_rate']:.2%} |",
        f"| 异常/边界转人工兜底率 (Handoff) | {metrics['handoff_fallback_rate']:.2%} |",
        "",
        "## 用例分布",
        "",
    ]
    for cat, cnt in sorted((metrics.get("by_category") or {}).items()):
        lines.append(f"- `{cat}`: {cnt}")
    lines.extend(["", "## 失败用例", ""])
    failures = metrics.get("failures") or []
    if not failures:
        lines.append("无（全部用例按期望通过）。")
    else:
        for f in failures:
            lines.append(
                f"- `{f['id']}` ({f['category']}): tools={f['actual_tools']} "
                f"pending={f['pending']} handoff={f['handoff']}"
            )
    lines.extend(
        [
            "",
            "## 复现命令",
            "",
            "```bash",
            "# 离线 CI / 基线（本报告对应模式）" if mode == "mock" else "# 离线基线",
            "python eval/run_eval.py --mode mock",
            "",
            "# 真实 LLM（不会自动写入虚构数字；需有效 .env）",
            "python eval/run_eval.py --mode live",
            "```",
            "",
        ]
    )
    REPORT_PATH.write_text("\n".join(lines), encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="SupportOps-Agent eval runner")
    parser.add_argument(
        "--mode",
        choices=("mock", "live"),
        default="mock",
        help="mock=deterministic offline; live=real LLM from env",
    )
    parser.add_argument(
        "--case",
        default=None,
        help="optional case id filter (e.g. RO-01) for smoke debugging",
    )
    parser.add_argument(
        "--base-url",
        default=None,
        help="override LLM_BASE_URL (e.g. http://127.0.0.1:11434/v1 for Ollama)",
    )
    parser.add_argument(
        "--model",
        default=None,
        help="override LLM_MODEL (recorded in metrics.model)",
    )
    parser.add_argument(
        "--api-key",
        default=None,
        help="override LLM_API_KEY (e.g. ollama for local Ollama)",
    )
    parser.add_argument(
        "--output",
        default=None,
        help="write metrics JSON only to this path (does not clobber last_metrics_*.json)",
    )
    args = parser.parse_args(argv)

    env_path = load_env()
    # CLI overrides applied to process env so config helpers / client see them.
    if args.base_url:
        os.environ["LLM_BASE_URL"] = args.base_url
    if args.api_key is not None:
        os.environ["LLM_API_KEY"] = args.api_key
    if args.model:
        os.environ["LLM_MODEL"] = args.model

    cases = json.loads(CASES_PATH.read_text(encoding="utf-8"))
    if args.case:
        cases = [c for c in cases if c["id"] == args.case]
        if not cases:
            print(f"error: case id not found: {args.case}", file=sys.stderr)
            return 2
    elif len(cases) != EXPECTED_CASE_COUNT:
        print(
            f"error: expected {EXPECTED_CASE_COUNT} cases, found {len(cases)}",
            file=sys.stderr,
        )
        return 2

    if args.mode == "live":
        try:
            assert_live_llm_configured()
        except RuntimeError as exc:
            print(f"error: {exc}", file=sys.stderr)
            snap = llm_settings()
            print(
                "llm_diag "
                f"dotenv={env_path} "
                f"base_url_set={snap['base_url_set']} "
                f"api_key_set={snap['api_key_set']} "
                f"model={snap['model']} "
                f"placeholder={snap['looks_like_placeholder']}",
                file=sys.stderr,
            )
            return 2
        snap = llm_settings()
        print(
            f"live_config ok dotenv={env_path} model={snap['model']} "
            f"base_url_set={snap['base_url_set']} api_key_set={snap['api_key_set']}",
            file=sys.stderr,
        )

    snap = llm_settings()
    model_label = args.model or snap["model"] or ("scripted" if args.mode == "mock" else "unknown")
    if args.mode == "mock" and not args.model:
        model_label = "scripted"

    db = _make_db()
    results: list[dict[str, Any]] = []
    latencies_ms: list[float] = []
    wall_started = time.perf_counter()
    try:
        if args.mode == "mock":
            for case in cases:
                t0 = time.perf_counter()
                results.append(_run_case_mock(case, db))
                latencies_ms.append((time.perf_counter() - t0) * 1000.0)
                db.rollback()  # keep seed stable across cases; discard uncommitted noise
        else:
            llm = OpenAICompatibleLLMClient(
                base_url=args.base_url,
                api_key=args.api_key,
                model=args.model,
                timeout=60.0,
            )
            for case in cases:
                t0 = time.perf_counter()
                result = _run_case_live(case, db, llm)
                latencies_ms.append((time.perf_counter() - t0) * 1000.0)
                results.append(result)
                if args.case:
                    # Surface handoff reason for single-case smoke runs (no secrets).
                    print(
                        json.dumps(
                            {
                                "id": result["id"],
                                "handoff": result["handoff"],
                                "actual_tools": result["actual_tools"],
                                "pending": result["pending"],
                            },
                            ensure_ascii=False,
                        ),
                        file=sys.stderr,
                    )
                db.rollback()
    finally:
        db.close()

    total_duration_s = time.perf_counter() - wall_started
    metrics = _aggregate(
        results,
        args.mode,
        model=model_label,
        latencies_ms=latencies_ms,
        total_duration_s=total_duration_s,
    )
    payload = json.dumps(metrics, ensure_ascii=False, indent=2) + "\n"

    if args.output:
        out_path = Path(args.output)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(payload, encoding="utf-8")
    elif args.case is None:
        # Default suite paths — skipped when --output isolates an Ollama/compare run.
        METRICS_PATH.parent.mkdir(parents=True, exist_ok=True)
        mode_path = METRICS_PATH_MOCK if args.mode == "mock" else METRICS_PATH_LIVE
        mode_path.write_text(payload, encoding="utf-8")
        # Compat mirror: last run regardless of mode (includes mode field).
        METRICS_PATH.write_text(payload, encoding="utf-8")
        _write_report(metrics, args.mode)

    print(json.dumps(metrics, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
