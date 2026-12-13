# Spec 006: 生产级排障与稳定性设计、公网演示适配与解说脚本

- **状态：已验收**
- **分支名**：`feat/spec-006-stability-docs-and-demo`
- **目标**：补齐手册封板所需的最后三项仓库交付物：《生产级排障与稳定性设计》、面向面试官的公网 `/ui` 演示体验适配（不削弱默认生产鉴权），以及 2.5 分钟解说视频脚本与二维码占位。

## 本次只做
1. **《生产级排障与稳定性设计》文档化**：
   - 在 `README.md` 新增独立章节《生产级排障与稳定性设计》（或在 `docs/production_troubleshooting.md` 详写并在 `README.md` 提炼核心索引），严格基于仓库**已实现机制**撰写（严禁编造未实现的架构或压测数字）：
     - **依赖探活与启动顺序**：MySQL 8.0 `mysqladmin ping` 健康检查与服务依赖编排；
     - **写操作防误触与幂等保护**：编排层强制 `confirm=False`、一次性且绑定参数哈希的 `confirmation_token`、`dry-run` 预演拦截与退换货时效硬校验；
     - **LLM 超时与弱模型兜底**：`>=60s` 超时控制、Pydantic Schema 强校验拦截非法参数、异常自动降级 `handoff_to_human`；
     - **外部通知静默降级**：IM Webhook 网络超时/失败不影响主业务提交，且日志脱敏 Webhook URL；
     - **本地与 CI 安全护栏**：`pytest` 全离线单测 + `secret_scan.py` 防密钥泄漏。
2. **公网演示部署与 `/ui` 体验适配**：
   - 在配置与启动脚本中支持通过环境变量 `APP_HOST`（默认保持 `127.0.0.1`，容器或 Cloudflare Tunnel 演示时可设为 `0.0.0.0`）控制监听地址。
   - 解决面试官打开 `/ui` 需手动填 `X-API-Key` 的体验断点：新增显式开关 `DEMO_UI_AUTO_AUTH`（默认 `false`，生产不开启）；仅当 `DEMO_UI_AUTO_AUTH=true` 时，`/ui` 页面可自动携带后端配置的演示 Key 发起请求，并在页面顶部显示「公开演示模式」提示条；`/api/v1/*` 接口层依然强制校验 `X-API-Key`，不削弱 API 鉴权。
   - 更新 `.env.example` 与 `README.md` 的公网部署说明（适配 Cloudflare Tunnel，预留公网演示地址与 2.5 分钟解说视频/二维码占位）。
3. **2.5 分钟解说视频脚本**：
   - 新增 `docs/demo_script.md`，按「30s 业务痛点与架构 → 60s 安全门与政策校验实操 → 30s 云端 vs RTX 4060 Ollama 评测对比 → 30s 飞书卡片与排障设计」拆分 2.5 分钟录屏分镜脚本。

## 本次明确不做
- **不做** 实际公网域名绑定、录屏剪辑与二维码图片生成（合并后由人工完成并按需补链）。
- **不做** 破坏现有 `/api/v1/*` 鉴权契约的改动。

## 怎么算做完（验收标准）
1. 新增 `tests/test_demo_mode_and_config.py`：
   - 验证默认配置下 `APP_HOST=127.0.0.1`、`DEMO_UI_AUTO_AUTH=false`，`/ui` 不泄露或注入任何 Key，`/api/v1/*` 无 Key 返回 401；
   - 验证开启 `DEMO_UI_AUTO_AUTH=true` 时 `/ui` 正确渲染演示提示条与自动鉴权配置，且 `/api/v1/*` 鉴权护栏依然生效。
2. 本地护栏全绿：`pytest -q` 与 `python scripts/secret_scan.py` 全部通过。
