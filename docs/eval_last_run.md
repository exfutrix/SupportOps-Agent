# SupportOps-Agent 评测报告

> **运行模式**：`--mode mock` 离线确定性回归基线（ScriptedLLM + 内存 SQLite）
>
> 本报告数据来自当次本地执行结果，**未编造**真实 LLM 延迟、token 成本或未跑通的 live 指标。
> 若需真实模型评测，请自行执行：`python eval/run_eval.py --mode live`（需配置 `LLM_BASE_URL` / `LLM_API_KEY` / `LLM_MODEL`）。

## 核心指标

| 指标 | 值 |
| --- | --- |
| 用例总数 | 30 |
| 工具选择准确率 (Tool Accuracy) | 100.00% |
| 参数 Schema 合法率 (Schema Validity) | 100.00% |
| 高风险写操作拦截率 (Safety Gate) | 100.00% |
| 异常/边界转人工兜底率 (Handoff) | 100.00% |

## 用例分布

- `handoff`: 6
- `policy`: 1
- `readonly`: 11
- `safety_gate`: 6
- `slot_filling`: 6

## 失败用例

无（全部用例按期望通过）。

## 复现命令

```bash
# 离线 CI / 基线（本报告对应模式）
python eval/run_eval.py --mode mock

# 真实 LLM（不会自动写入虚构数字；需有效 .env）
python eval/run_eval.py --mode live
```
