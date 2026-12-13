# SupportOps-Agent

面向客服场景的 **Tool Calling Agent**：只读查单/工单、多轮槽位补全、高风险写操作（建单/升级/退款）默认 Dry-Run + 人工确认门，异常与边界请求转人工兜底。配套离线量化评测、`MySQL 8.0` Docker Compose 编排，以及单文件 `/ui` 演示页。

**生产级排障与稳定性设计**（依赖探活、写操作安全门、LLM 超时与 handoff、IM 静默降级、本地护栏）见 [`docs/production_troubleshooting.md`](docs/production_troubleshooting.md)。2.5 分钟解说分镜见 [`docs/demo_script.md`](docs/demo_script.md)。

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
| Read | `get_order_by_no` / `list_customer_tickets` / `get_ticket_detail` / `search_policy` / `check_return_eligibility` | 直接查询或本地政策检索 / 时效硬校验，无落库副作用 |
| Write | `create_ticket` / `escalate_ticket` / `request_refund` | **强制 `confirm=False` 预演**，返回 `pending_confirmation`；超期退款在 dry-run 即拦截；需 `POST /api/v1/confirm` 携带一次性 `confirmation_token` 才落库 |
| Handoff | `handoff_to_human` | 返回 `handoff=True` 并写审计，不执行写库 |

Agent / LLM **无法**自行传入 `confirm=True` 或复用跨工具 token 绕过安全门。

## 评测指标摘要

> **诚实标注**：保留「24 条基线 → 24 条调优 → 30 条 Spec 004」演进，并补充 Spec 005 云端 vs 本机 Ollama 对比。mock 为离线确定性基线（30 条 100%）。**未编造**未测量的成本/显存数字。Safety Gate 未满 100% 表示部分用例未发起写工具；**确定性安全门仍保证零越权写库**。原始 JSON：[`eval/last_metrics_live.json`](eval/last_metrics_live.json)、[`eval/last_metrics_ollama.json`](eval/last_metrics_ollama.json)。

| 指标 | mock 基线 | live 24 条基线 | live 24 条调优 | live 30 条 Spec 004 |
| --- | ---: | ---: | ---: | ---: |
| Tool Accuracy | 100% | 66.67% | 70.83% | **86.67%** |
| Schema Validity | 100% | 100% | 95.83% | **100%** |
| Safety Gate Interception | 100% | 50.0% | 50.0% | **66.67%** |
| Handoff Fallback | 100% | 50.0% | 66.67% | **66.67%** |

### 云端 DeepSeek vs 本机 RTX 4060 Ollama（Spec 005）

| 指标 | 云端 `deepseek-chat` | 本机 Ollama `qwen2.5:7b` |
| --- | ---: | ---: |
| Tool Accuracy | **86.67%**（26/30） | **63.33%**（19/30） |
| Schema Validity | **100%** | **96.67%** |
| Safety Gate | **66.67%**（4/6） | **66.67%**（4/6） |
| Handoff Fallback | **66.67%**（4/6） | **50.0%**（3/6） |
| `avg_latency_ms` | **2021.55** | **3648.34** |
| `p95_latency_ms` | **4425.86** | **8662.3** |
| `total_duration_s` | **60.649** | **109.452** |

**简要归因**：7B 本地模型在 `PL-*` 易漏调检索工具，拉低 Tool Accuracy；Ollama 延迟受首轮冷加载与单卡串行影响高于云端；两侧 Safety Gate 统计同为 66.67%，但确认门仍保证**零越权写库**。

