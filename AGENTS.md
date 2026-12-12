# AGENTS.md — SupportOps-Agent 工程协作规范

## 1. 核心工作流
- **单任务单分支**：所有改动必须在 `docs/specs/` 对应分支上完成，严禁直接在 `main` 提交。
- **先计划后动手**：开始编码前，必须先阅读对应 Spec 并输出简洁执行计划，经确认后再执行。
- **测试驱动（TDD）**：先写失败测试，再写实现，最后跑通全部本地护栏。

## 2. 技术与安全红线
- **数据层兼容**：生产环境使用 SQLAlchemy 2.0 对接 MySQL 8.0（`DATABASE_URL`）；`pytest` 单元测试默认使用内存 SQLite（`sqlite:///:memory:`），确保离线秒跑、不依赖本机 MySQL 服务。
- **写操作安全门**：所有涉及落库/高风险变更的 Agent 工具默认走 `confirm=False`（`dry_run` 预演模式），严禁绕过 `confirmation_token` 校验直接修改数据。
- **密钥零泄露**：严禁在代码、测试、日志或文档中硬编码真实 API Key、数据库密码或连接串；所有敏感配置通过 `.env` 注入并在 `.env.example` 留占位符。
- **进程清理**：若本地测试启动了后台临时进程，汇报前必须清理完毕。

## 3. 交付前必跑护栏
每次提交或申请合并前，必须运行并确认以下两项全部通过：
1. `pytest -q`
2. `python scripts/secret_scan.py`

## 4. 踩坑与决策记录
- MySQL 兼容：所有 `String` 列必须显式长度；长文本用 `Text`（避免 SQLite 通过、MySQL 建表失败）。
- 安全门：`confirmation_token` 绑定 `tool_name + key_params` 指纹，成功落库后一次性消费；跨工具或改参复用一律拒绝。
- 单测 DB：`sqlite:///:memory:` + `StaticPool`，保证同连接共享 schema。