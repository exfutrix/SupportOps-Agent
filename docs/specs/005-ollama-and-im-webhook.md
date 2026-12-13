# Spec 005: Ollama 本地模型对比评测与飞书/企业微信群内闭环

- **状态：已验收**
- **分支名**：`feat/spec-005-ollama-and-im-webhook`
- **目标**：补齐手册要求的「RTX 4060 本地 Ollama 模型 vs 云端 DeepSeek」量化对比能力，以及「飞书 / 企业微信群 Webhook 通知与工单状态闭环」，同时保持单测零外部依赖。

## 本次只做
1. **评测脚本支持延迟统计与多模型对比（Ollama 兼容）**：
   - 增强 `eval/run_eval.py`：
     - 支持 `--base-url`、`--model`、`--api-key`、`--output` 命令行覆盖参数（未传时回退 `.env`），方便不改 `.env` 直接指向本机 Ollama OpenAI 兼容端点（`http://127.0.0.1:11434/v1`）。
     - 统计并输出单次评测的耗时指标：`avg_latency_ms`、`p95_latency_ms`、`total_duration_s`，以及 `model` 字段。
     - 当 `--output` 指定路径时写入指定 JSON（例如 `eval/last_metrics_ollama.json`），避免覆盖 `eval/last_metrics_live.json`。
   - 确认 `config.py` / `llm_client.py` 允许本机 `http://127.0.0.1:11434/v1`（Ollama 本地端点，`api_key` 可为 `ollama` 占位）通过校验，不误判为示例占位符。
2. **飞书 / 企业微信群 Webhook 通知闭环**：
   - 新增 `src/supportops/integrations/im_webhook.py`：
     - 支持飞书（`feishu`）与企业微信（`wecom`）自定义机器人 Webhook 卡片/Markdown 消息格式化与发送（纯标准库或现有 `httpx`，带超时与失败降级，不阻塞主业务）。
     - 通过 `.env` 配置：`IM_WEBHOOK_PROVIDER`（`feishu` | `wecom` | `disabled`，默认 `disabled`）、`IM_WEBHOOK_URL`（默认空）。
   - 在核心业务闭环节点接入通知：
     - 写操作进入 `pending_confirmation`（待人工审批卡片，含操作摘要、`confirmation_token` 摘要与审批指引）；
     - 写操作在 `POST /api/v1/confirm` 确认执行成功或取消后推送结果回执；
     - 触发 `handoff_to_human` 转人工时推送告警通知（含会话 ID、客户信息、转人工原因）。
   - 提供演示/验证脚本或 CLI 入口（如 `python scripts/demo_im_notify.py --dry-run`），支持离线预览推送 Payload。
3. **文档占位预留**：
   - 更新 `.env.example` 补充 `IM_WEBHOOK_PROVIDER` 与 `IM_WEBHOOK_URL` 占位。
   - 在 `docs/eval_report.md` 预留「云端 DeepSeek vs 本机 RTX 4060 Ollama」对比表模板（实测数据待本机跑完 Ollama 后填入，严禁编造）。

## 本次明确不做
- **不做** 公网部署、《生产级排障与稳定性设计》大章节与解说录屏（留给 `Spec 006`）。
- **不做** 飞书/企微双向回调公网验签服务（仅做安全、可验证的群 Webhook 通知闭环 + `/ui` 确认联动）。

## 怎么算做完（验收标准）
1. 新增 `tests/test_ollama_and_im_webhook.py`（全离线 Mock，不连真实 Ollama 或外网 Webhook）：
   - 验证 `run_eval.py` 输出包含 `avg_latency_ms`、`p95_latency_ms`、`model`，且 `--output` 正确写文件、不误拦 `127.0.0.1:11434`。
   - 验证飞书与企微 Payload 格式化正确；验证 `pending_confirmation`、`/confirm`、`handoff_to_human` 三个节点均触发通知，且 Webhook 网络异常时静默降级不影响主流程。
2. 本地护栏全绿：`pytest -q` 与 `python scripts/secret_scan.py` 全部通过。
