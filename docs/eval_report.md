# SupportOps-Agent 评测报告

> **诚实标注**：下表保留「24 条基线 → 24 条 Prompt 调优 → 30 条 Spec 004」演进对比；live 数据来自真实 `deepseek-chat` 实测（含 2026-12-12 与 Spec 004 验收复测）。**未编造** token 成本或未测量的延迟数字。  
> mock = ScriptedLLM + 内存 SQLite；live = `.env` 中 OpenAI-compatible 端点。  
> Spec 004 live 指标见入库文件 [`eval/last_metrics_live.json`](../eval/last_metrics_live.json)。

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
```

> 自动跑评测会更新 `eval/last_metrics_{mock|live}.json`、兼容镜像 `eval/last_metrics.json`，以及 `docs/eval_last_run.md`；本文件为人工整理的对比报告，请勿用单次自动输出直接覆盖对比结论。
