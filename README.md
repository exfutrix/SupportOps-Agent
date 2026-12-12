# SupportOps-Agent

面向客服场景的 **Tool Calling Agent**：只读查单/工单、多轮槽位补全、高风险写操作（建单/升级/退款）默认 Dry-Run + 人工确认门，异常与边界请求转人工兜底。配套离线量化评测、`MySQL 8.0` Docker Compose 编排，以及单文件 `/ui` 演示页。

## 架构

```mermaid
flowchart LR
  UI["/ui 演示页"] --> API["FastAPI\nX-API-Key"]
  API --> Orch["AgentOrchestrator"]
  Orch --> LLM["OpenAI-compatible LLM"]
  Orch --> Tools["Read / Write Tools"]
  Tools --> Gate["confirmation_token\nDry-Run 安全门"]
  Gate --> DB[(MySQL 8.0)]
  Orch --> Handoff["handoff_to_human"]
  Eval["eval/run_eval.py\nmock | live"] -.-> Orch
```

## 工具安全分级

| 级别 | 工具 | 默认行为 |
| --- | --- | --- |
| Read | `get_order_by_no` / `list_customer_tickets` / `get_ticket_detail` | 直接查询，无落库副作用 |
| Write | `create_ticket` / `escalate_ticket` / `request_refund` | **强制 `confirm=False` 预演**，返回 `pending_confirmation`；需 `POST /api/v1/confirm` 携带一次性 `confirmation_token` 才落库 |
| Handoff | `handoff_to_human` | 返回 `handoff=True` 并写审计，不执行写库 |

Agent / LLM **无法**自行传入 `confirm=True` 或复用跨工具 token 绕过安全门。

## 评测指标摘要

> **诚实标注**：mock 为离线确定性基线；live 为 `deepseek-chat` 于 **2026-12-12** 的两次实测（调优前 / System Prompt 调优后）。**未编造**延迟或成本。Safety Gate live 的 50% 表示部分用例未发起写工具；**全程无越权落库**。`HO-04`/`HO-05` 为离线故障注入，live 不触发 handoff 属预期差异。

| 指标 | mock 基线 | live 调优前 | live 调优后（2026-12-12） |
| --- | ---: | ---: | ---: |
| Tool Accuracy | 100% | 66.67% | **70.83%** |
| Schema Validity | 100% | 100% | 95.83% |
| Safety Gate Interception | 100% | 50.0% | 50.0% |
| Handoff Fallback | 100% | 50.0% | **66.67%** |

```bash
# 离线 CI / 基线
python eval/run_eval.py --mode mock

# 真实 LLM（需配置 .env 中 LLM_*；结果以当次运行为准）
python eval/run_eval.py --mode live
```

完整归因与失败用例见 [`docs/eval_report.md`](docs/eval_report.md)。

## 快速开始

### 本地（开发 / 单测）

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate
pip install -e ".[dev]"
cp .env.example .env   # 填入占位配置，勿提交真实密钥
pytest -q
python scripts/secret_scan.py
```

### Docker Compose（API + MySQL 8.0）

依赖：`pymysql` + `cryptography`（已写入 `pyproject.toml`，避免 MySQL 8.0 `caching_sha2_password` 握手失败）。

1. 复制 `.env.example` 为 `.env`，填写 `MYSQL_*`、`SUPPORTOPS_API_KEY`、可选 `LLM_*`。
2. 启动：

```bash
docker compose up --build -d
```

- API 仅绑定本机：`127.0.0.1:8000` → 容器 `8000`
- MySQL **3306 不对外映射**，仅 `supportops-api` 容器内网访问
- `mysql` 使用 `mysqladmin ping` **真探活**；API 在 `service_healthy` 后启动，自动建表并幂等 `seed_demo_data()`

演示页：<http://127.0.0.1:8000/ui>（页面本身免鉴权；调用 API 仍需填写 X-API-Key）

健康检查：

```bash
curl http://127.0.0.1:8000/health
```

### API 示例

```bash
# 对话（可省略 session_id，由服务端生成）
curl -s http://127.0.0.1:8000/api/v1/chat \
  -H "Content-Type: application/json" \
  -H "X-API-Key: $SUPPORTOPS_API_KEY" \
  -d '{"message":"请查询订单 ORD-DEMO-1001","customer_uid":"CUST-DEMO-001"}'

# 人工确认写操作
curl -s http://127.0.0.1:8000/api/v1/confirm \
  -H "Content-Type: application/json" \
  -H "X-API-Key: $SUPPORTOPS_API_KEY" \
  -d '{"session_id":"<sid>","confirmation_token":"<token>","approve":true}'
```

## 仓库结构（要点）

- `src/supportops/` — 领域模型、工具、Agent、FastAPI
- `eval/` — 24 条用例 + `run_eval.py`
- `tests/` — 内存 SQLite + Mock LLM，不依赖本机 Docker/MySQL
- `Dockerfile` / `docker-compose.yml` — 生产向本地编排
- `docs/specs/` — 分 Spec 分支交付说明

## 本地护栏

合并前必须通过：

1. `pytest -q`
2. `python scripts/secret_scan.py`
