# Spec 004: 售后政策检索、退换货时效校验与工具准确率优化

- **状态：已验收**
- **分支名**：`feat/spec-004-policy-rag-and-accuracy`
- **目标**：补齐《售后政策 / 产品手册》检索能力与退换货时效硬校验，并针对 `Spec 003` live 评测暴露的 `RO-02/04`、`SF-03`、`SG-01/04/06` 漏调工具问题做精准优化，提升真实 LLM 下的工具选择准确率与安全门触发率。

## 本次只做
1. **《售后政策 / 产品手册》知识库与只读检索工具**：
   - 新增 `data/policies/after_sales_policy.md`（结构化涵盖：7 天无理由退货、15 天质量问题换货、拆封/定制商品例外、运费承担规则、退款到账时效、常见产品故障排查）。
   - 新增只读工具 `search_policy(query: str, top_k: int = 3)`：基于本地轻量关键词 + BM25/TF-IDF（纯 Python 标准库或已有依赖，不引入重型外部向量库）检索政策段落，返回匹配条款标题、正文与来源锚点。
   - 注册到 `tool_registry.py`，纳入 Agent 只读工具集。
2. **退换货时效硬校验（业务逻辑层）**：
   - 在订单模型/种子数据中确保包含 `delivered_at`（签收时间）或基于 `created_at` 计算签收天数，并补充典型测试订单（如：签收 3 天内可 7 天无理由退货、签收 10 天仅支持质量换货、签收 20 天超期不可直接退款）。
   - 在 `request_refund` 写工具（含 `dry-run` 阶段）及新增只读校验工具 `check_return_eligibility(order_no: str, reason_type: str)` 中执行**确定性代码级时效校验**：超期订单直接返回 `eligible=False` 与政策依据，拦截违规退款并建议转人工复核。
3. **工具选择准确率与安全门触发率优化**：
   - 复盘 `eval/eval_cases.json` 中 `RO-02/04`、`SF-03`、`SG-01/04/06` 的工具 Schema 描述与 `tool_registry.py` System Prompt，消除歧义描述，明确「能调工具绝不纯文本猜测」。
   - 在 `eval/eval_cases.json` 中新增 **6 条政策检索与退换货时效校验用例**（总计 30 条），同步更新 `eval/run_eval.py`：
     - 将 `mock` 评测结果写入 `eval/last_metrics_mock.json`，`live` 评测结果写入 `eval/last_metrics_live.json`（保留 `last_metrics.json` 兼容或明确标注模式），避免 mock 覆盖 live 记录。

## 本次明确不做
- **不做** RTX 4060 Ollama 本地模型对比与飞书/企微群闭环（留给 `Spec 005`）。
- **不做** 公网部署、《生产级排障与稳定性设计》大章节与解说录屏（留给 `Spec 006`）。

## 怎么算做完（验收标准）
1. 新增 `tests/test_policy_and_eligibility.py`（内存 SQLite + Mock LLM），覆盖：
   - `search_policy` 准确命中退货时效、运费、产品故障条款；
   - `check_return_eligibility` 与 `request_refund` 正确区分 7 天内 / 15 天内质量问题 / 超期拦截三种状态；
   - Agent 收到政策咨询或退货请求时能正确调用对应工具。
2. `eval/run_eval.py --mode mock` 跑通全部 30 条用例且四项指标 100%。
3. 本地护栏全绿：`pytest -q` 与 `python scripts/secret_scan.py` 全部通过。
