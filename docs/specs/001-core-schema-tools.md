# Spec 001: 核心 MySQL 业务表、工单状态机与带安全确认门的 Agent 工具层

- **状态：已验收**
- **分支名**：`feat/spec-001-core-schema-tools`
- **目标**：搭建 `SupportOps-Agent` 工程骨架，落地 4 张核心业务表、幂等工单状态机，以及区分“只读放行 / 高风险写操作二次确认（dry-run）”的标准化工具层，并跑通本地自动化护栏。

## 本次只做
1. **工程骨架与护栏**：
   - 初始化 Python 项目（`pyproject.toml`、`src/supportops/`、`tests/`、`.env.example`、`AGENTS.md`）。
   - 配置 `scripts/secret_scan.py`（扫描硬编码 API Key / 数据库密码）与基础 `.github/workflows/ci.yml`（跑 `pytest` + `secret_scan`）。
2. **数据层（MySQL 兼容 + 单测零依赖）**：
   - 使用 SQLAlchemy 2.0 定义 `customers`、`orders`、`tickets`、`audit_logs` 四张表。
   - 生产环境通过 `DATABASE_URL` 连接 MySQL 8.0（`mysql+pymysql://...`）；单元测试默认使用内存 SQLite（`sqlite:///:memory:`），保证 CI 离线秒跑。
   - 提供 `seed_demo_data()` 脚本，一键写入脱敏演示客户、订单与历史工单。
3. **工单领域逻辑与状态机**：
   - 实现 `TicketService`：
     - **幂等建单**：相同 `idempotency_key` 重复提交时返回已存在工单，不产生脏数据。
     - **状态机约束**：明确定义合法状态流转（如 `CLOSED` 不可直接回退为 `OPEN`），非法流转抛出明确的领域异常。
     - **审计日志**：任何写操作自动写入 `audit_logs`。
4. **Agent 工具层与安全确认门（Human-in-the-Loop）**：
   - 使用 Pydantic 定义严格的入参 Schema，输出统一结构化 JSON（`ok`, `data`, `requires_confirmation`, `preview`, `error`）。
   - **只读工具（直接执行）**：`get_order_by_no`、`list_customer_tickets`、`get_ticket_detail`。
   - **写入/高风险工具（强制安全门）**：`create_ticket`、`escalate_ticket`、`request_refund`：
     - 默认 `confirm=False`（`dry_run` 模式）：**不修改数据库**，返回 `requires_confirmation=True`、操作影响摘要 `preview` 及一次性 `confirmation_token`。
     - 仅当传入有效 `confirmation_token` 且 `confirm=True` 时才真正落库并写入 `audit_logs`；无效或过期 token 直接拒绝。

## 本次明确不做
- **不做** LLM 对话循环、Prompt 编排与 FastAPI 接口（留给 `Spec 002`）。
- **不做** 前端页面、量化评测脚本与 Docker Compose 部署（留给 `Spec 003`）。
- **不强制** `pytest` 依赖本机运行真实 MySQL 服务。

## 怎么算做完（验收标准）
1. 新增 `tests/test_models_and_sm.py`，覆盖：
   - 4 张表创建与 `seed_demo_data()` 正常执行；
   - 相同 `idempotency_key` 重复建单返回同一条记录（数据库仅 1 条）；
   - 非法状态流转（如 `CLOSED -> IN_PROGRESS`）被状态机拦截。
2. 新增 `tests/test_tools_safety.py`，覆盖：
   - 只读工具直接返回订单/工单数据；
   - 写工具在 `confirm=False` 时不写入数据库，且返回 `requires_confirmation=True` 与 `confirmation_token`；
   - 传入错误 token 被拒绝；传入正确 token 且 `confirm=True` 后成功落库并生成 `audit_logs` 记录。
3. 本地护栏全绿：`pytest -q` 与 `python scripts/secret_scan.py` 全部通过。
