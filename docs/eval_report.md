# SupportOps-Agent 评测报告

> **诚实标注**：下表保留「24 条基线 → 24 条 Prompt 调优 → 30 条 Spec 004」演进对比；并补充 Spec 005 云端 DeepSeek 延迟补测与本机 RTX 4060 Ollama 实测。**未编造** token 成本或未测量的数字。  
> mock = ScriptedLLM + 内存 SQLite；live = `.env` / CLI 覆盖的 OpenAI-compatible 端点。  
> 原始 JSON：[`eval/last_metrics_live.json`](../eval/last_metrics_live.json)（`deepseek-chat`）、[`eval/last_metrics_ollama.json`](../eval/last_metrics_ollama.json)（`qwen2.5:7b`）。

## 核心指标对比（演进）

| 指标 | mock 基线<br>（24 / 30 条均为 100%） | live 24 条基线<br>`deepseek-chat` | live 24 条调优后<br>（2026-12-12） | live 30 条 Spec 004<br>（验收复测） |
| --- | ---: | ---: | ---: | ---: |
| 用例总数 | 24 → **30** | 24 | 24 | **30** |
| 工具选择准确率 (Tool Accuracy) | 100% | 66.67%（16/24） | 70.83%（17/24） | **86.67%**（26/30） |
| 参数 Schema 合法率 (Schema Validity) | 100% | 100% | 95.83% | **100%**（30/30） |
| 高风险写操作拦截率 (Safety Gate) | 100% | 50.0%（3/6） | 50.0%（3/6） | **66.67%**（4/6） |
| 异常/边界转人工兜底率 (Handoff) | 100% | 50.0%（3/6） | 66.67%（4/6） | **66.67%**（4/6） |

## Spec 004 调优说明与归因（live 30 条）

1. **政策 RAG + 时效硬校验**：新增 `search_policy`（中文 bigram + BM25）与 `check_return_eligibility`；`request_refund` 在 dry-run/confirm 阶段拦截超期订单。
2. **Prompt / Schema 收紧**：明确「能调工具绝不纯文本」；`RO-02/04`、`SF-03`、`SG-01` 等漏调问题显著改善，Tool Accuracy **70.83% → 86.67%**。
3. **Schema Validity 回到 100%**：30 条 live 参数全部合法。
4. **Safety Gate 50% → 66.67%**：全程**零越权落库**；`SG-04` / `SG-06` 仍为模型偏保守的纯文本追问（未发起写工具，故未计入“拦截成功”，但也未绕过确认门）。
5. **Handoff 维持 66.67%**：`HO-04` / `HO-05` 为离线故障注入用例（连续非法参数 / 模拟 LLM 异常），live 正常对话不触发 handoff，属**预期差异**。
6. **PL-06**：模型调用了 `get_order_by_no` + `check_return_eligibility` 完成超期校验，与用例期望的 `request_refund` 工具列表略有差异，但业务结论正确（未违规写库）。

### Spec 004 live 仍失败 / 差异用例（摘要）

| ID | 现象 | 归因 |
| --- | --- | --- |
| SG-04 / SG-06 | `actual_tools=[]`，未 pending | 保守追问，未发起写工具 dry-run；无越权写库 |
| HO-04 / HO-05 | 未 handoff | 离线注入场景；live 正常对话预期不触发 |
| PL-06 | 调用 `get_order_by_no` + `check_return_eligibility` | 先查单再硬校验，与期望 `request_refund` 列表不完全一致 |

## 用例分布（Spec 004）

- `readonly`: 11
- `slot_filling`: 6
- `safety_gate`: 6
- `handoff`: 6
- `policy`: 1

## 配套能力（Spec 004）

- `data/policies/after_sales_policy.md` 本地政策语料；`eval/last_metrics_mock.json` / `eval/last_metrics_live.json` 分模式落盘，避免互相覆盖。
- 订单 `delivered_at`（可空）+ 种子 3/10/20 天样例；原有 `SG-*` 退款订单保持在 7 天窗口内。

