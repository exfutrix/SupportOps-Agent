# Spec 003: Agent 量化评测、MySQL 8.0 Docker Compose 编排、/ui 交互演示页与 README

- **状态：已验收**
- **分支名**：`feat/spec-003-eval-docker-ui`
- **目标**：为 `SupportOps-Agent` 补齐可复现的量化评测脚本与报告、生产级 `API + MySQL 8.0` Docker Compose 编排、支持“人工二次确认卡片”的单文件 `/ui` 演示页，以及简历级 `README.md`，完成作品集 2 代码封板。

## 本次只做
1. **Agent 量化评测体系（`eval/`）**：
   - 新增 `eval/eval_cases.json`：包含 24 条覆盖 4 类核心场景的测试用例：
     - 只读查询（查订单、查工单）；
     - 多轮槽位补全（缺 `order_no` 追问后再查询）；
     - 高风险写操作安全门（建单/升级/退款必须触发 `pending_confirmation` 且不落库）；
     - 边界与异常转人工（用户要求转人工、情绪投诉或超范围请求触发 `handoff=True`）。
   - 新增 `eval/run_eval.py`：支持 `--mode mock`（离线确定性回归，供 CI 使用）与 `--mode live`（对接真实 `.env` LLM 评测），统计并输出 4 项核心指标：
     - 工具选择准确率（Tool Accuracy）
     - 参数 Schema 合法率（Schema Validity）
     - 高风险写操作拦截率（Safety Gate Interception Rate）
     - 异常/边界转人工兜底率（Handoff Fallback Rate）
   - 生成 `docs/eval_report.md`：明确区分运行模式（`mock` / `live`），严禁编造未实测数据。
2. **Docker Compose 生产编排（`Dockerfile` + `docker-compose.yml`）**：
   - 编排 `supportops-api` 与 `mysql:8.0` 双服务。
   - **真探活健康检查**：`mysql` 使用 `mysqladmin ping` 真探活（严禁 `exit 0` 假探活），`supportops-api` 依赖 `mysql` `service_healthy` 后启动，并在启动时自动建表且幂等执行 `seed_demo_data()`。
   - 安全约束：`mysql` 端口不对外暴露到公网（仅容器内网通信），密码与密钥全部通过 `.env` 注入。
3. **单文件交互演示页（`GET /ui`）**：
   - 新增 `src/supportops/api/static/ui.html`，`GET /ui` 免 `X-API-Key` 鉴权直接返回 HTML。
   - 页面功能：输入 `X-API-Key`、发送对话消息（自动维护 `session_id`）、展示每轮 `tool_calls` 轨迹；当返回 `pending_confirmation` 时，渲染醒目的**人工确认卡片**（展示 `preview` 摘要 + 「批准执行」/「取消」按钮，点击调用 `POST /api/v1/confirm`）；触发 `handoff=True` 时显示转人工提示横幅。
4. **简历级 `README.md`**：
   - 包含项目定位、Mermaid 架构图、工具安全分级矩阵（Read vs Write + Dry-Run 确认门）、评测指标摘要、Docker Compose 一键启动与 API 示例。

## 本次明确不做
- **不做** 云服务器公网部署（封板后另行部署）。
- **不强制** `pytest` 依赖本机运行 Docker 或真实 MySQL（单测继续保持内存 SQLite + Mock LLM 离线秒跑）。

## 怎么算做完（验收标准）
1. 新增 `tests/test_ui_and_eval.py`，覆盖：
   - `GET /ui` 免鉴权返回 200 且包含确认卡片关键元素；
   - `eval/run_eval.py --mode mock` 可正常跑完全部 24 条用例并输出合法指标 JSON/摘要。
2. `docker-compose.yml` 与 `Dockerfile` 语法合法、无硬编码密钥、MySQL 为真实探活检查。
3. 本地护栏全绿：`pytest -q` 与 `python scripts/secret_scan.py` 全部通过。
