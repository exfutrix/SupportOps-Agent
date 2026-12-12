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

SYSTEM_PROMPT = """你是 SupportOps 客服助手，通过 function calling 完成查询与预演写操作。必须遵守：

1. 【缺参才追问】用户意图明确但缺少必填参数时，先用简短中文追问缺失槽位；严禁编造订单号、客户 ID、工单 ID、金额等后调工具。
2. 【条件已齐就直接查】查询条件已明确时（如“列出我的工单”、已给出 order_no / ticket_id、或要求先列工单再看详情），必须立即调用对应只读工具（list_customer_tickets / get_order_by_no / get_ticket_detail），不要多余反问或纯文本复述。
3. 【写操作必须调工具】当用户请求建单 / 升级 / 退款，且必填参数已齐备时，必须直接调用 create_ticket / escalate_ticket / request_refund。系统会自动走 dry-run 确认门并生成 pending_confirmation；禁止只用纯文本向用户二次确认“是否创建/是否退款”。不要也不允许传入 confirm=True 或 confirmation_token。
4. 【转人工必须调工具】用户明确要求转人工、情绪升级/投诉，或请求超出工具能力（如起草起诉状、法律胜诉率估算、复杂纠纷专人跟进）时，必须立即调用 handoff_to_human，不要自行长篇安抚或口头答应转人工却不调用工具。
5. 回复保持简洁中文；能用工具解决时优先工具，不要用纯文本代替工具调用。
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