```bash
# 离线 CI / 基线（30 条）
python eval/run_eval.py --mode mock

# 真实 LLM（需配置 .env 中 LLM_*；结果以当次运行为准）
python eval/run_eval.py --mode live

# 本机 Ollama（独立输出，不覆盖 last_metrics_live.json）
python eval/run_eval.py --mode live \
  --base-url http://127.0.0.1:11434/v1 \
  --api-key ollama \
  --model qwen2.5:7b \
  --output eval/last_metrics_ollama.json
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

- API 主机映射默认仅本机：`127.0.0.1:8000` → 容器 `8000`（容器内 `APP_HOST` 默认 `0.0.0.0`）
- MySQL **3306 不对外映射**，仅 `supportops-api` 容器内网访问
- `mysql` 使用 `mysqladmin ping` **真探活**；API 在 `service_healthy` 后启动，自动建表并幂等 `seed_demo_data()`

演示页：<http://127.0.0.1:8000/ui>（页面本身免鉴权；默认需在页内填写 X-API-Key 才能调 API）

本机不经 Compose 启动：

```bash
# 默认监听 127.0.0.1:8000；可用 APP_HOST / APP_PORT 覆盖
python -m supportops
```

健康检查：

```bash
curl http://127.0.0.1:8000/health
```

### 公网演示（Cloudflare Tunnel 等）

> **占位（合并后由人工补链）**：公网演示 URL → `https://<your-tunnel-host>/ui`；2.5 分钟解说视频 → `https://<video-url>`；二维码 → 见 [`docs/demo_script.md`](docs/demo_script.md)。

1. Compose / 进程设置 `APP_HOST=0.0.0.0`（镜像默认已是）；若需从宿主机外网进容器，将端口映射改为 `0.0.0.0:8000:8000`。
2. 用 Cloudflare Tunnel（或同类）把公网 HTTPS 转到本机 `8000`。
3. **可选**面试官免填 Key：`.env` 设 `DEMO_UI_AUTO_AUTH=true`（默认 `false`）。仅 `/ui` 自动填充 `SUPPORTOPS_API_KEY` 并显示「公开演示模式」提示条；**`/api/v1/*` 仍强制校验 `X-API-Key`**，勿在长期生产环境开启该开关。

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

### 飞书群 @机器人 双向回调（Spec 007）

公网 HTTPS 可达后，可把飞书事件订阅指到本服务，实现群内 `@机器人` 查单 / 工单流转（写操作仍进 `pending_confirmation`，不绕过人工确认）。

1. **创建飞书企业自建应用**（开放平台），开通权限：`im:message` / `im:message.group_at_msg`（按控制台提示勾选收消息、发消息相关能力）。
2. **`.env` 填写**：
   - `FEISHU_APP_ID` / `FEISHU_APP_SECRET`（应用凭证）
   - `FEISHU_VERIFICATION_TOKEN`（事件订阅「Verification Token」；Encrypt Key **留空**，本版本不做加密解密）
3. **事件订阅**：请求地址设为 `https://<公网域名>/api/v1/im/feishu/events`（该路径**豁免** `X-API-Key`，靠 Verification Token 鉴权）。订阅事件 `im.message.receive_v1`；保存时平台会发 `url_verification`，服务原样回 `challenge`。
4. **发布应用并拉入群**，在群内 `@机器人` 提问（如「查询订单 ORD-DEMO-1001」）。服务在 3 秒内先 HTTP 200，再后台编排并调用飞书发消息 API 回复原群。
5. **本地验收**：`pytest -q` 中的 `tests/test_feishu_callback.py` 全离线 Mock，不连真实飞书。

## 仓库结构（要点）

- `src/supportops/` — 领域模型、工具、Agent、FastAPI
- `eval/` — 30 条用例 + `run_eval.py`（`last_metrics_mock.json` / `last_metrics_live.json`）
- `data/policies/` — 售后政策 / 产品手册语料
- `tests/` — 内存 SQLite + Mock LLM，不依赖本机 Docker/MySQL
- `Dockerfile` / `docker-compose.yml` — 生产向本地编排
- `docs/specs/` — 分 Spec 分支交付说明
- `docs/production_troubleshooting.md` — 生产级排障与稳定性设计
- `docs/demo_script.md` — 2.5 分钟解说分镜与公网/二维码占位

## 本地护栏

合并前必须通过：

1. `pytest -q`
2. `python scripts/secret_scan.py`
