# Spec 002: 多轮 Tool Calling Agent 编排、槽位补全、转人工兜底与 FastAPI 接口

- **状态：已验收**
- **分支名**：`feat/spec-002-agent-orchestrator-api`
- **目标**：在 `Spec 001` 的数据层与安全工具层之上，落地支持多轮对话状态管理、缺失槽位追问、写操作确认门暂停/恢复、异常转人工兜底的 Agent 编排引擎，并对外暴露带鉴权的 FastAPI 接口。

## 本次只做
1. **多轮会话与 LLM 适配层（`src/supportops/agent/`）**：
   - 新增 `llm_client.py`：封装 OpenAI 兼容协议（支持通过 `.env` 配置 `LLM_BASE_URL`、`LLM_API_KEY`、`LLM_MODEL` 对接 DeepSeek 等模型），并抽象 `BaseLLMClient` 接口，确保单元测试可注入 Mock LLM 离线运行。
   - 新增 `session_store.py`：维护多轮对话历史、已提取上下文及待确认操作状态（按 `session_id` 索引，默认内存存储即可）。
2. **Agent 编排引擎（`src/supportops/agent/orchestrator.py`）**：
   - **有界多轮 Tool Calling 循环**：自动将 `Spec 001` 工具层暴露为 Function Calling Schema，设置最大步数上限（如 `max_steps=5`）防止死循环。
   - **槽位补全（Slot Filling）**：当用户意图明确但缺少必填参数（如查单缺 `order_no`、退款缺原因或订单号）时，引导模型先追问缺失槽位，严禁编造参数直接调工具。
   - **安全门暂停与恢复**：调用写工具触发 `requires_confirmation=True` 时，立即中止后续写操作，将 `preview` 摘要与 `confirmation_token` 结构化返回给调用方等待人工确认，严禁 Agent 自行传 `confirm=True`。
   - **转人工兜底（Human Handoff）**：支持显式 `handoff_to_human` 工具及系统级自动降级——遇到以下任一情况均返回 `handoff=True`、`handoff_reason` 及上下文摘要，并写入 `audit_logs`：
     - 用户明确要求转人工或情绪升级/投诉；
     - LLM 调用超时、报错或连续返回非法工具参数；
     - 达到最大循环步数仍未解决。
3. **FastAPI 服务与鉴权（`src/supportops/api/`）**：
   - `GET /health`：返回服务状态与数据库连通性（免鉴权）。
   - `POST /api/v1/chat`：接收 `session_id`（可选，缺省自动生成）、`message`、可选 `customer_uid`，返回 `session_id`、`reply`、`tool_calls`、`pending_confirmation`、`handoff`、`handoff_reason`。
   - `POST /api/v1/confirm`：接收 `session_id`、`confirmation_token`、`approve`（布尔值）；`approve=True` 时执行对应写工具落库并记审计日志，`approve=False` 时取消并作废 token。
   - `GET /api/v1/sessions/{session_id}`：查询会话历史与当前待确认状态（便于排障与演示）。
   - API 鉴权：`/api/v1/*` 统一校验请求头 `X-API-Key`（对照环境变量 `SUPPORTOPS_API_KEY`），缺失或错误返回 `401`。

## 本次明确不做
- **不做** 量化评测集与评测脚本（留给 `Spec 003`）。
- **不做** `Dockerfile`、`docker-compose.yml`（MySQL 8.0 编排）与 `/ui` 交互演示页（留给 `Spec 003`）。
- **不要求** `pytest` 单元测试访问真实外网 LLM 或本机 MySQL。

## 怎么算做完（验收标准）
1. 新增 `tests/test_agent_orchestrator.py`（使用 Mock LLM + 内存 SQLite），覆盖：
   - **多轮槽位补全**：第 1 轮“我要查订单”触发追问订单号；第 2 轮补充订单号后成功调用 `get_order_by_no` 返回结果。
   - **安全门暂停与确认**：用户请求建单/退款时，Agent 仅执行 `dry-run` 并返回 `pending_confirmation`，数据库无新增记录；用户确认后正式落库并写 `audit_logs`。
   - **转人工兜底**：显式转人工请求、以及 LLM 异常/连续非法参数时均平稳返回 `handoff=True` 与原因（不抛 500 崩溃），并落审计记录。
   - **防死循环**：超过 `max_steps` 强制收口并触发转人工兜底。
2. 新增 `tests/test_api.py`（FastAPI `TestClient` + Mock LLM），覆盖：
   - `/health` 免鉴权返回 200；
   - `/api/v1/chat`、`/api/v1/confirm` 未带或错带 `X-API-Key` 返回 401；
   - 完整闭环：`POST /api/v1/chat`（返回 `pending_confirmation`）→ `POST /api/v1/confirm`（`approve=True` 成功落库；`approve=False` 取消且 token 失效）。
3. 本地护栏全绿：`pytest -q` 与 `python scripts/secret_scan.py` 全部通过。
