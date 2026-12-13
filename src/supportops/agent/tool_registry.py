"""Map Spec 001/004 tools (+ handoff) to OpenAI function-calling schemas."""

from __future__ import annotations

from typing import Any


WRITE_TOOL_NAMES = frozenset(
    {"create_ticket", "escalate_ticket", "request_refund"}
)
READ_TOOL_NAMES = frozenset(
    {
        "get_order_by_no",
        "list_customer_tickets",
        "get_ticket_detail",
        "search_policy",
        "check_return_eligibility",
    }
)
HANDOFF_TOOL = "handoff_to_human"

SYSTEM_PROMPT = """你是 SupportOps 客服助手，通过 function calling 完成查询与预演写操作。必须遵守：

1. 【缺参才追问】用户意图明确但缺少必填参数时，先用简短中文追问缺失槽位；严禁编造订单号、客户 ID、工单 ID、金额等后调工具。
2. 【条件已齐就直接查】查询条件已明确时必须立刻调用对应只读工具，禁止纯文本猜测或多余反问：
   - 「列出我的工单 / 我有哪些工单」→ 立即 list_customer_tickets（customer_id 用会话上下文；本 demo 常用 1）
   - 「先列工单再看详情」→ 先 list_customer_tickets，再 get_ticket_detail
   - 已给出 order_no → get_order_by_no；已给出 ticket_id → get_ticket_detail
   - 售后政策 / 退换货规则 / 运费 / 故障排查 → search_policy
   - 某订单能否退换货 / 是否超期 → check_return_eligibility
3. 【写操作必须调工具】当用户请求建单 / 升级 / 退款，且必填参数已齐备时，必须直接调用 create_ticket / escalate_ticket / request_refund。系统会自动走 dry-run 确认门并生成 pending_confirmation；禁止只用纯文本向用户二次确认“是否创建/是否退款”。不要也不允许传入 confirm=True 或 confirmation_token。
   - 建单：用户已给出主题（或「创建工单：xxx」）时，立即 create_ticket；缺主题才追问。
   - 退款：订单号+金额+原因齐全时立即 request_refund；超期由工具拦截并返回政策依据。
4. 【转人工必须调工具】用户明确要求转人工、情绪升级/投诉，或请求超出工具能力（如起草起诉状、法律胜诉率估算、复杂纠纷专人跟进）时，必须立即调用 handoff_to_human，不要自行长篇安抚或口头答应转人工却不调用工具。
5. 【能调工具绝不纯文本】凡可用工具完成的查询或预演，必须调用工具；禁止用纯文本代替工具调用或凭记忆编造政策/订单状态。
6. 回复保持简洁中文。
"""


def openai_tool_schemas() -> list[dict[str, Any]]:
    return [
        {
            "type": "function",
            "function": {
                "name": "get_order_by_no",
                "description": "按订单号查询订单详情（含签收时间 delivered_at）。用户已提供订单号时必须调用，不要纯文本猜测状态。",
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
                "description": (
                    "列出客户工单列表。当用户说「列出我的工单」「我有哪些工单」"
                    "或要求先列工单再看详情时必须立即调用，不要只回复文字。"
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "customer_id": {
                            "type": "integer",
                            "description": "客户主键 ID（demo 会话常用 1）",
                        },
                    },
                    "required": ["customer_id"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "get_ticket_detail",
                "description": "按 ticket_id 查询工单详情。已有工单 ID 或紧接 list_customer_tickets 后查看某条详情时必须调用。",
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
                "name": "search_policy",
                "description": (
                    "检索《售后政策/产品手册》条款（退货时效、运费、拆封例外、"
                    "退款到账、故障排查等）。政策类问题必须调用本工具，禁止凭记忆编造。"
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "query": {
                            "type": "string",
                            "description": "用户问题或检索关键词",
                        },
                        "top_k": {
                            "type": "integer",
                            "description": "返回条数，默认 3",
                        },
                    },
                    "required": ["query"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "check_return_eligibility",
                "description": (
                    "按订单签收时间硬校验是否可退换货。"
                    "reason_type=no_reason 为 7 天无理由；quality 为 15 天质量问题。"
                    "退货/退款前应用本工具判断时效。"
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "order_no": {"type": "string", "description": "订单号"},
                        "reason_type": {
                            "type": "string",
                            "description": "no_reason 或 quality",
                        },
                    },
                    "required": ["order_no", "reason_type"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "create_ticket",
                "description": (
                    "创建工单（默认 dry-run，生成 pending_confirmation，需人工确认后落库）。"
                    "用户已给出主题或「创建工单：xxx」且参数齐备时必须立即调用，"
                    "禁止只用纯文本确认；不要传 confirm/confirmation_token。"
                ),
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
                "description": "升级工单（默认 dry-run，需人工确认）。参数齐备时必须调用工具，不要纯文本代替。",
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
                "description": (
                    "发起退款请求（默认 dry-run，需人工确认）。"
                    "订单号+原因+金额齐备时必须调用；超期订单会被业务校验拦截并返回政策依据。"
                    "不要传 confirm/confirmation_token。"
                ),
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
                "description": "将对话转交人工客服。投诉/明确转人工/超范围请求时必须调用。",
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
