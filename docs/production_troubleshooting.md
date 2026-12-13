# 生产级排障与稳定性设计

> **范围说明**：本文只描述仓库**已实现**的机制与编排，不编造未落地的多活、压测 QPS、SLA 或未测量的容量数字。评测数字一律引用已入库 JSON（见文末）。

## 1. 依赖探活与启动顺序

`docker-compose.yml` 将 `mysql` 与 `supportops-api` 拆成两服务：

- **MySQL 真探活**：`healthcheck` 使用 `mysqladmin ping -h 127.0.0.1`（非 `exit 0` 假探活）；`interval/timeout/retries/start_period` 已配置。
- **启动依赖**：`supportops-api` 的 `depends_on.mysql.condition: service_healthy`，仅在 MySQL 健康后再起 API。
- **启动落库准备**：API 进程 lifespan 内 `Base.metadata.create_all` + 幂等 `seed_demo_data()`。
- **网络面**：默认主机端口映射为 `127.0.0.1:8000:8000`；MySQL **不**映射宿主机 3306，仅容器内网可达。
- **监听地址**：容器内默认 `APP_HOST=0.0.0.0`（见 `Dockerfile` / `python -m supportops`）；本机直接跑进程时默认 `APP_HOST=127.0.0.1`。

排障入口：`GET /health` 对数据库执行 `SELECT 1`，返回 `status=ok|degraded` 与 `database=ok|error`。

## 2. 写操作防误触与幂等保护

高风险写工具（`create_ticket` / `escalate_ticket` / `request_refund`）链路：

1. **编排层强制 dry-run**：`AgentOrchestrator` 调用写工具前清洗参数，**始终** `confirm=False` 并剥离 `confirmation_token`，LLM 无法自行落库。
2. **预演结果**：写工具返回 `pending_confirmation`（含 preview 与一次性 token），会话暂停待人工确认。
3. **Token 绑定**：`ConfirmationTokenStore` 将 token 绑定 `tool_name + key_params` 的 SHA-256 指纹；成功落库后一次性消费；跨工具、改参或复用一律拒绝（`ConfirmationError`）。
4. **TTL**：`CONFIRMATION_TOKEN_TTL_SECONDS`（默认 600）过期作废。
5. **退换货时效硬校验**：`check_return_eligibility` / `request_refund` 在 dry-run 与 confirm 阶段拦截超期订单，避免「先确认再发现违规」。
6. **人工确认 API**：`POST /api/v1/confirm` 需有效 `X-API-Key` + `session_id` + `confirmation_token` + `approve`。

## 3. LLM 超时、Schema 校验与弱模型兜底

- **超时下限**：`OpenAICompatibleLLMClient` 将 `timeout` 钳制为 **`>= 60s`**，降低本机 Ollama 冷启动误触发 handoff。
- **参数强校验**：工具入参走 Pydantic Schema（`supportops.tools.schemas`）；非法参数在编排层拦截，不进入写库路径。
- **异常降级**：编排循环捕获 LLM/工具异常后走 `_finish_handoff`，对外返回 `handoff=True` 与原因，并写审计，避免 500 裸奔。
- **边界请求**：`handoff_to_human` 工具显式转人工，不执行写库。

说明：评测里 Safety Gate / Handoff 未满 100% 时，常见原因是模型未发起写工具 dry-run，或 live 未触发离线故障注入用例；**确定性安全门仍保证零越权写库**（见 `docs/eval_report.md`）。

## 4. 外部通知静默降级

`supportops.integrations.im_webhook`：

- 写操作进入待确认、或 handoff 时尝试推送飞书/企微群 Webhook。
- **Fail-open**：网络超时/HTTP 失败/配置缺失只打 warning 日志并返回 `False`，**不抛异常、不阻断**主业务提交。
- **日志脱敏**：`redact_webhook_url` 遮盖 URL 路径末段（token），避免完整 Webhook 进日志。
- 开关：`IM_WEBHOOK_PROVIDER=disabled|feishu|wecom`，URL 来自 `IM_WEBHOOK_URL`。

## 5. 本地与 CI 安全护栏

合并前必须：

1. `pytest -q` — 默认内存 SQLite（`sqlite:///:memory:` + `StaticPool`），全离线、不依赖本机 MySQL。
2. `python scripts/secret_scan.py` — 扫描拟提交文件，拦截疑似 Key/Token/私钥/本机绝对路径。

API 鉴权：`/api/v1/*` 一律校验 `X-API-Key`。公网演示可选 `DEMO_UI_AUTO_AUTH=true` 仅让 `/ui` 自动填充演示 Key；**默认 false**，且不削弱接口鉴权。详见 README「公网演示」小节。

## 6. 已入库评测数字（勿外推为 SLA）

以下抄自仓库 JSON，**不是**压测或线上 SLA：

| 来源 | Tool Accuracy | Schema Validity | Safety Gate | Handoff | avg / p95 延迟 |
| --- | ---: | ---: | ---: | ---: | ---: |
| `eval/last_metrics_mock.json`（30 条） | 100% | 100% | 100% | 100% | — |
| `eval/last_metrics_live.json`（`deepseek-chat`，30 条） | 86.67% | 100% | 66.67% | 66.67% | 2021.55 / 4425.86 ms |
| `eval/last_metrics_ollama.json`（`qwen2.5:7b`，30 条） | 63.33% | 96.67% | 66.67% | 50.0% | 3648.34 / 8662.3 ms |

完整归因见 [`docs/eval_report.md`](eval_report.md)。
