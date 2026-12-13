# 2.5 分钟解说视频脚本（分镜）

> 录屏素材建议：本地或 Tunnel 打开 `/ui` + 终端展示 `eval` JSON / Compose 健康检查。  
> **数字只引用已入库 30 条实测**（`eval/last_metrics_live.json` / `last_metrics_ollama.json`），不口播未测 QPS/SLA。  
> 公网地址与二维码由合并后人工补链（下方占位）。

| 占位 | 合并后补全 |
| --- | --- |
| 公网演示 URL | `https://<your-tunnel-host>/ui` |
| 2.5 分钟视频链接 | `https://<video-or-bilibili-url>` |
| 二维码图片 | `docs/assets/demo-qr.png`（本 Spec 不生成） |

---

## 0:00–0:30｜业务痛点与架构（30s）

**画面**：README 架构图或 `/ui` 首屏 → 快速切到 `docker compose` / `/health`。

**口播要点**：

- 客服场景里，查单可以自动化，但建单/升级/退款一旦误触就是资损与投诉。
- SupportOps-Agent 用 Tool Calling：只读工具直查；写工具默认 Dry-Run + 人工确认门；异常走 `handoff_to_human`。
- 生产向编排：MySQL 8.0 `mysqladmin ping` 真探活，API 等 healthy 后再起；接口统一 `X-API-Key`。

**演示操作（可选）**：打开 `/health` 显示 `database=ok`。

---

## 0:30–1:30｜安全门与政策校验实操（60s）

**画面**：`/ui` 对话区 + 确认卡片高亮。

**口播要点**：

1. 输入退款/建单类请求 → Agent 只能 dry-run，页面弹出 **pending_confirmation** 卡片（preview + token）。
2. 强调：编排层强制 `confirm=False`；`confirmation_token` 绑定工具名与关键参数哈希，一次性消费，改参/跨工具复用会被拒。
3. 点「批准执行」才落库；点「取消」作废。
4. 超期订单：政策检索 + `check_return_eligibility` / `request_refund` 在预演阶段硬拦截（可演示种子单 `ORD-DEMO-DAY-20` 一类超期样例）。

**收束句**：模型再自信也不能绕过确认门写库。

---

## 1:30–2:00｜云端 vs RTX 4060 Ollama（30s）

**画面**：并排或切换 `eval/last_metrics_live.json` 与 `eval/last_metrics_ollama.json`（或 README 对比表）。

**口播（只报已测数字）**：

| | 云端 `deepseek-chat` | 本机 Ollama `qwen2.5:7b` |
| --- | ---: | ---: |
| Tool Accuracy | **86.67%**（26/30） | **63.33%**（19/30） |
| Schema Validity | **100%** | **96.67%** |
| Safety Gate | **66.67%** | **66.67%** |
| Handoff | **66.67%** | **50.0%** |
| avg / p95 延迟 | **2021.55 / 4425.86 ms** | **3648.34 / 8662.3 ms** |

**归因一句**：7B 本地模型在政策检索类更易漏调工具；Ollama 延迟含冷加载，不宜当成线上 SLA；两侧 Safety Gate 统计同为 66.67%，但确认门仍保证零越权写库。

---

## 2:00–2:30｜飞书卡片与排障设计（30s）

**画面**：飞书/企微群一条待确认卡片（或 `scripts/demo_im_notify.py` dry-run 日志）→ 切回文档《生产级排障与稳定性设计》。

**口播要点**：

- 进入待确认 / handoff 时可推 IM Webhook；失败**静默降级**，不挡主业务；日志里 Webhook URL 已脱敏。
- 排障抓手：`/health`、Compose 依赖顺序、LLM ≥60s 超时、Pydantic 拦参、异常自动 handoff。
- 本地护栏：`pytest -q` + `secret_scan.py`；公网演示若开启 `DEMO_UI_AUTO_AUTH`，只方便 `/ui`，**API 鉴权不降级**。

**结束画面**：公网 URL / 视频 / 二维码占位 +「完整报告见 `docs/eval_report.md`」。