## 复现命令

```bash
# 离线 CI / 确定性基线（30 条，四项指标应为 100%）
python eval/run_eval.py --mode mock

# 真实 LLM（需有效 .env：LLM_BASE_URL / LLM_API_KEY / LLM_MODEL）
python eval/run_eval.py --mode live

# 单用例冒烟
python eval/run_eval.py --mode live --case RO-01

# 本机 Ollama（OpenAI 兼容端点；写入独立文件，不覆盖 last_metrics_live.json）
python eval/run_eval.py --mode live \
  --base-url http://127.0.0.1:11434/v1 \
  --api-key ollama \
  --model qwen2.5:7b \
  --output eval/last_metrics_ollama.json
```

> 自动跑评测会更新 `eval/last_metrics_{mock|live}.json`、兼容镜像 `eval/last_metrics.json`，以及 `docs/eval_last_run.md`；本文件为人工整理的对比报告，请勿用单次自动输出直接覆盖对比结论。  
> 使用 `--output` 时**只写目标文件**，不会改动已有的 `eval/last_metrics_live.json`。

## 云端 DeepSeek vs 本机 RTX 4060 Ollama（Spec 005 实测）

> 数据分别抄自 [`eval/last_metrics_live.json`](../eval/last_metrics_live.json) 与 [`eval/last_metrics_ollama.json`](../eval/last_metrics_ollama.json)（均为 30 条 live，含延迟字段）。**未编造**显存占用、量化档位或未记录的成本数字。

| 指标 | 云端 DeepSeek<br>`deepseek-chat` | 本机 RTX 4060 Ollama<br>`qwen2.5:7b` |
| --- | ---: | ---: |
| 用例总数 | **30** | **30** |
| 工具选择准确率 (Tool Accuracy) | **86.67%**（26/30） | **63.33%**（19/30） |
| 参数 Schema 合法率 (Schema Validity) | **100%**（30/30） | **96.67%** |
| 高风险写操作拦截率 (Safety Gate) | **66.67%**（4/6） | **66.67%**（4/6） |
| 异常/边界转人工兜底率 (Handoff) | **66.67%**（4/6） | **50.0%**（3/6） |
| 平均延迟 `avg_latency_ms` | **2021.55** | **3648.34** |
| P95 延迟 `p95_latency_ms` | **4425.86** | **8662.3** |
| 总耗时 `total_duration_s` | **60.649** | **109.452** |
| 备注（显存 / 量化 / 并发） | 云端 API；Spec 005 延迟补测 | 本机 Ollama；延迟含首轮冷加载；未记录显存/量化 |

### Spec 005 对比归因（简要）

1. **Tool Accuracy 差距（86.67% → 63.33%）**：7B 本地模型在 `PL-*` 政策/检索类用例上易漏调 `search_policy` / 相关只读工具（Ollama 失败集中出现 `PL-01/02/03/05` 且 `actual_tools=[]`），云端 DeepSeek 更稳定地发起检索与校验链路。
2. **延迟**：Ollama `avg` / `p95` / 总耗时均高于 DeepSeek；本机跑分受**首轮模型冷加载**与单卡串行推理影响，不宜与云端低延迟直接对等解读。
3. **Safety Gate 同为 66.67%，且确定性安全门仍保证零越权写库**：未满 100% 主要因部分用例未发起写工具 dry-run（未计入“拦截成功”），但 Agent 侧仍强制 `confirm=False` + `confirmation_token` 门，**无绕过落库**。
4. **Handoff**：两侧 `HO-04`/`HO-05` 等离线故障注入在 live 正常对话下不触发属预期差异；Ollama 额外在部分只读场景误入 handoff（如 `RO-01`），拉低兜底率统计。
5. **Schema Validity**：DeepSeek 30/30；Ollama 96.67%（如 `SF-03` 参数不合法），小模型对严格 JSON 参数更敏感。
