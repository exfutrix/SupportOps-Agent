#!/usr/bin/env python3
"""Preview or send a sample IM webhook notification.

Examples:
  python scripts/demo_im_notify.py --dry-run
  python scripts/demo_im_notify.py --dry-run --provider feishu
  python scripts/demo_im_notify.py --provider wecom  # requires IM_WEBHOOK_URL in .env
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from supportops.config import load_env  # noqa: E402
from supportops.integrations.im_webhook import (  # noqa: E402
    build_payload,
    notify_im,
    redact_webhook_url,
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Demo Feishu/WeCom IM webhook notify")
    parser.add_argument(
        "--provider",
        choices=("feishu", "wecom"),
        default=None,
        help="override IM_WEBHOOK_PROVIDER (default: from .env or feishu for dry-run)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="print payload only; do not POST",
    )
    parser.add_argument(
        "--event",
        choices=("pending_confirmation", "confirm_result", "handoff"),
        default="pending_confirmation",
    )
    args = parser.parse_args(argv)
    load_env()

    provider = args.provider or ("feishu" if args.dry_run else None)
    events = {
        "pending_confirmation": {
            "title": "待人工审批",
            "body": "写操作进入待确认，请在 /ui 核对后批准或取消。",
            "fields": {
                "sid": "demo-session",
                "tool_name": "create_ticket",
                "token_hint": "abcd1234…",
                "guide": "打开 /ui → 批准执行 / 取消",
            },
        },
        "confirm_result": {
            "title": "确认回执 · 已批准执行",
            "body": "create_ticket 已批准执行（成功）",
            "fields": {
                "sid": "demo-session",
                "tool_name": "create_ticket",
                "approved": True,
                "ok": True,
            },
        },
        "handoff": {
            "title": "转人工告警",
            "body": "客户情绪激动，需人工介入",
            "fields": {
                "sid": "demo-session",
                "customer_uid": "CUST-DEMO-001",
                "reason": "客户情绪激动，需人工介入",
            },
        },
    }
    event = events[args.event]
    prov = provider or "feishu"
    payload = build_payload(prov, event)
    print(json.dumps(payload, ensure_ascii=False, indent=2))

    if args.dry_run:
        print(
            f"# dry-run provider={prov} event={args.event} "
            f"(webhook URL not contacted)",
            file=sys.stderr,
        )
        return 0

    import os

    ok = notify_im(args.event, event, provider=provider, dry_run=False)
    # Never print raw webhook URL; redact if diagnosing.
    safe = redact_webhook_url(os.environ.get("IM_WEBHOOK_URL") or "")
    print(f"# sent={ok} provider={prov} url={safe or '(empty)'}", file=sys.stderr)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
