"""Map Spec 001 tools (+ handoff) to OpenAI function-calling schemas."""

from __future__ import annotations

from typing import Any


WRITE_TOOL_NAMES = frozenset(
    {"create_ticket", "escalate_ticket", "request_refund"}
)
READ_TOOL_NAMES = frozenset(
    {"get_order_by_no", "list_customer_tickets", "get_ticket_detail"}
)
HANDOFF_TOOL = "handoff_to_human"

SYSTEM_PROMPT = """你是 SupportOps 客服助手。规则：
1. 用户意图明确但缺少必填参数时，先追问缺失槽位，严禁编造订单号/客户 ID 等参数后直接调工具。
2. 写操作（建单/退款/升级）只做预演；不要也不允许传入 confirm=True 或 confirmation_token。
3. 用户明确要求转人工、情绪升级或投诉时，调用 handoff_to_human。
4. 用简洁中文回复用户。
"""


def openai_tool_schemas() -> list[dict[str, Any]]:
    return [
        {
            "type": "function",
            "function": {
                "name": "get_order_by_no",
                "description": "按订单号查询订单详情",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "order_no": {"type": "string", "description": "订单号"},
                    },
                    "required": ["order_no"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "list_customer_tickets",
                "description": "列出客户的工单",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "customer_id": {"type": "integer"},
                    },
                    "required": ["customer_id"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "get_ticket_detail",
                "description": "查询工单详情",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "ticket_id": {"type": "integer"},
                    },
                    "required": ["ticket_id"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "create_ticket",
                "description": "创建工单（默认 dry-run，需人工确认后落库）",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "customer_id": {"type": "integer"},
                        "subject": {"type": "string"},
                        "description": {"type": "string"},
                        "idempotency_key": {"type": "string"},
                        "order_id": {"type": "integer"},
                    },
                    "required": ["customer_id", "subject", "idempotency_key"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "escalate_ticket",
                "description": "升级工单（默认 dry-run，需人工确认）",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "ticket_id": {"type": "integer"},
                        "reason": {"type": "string"},
                    },
                    "required": ["ticket_id", "reason"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "request_refund",
                "description": "发起退款请求（默认 dry-run，需人工确认）",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "order_no": {"type": "string"},
                        "reason": {"type": "string"},
                        "amount_cents": {"type": "integer"},
                    },
                    "required": ["order_no", "reason", "amount_cents"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": HANDOFF_TOOL,
                "description": "将对话转交人工客服",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "reason": {"type": "string", "description": "转人工原因"},
                    },
                    "required": ["reason"],
                },
            },
        },
    ]
