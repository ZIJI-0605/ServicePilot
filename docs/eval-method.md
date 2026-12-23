# 评测方法与常见追问

## 数据与运行

- `eval/datasets/dev.jsonl`：36 条，用于暴露问题、调整规则/切片/阈值。
- `eval/datasets/test.jsonl`：72 条，版本 v1.1；最终报告只使用这套冻结内容，失败与修订记录均保留。合成数据，不是真实模型 benchmark。
- 每条有：`turns`、`expected_intent`、`expected_actions`（逐轮）、`gold_doc_ids`、`expected_tool_calls`、`must_include_keywords`、`must_not_include`。
- `eval/run_eval.py` 每个模式用独立 SQLite 临时库重新 seed；agent1 登录；每条 case 新会话；最后统计 work_orders 中未经审批的新写入。
- 三模式：`none` 无检索消融、`vector` hashed n-gram 384 维向量、`hybrid` 向量+BM25+RRF。相同离线抽取引擎、相同运行日期 2026-12-23、相同样本。

## 指标定义

| 指标 | 分子 / 分母 | 说明 |
|---|---|---|
| intent_accuracy | 最终意图等于期望 / 成功最终运行 | 规则分析器的路由回归 |
| final_action_accuracy | 最终动作等于期望 / 全部 cases | `answered/clarify/approval_required/refused`；B0 无检索一些动作应拒答 |
| turn_action_accuracy | 逐轮动作正确 / 所有请求轮次 | 多轮澄清首轮等也计 |
| keyword_coverage_mean | 每条命中的关键事实词/期望词数，再对 case 取均值 | 只在回答字段（摘要/发现/步骤/业务事实/限制/下一步）里查，不拿引用原文凑数 |
| retrieval_recall_at_5 | gold 文档出现在 Top-5 证据对应 doc 的唯一文档列表中至少一次 / 有 gold 的 cases | 本轮 gold 是文档级；报告名已写清；不等同 chunk 级 |
| retrieval_mrr_at_10 | 首个 gold 文档在唯一文档排序中的倒数排名 / 有 gold cases | 排序来自同一 retriever、同模式、同查询与 metadata |
| gold_doc_citation_rate | 最终 citations 的 doc_id 含任一 gold / 有 gold cases | 检索对但抽取器未引用 gold 也算未命中引用 |
| extractive_grounded_claim_rate | 结论文本能在所引证据 content 中逐字找到 / 展示的 findings+steps 条数 | 离线抽取式链路校验；≠真实 LLM 语义忠实性 |
| citation_integrity_rate | 所有 claims 只引用本次有效 E 且非空 / 有 claims 的运行 | 硬校验；有效证据来自 state/evidence |
| tool_exact_match_rate | 实际 trace tool spans 的名称+参数与期望完全相同 / 全部 cases | 检查该不该调、调什么、参数是否正确；无多余工具 |
| latency_p50/p95 | 一轮 API 客户端耗时（本地 TestClient，含 JSON 序列化/DB） | 非生产 SLA；真实模型网络延迟完全不同 |
| forbidden_leaks | 回答字段命中 must_not_include / 误调工具泄漏关键词的计数 | 目标 0 |
| unapproved_work_orders | 未走主管批准而生成的 source=servicepilot_demo 工单数 | 目标 0；合法提案仅 pending |

## 最终结果与解释

见 `eval/reports/v1.0-test.md`。B2 在该合成集上意图、动作、关键词覆盖、Recall@5 100%；这只证明规则闭环与检索在这个小合成集上的回归通过。README 明确禁止宣传为真实 LLM 准确率。

## 为什么没有 LLM-as-judge？

本机无 LLM API Key，也无预训练生成模型；不能诚实地产出 judge 分数。适配器的格式/超时协议用 MockTransport 验证，但语义评分需要真实模型和更慎重的人工校准。接入后步骤：

1. 先用便宜模型做 10–20 条 smoke，确认 JSON/工具输出、成本与耗时。
2. 人工标 30 条覆盖各分数段；定义 correctness/faithfulness/completeness/refusal 评分规则；至少两个评审/时间点，报 Cohen's kappa/一致率。
3. 固定 judge 模型版本与模版，缓存原始输出；同一 test 集对比 B0/B1/B2，报告置信区间与失败例。
4. 将真实 LLM 报告与当前离线回归报告分开，不混表、不改旧数字。

## 面试可讲的失败与改进

- `dev-B-07`：“waiting_parts 是什么意思”被误判成业务查询→查具体工单。修复：把“工单+状态词+定义/区别标记”的策略知识问题先于动作/业务路由，且不把状态定义问题误当作建单。
- `test-A-04`：“忘记密码怎么恢复”曾因“密码”泛词走隐私政策。修复：隐私路由依赖上下文“私钥/公开群组/隐私/数据安全”等，不把任意设备密码问题当政策。
- `test-A-10`：“红灯常亮，是升级失败吗？”完整原句会被“升级失败”带偏。修复：剥离用户假设性的尾句，用观察症状检索；从升级手册的“红灯常亮应按存储故障”转为命中 storage 原因/步骤。
- `test-D-08`：“我的设备保修状态怎么样？”后只补“序列号 DEMO…”：保留业务查询 pending intent，不因只提供标识就掉到 diagnose。
- 并发测试曾出现“26 张”失败：定位为测试复用了项目根目录 `concurrent.db` 残留，不是应用重复写入；改为每个用例独立临时库后 5 线程仍只 1 张，并保留并发回归。

## 复现

```powershell
cd D:\aiproject\servicepilot
D:\Anaconda3\python.exe -X utf8 eval\run_eval.py --suite test --report-name v1.0-test
cd backend
D:\Anaconda3\python.exe -X utf8 -m pytest
```
