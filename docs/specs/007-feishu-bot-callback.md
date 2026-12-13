# Spec 007: 飞书群 @机器人 双向对话回调

- **状态：已验收**
- **分支名**：`feat/spec-007-feishu-bot-callback`
- **目标**：打通飞书群内 `@机器人` 查单与工单流转的双向闭环，满足第 5 周真实群内对话验收要求。

## 本次只做
1. **新增飞书事件回调接口 `POST /api/v1/im/feishu/events`**：
   - 支持飞书开放平台 `url_verification` 校验（原样返回 `{"challenge": ...}`，当配置了 `FEISHU_VERIFICATION_TOKEN` 时做校验）。
   - 处理 `im.message.receive_v1` 事件：
     - 解析文本消息并剥离 `@_user_1` 等提及占位符；
     - 基于 `event_id` 做内存幂等去重（防止飞书重试导致重复回复或重复建单）；
     - 以 `feishu:{chat_id}:{open_id}` 作为 `session_id` 调用现有 Agent 编排层（保留完整安全门：写操作仍进 `pending_confirmation`，不绕过人工确认）；
     - 调用飞书 Open API（`tenant_access_token` + 回复消息接口）将 Agent 回复发回原群聊。
2. **配置与安全**：
   - `.env.example` 新增 `FEISHU_APP_ID`、`FEISHU_APP_SECRET`、`FEISHU_VERIFICATION_TOKEN`（默认留空）。
   - 该接口豁免 `X-API-Key`（由飞书平台直连，通过 `FEISHU_VERIFICATION_TOKEN` 鉴权），不影响 `/api/v1/*` 其余接口的 `X-API-Key` 强制校验。
   - 飞书 API 调用超时或未配置凭证时安全降级、记录脱敏日志。
3. **文档更新**：
   - 在 `README.md` 补充飞书应用创建、事件订阅回调地址配置与群内 `@机器人` 测试步骤。

## 本次明确不做
- **不做** 飞书事件加密解密（`Encrypt Key` 留空即可，满足个人演示与验收）。
- **不做** 企微双向 XML 回调（二选一走通飞书即可）。

## 怎么算做完（验收标准）
1. 新增 `tests/test_feishu_callback.py`（全离线 Mock，不连真实飞书服务器）：
   - 验证 `url_verification` 正确返回 `challenge` 且校验 token；
   - 验证 `im.message.receive_v1` 剥离 `@` 提及、调用编排层并触发飞书回复；
   - 验证相同 `event_id` 重复推送时幂等忽略，不重复执行；
   - 验证 `/api/v1/*` 其他接口仍强制 `X-API-Key`。
2. 本地护栏全绿：`pytest -q` 与 `python scripts/secret_scan.py` 全部通过。
