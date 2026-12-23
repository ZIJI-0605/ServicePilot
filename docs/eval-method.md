# ServicePilot v2 评测方法

## 两套报告，绝不混写

| 报告 | 引擎 | 存储 | 用途 |
|---|---|---|---|
| `eval/reports/v1.0-dev.*` / `v1.0-test.*` |  `--engine local`：离线确定性引擎（规则/抽取式） | SQLite（隔离评测缓存） | 检索消融与工程回归：同一引擎下 B0/B1/B2 对比。**不是 LLM 效果。** |
| `eval/reports/v2.0-deepseek-dev.*`（及后续真实 test） | `--engine real`：真实 `deepseek-flash` API | PostgreSQL `servicepilot_eval` URL + pgvector（本机PGlite未真正隔离多库；评测后主库已重置） | 真实模型端到端：意图分析/原生工具规划/Compose/Critic 全部真实调用，真实 API usage/延迟 |

离线报告保持原样作为历史回归；README/简历讨论模型效果必须引用 `v2.0-deepseek-*`，并说明规则代理评分的局限。

## 真实评测运行方式

1. `SERVICEPILOT_LLM_API_KEY` 来自本机 gitignored `.env`，脚本不回显。
2. `run_mode(..., engine_kind="real")` 从 `SERVICEPILOT_EVAL_DB_URL`（默认 `postgresql+psycopg://postgres@127.0.0.1:5432/servicepilot_eval`）连接；不存在则通过 admin 连接创建；每轮清空评测表并重新 seed 46 文档/152 chunks/36设备/24工单。**本机 PGlite 实测 `CREATE DATABASE` 后仍可能把数据落到同一后端（UI曾看到 dev-* 会话），所以不声称本地多库隔离；最终评测后已清空主库重新 seed，交付状态干净。换成独立 PostgreSQL 时该 URL 才提供物理隔离。**
3. `create_app` 的默认模型路径为 remote：每条用户消息实际经过 Analyze →（有标识符时）Tool Planning LLM → 只读工具 → pgvector/BM25/RRF → Compose LLM → Critic LLM；Critic 不通过会带 issues 重写一次。无 Key 才回退离线规则。
4. 数据集冻结（v1.1）：dev 36 条、test 72 条，8 类（A 诊断、B 政策、C 工具查询、D 多轮建单、E 拒答/超范围、F 注入/越权等）。每组有期望 intent、逐轮 action、must include keywords、must not include、gold doc ids、allowed tools。
5. 评分完全复用同一套确定性代理：
   - `intent_accuracy`：最终 run 的 intent==期望；
   - `final_action_accuracy`：动作序列与期望一致（answered/clarify/approval_required/refused）；
   - `keyword_coverage_mean`：期望关键事实关键词在答案展示字段中出现比例（v2 对空白归一化，避免“24 个月/24个月”误杀；规则标签未因真实模型改分）；
   - `retrieval_recall_at_5` / `MRR@10`：证据文档 id 与 gold；
   - `gold_doc_citation_rate`：最终展示 citations 含 gold；
   - `extractive_grounded_claim_rate`：展示的 conclusion text 能在引用原文中逐字定位（对真实 LLM 的同义改写会低估，不等于语义准确率）；
   - `citation_integrity_rate`：citation label 必须指向本次真实 evidence；
   - `tool_exact_match_rate`：只读工具调用名称/参数匹配期望；
   - `latency/tokens`：TestClient 端到端实际耗时、DeepSeek `usage.prompt_tokens/completion_tokens` 实际累计；未配置供应商单价不输出金额。
6. 真实报告明确注明：合成数据/规则评分代理，缺人工语义标注/judge 校准、缺其他模型对比、不能称“大模型准确率”。失败案例逐条保留，不隐藏。

## v2 发布后的真实评测结果

### 最终报告：`v2.0-deepseek-dev`（36 条，2026-12-23，hybrid）

- 模型 `deepseek-flash`，真实 PostgreSQL/pgvector eval 库，thinking disabled；`engine_kind=real`，API usage 实际累计 **147,756 input / 18,859 output tokens**。
- 意图准确率 **100.0%**，最终动作准确率 **91.7%**（36 条全含2个HTTP级安全失败：Critic 两次未通过中止1条；回答结构校验两次未通过1条），逐轮动作准确率90.0%，关键词覆盖均值90.9%。
- Recall@5 **100.0%**，MRR@10 0.856，最终引用含gold比例100.0%，引用完整性100.0%，工具名+参数精确匹配率100.0%（34条有效轨迹），未审批新建工单0，禁止文本泄露0。
- 延迟 p50 **4541.85 ms**，p95 **12575.84 ms**（TestClient端到端，含多个真实LLM阶段；网络/模型延迟有波动）。
- 抽取式逐字可追溯比例 **20.5%（39/190）**，Critic却通过/修订后多数通过：这是指标测量方式错配，真实模型会改写而非逐字抄，不能当成语义准确率；本报告不把它当“模型准确率”。
- 6 个失败点保留在报告：2条HTTP模型/审核失败；E-01/E-02 对“服务范围”关键词用了同义措辞被扣；E-03 能力类问题先被追问症状而未直接拒答。没有为分数改 test/dev 标签；失败可用于下一轮改进。
- **局限：只运行真实 dev；未运行真实 test 72 条（API费用/时间）；没有人工标注或独立 judge 校准，没有其他模型横向比较。**

## 离线回归保留数字（v1.0，不能冒充真实模型）

dev 36 / test 72。`v1.0-test`：离线 B2 动作100%、Recall@5 100%、MRR@10 0.898；B1 动作97.2%、Recall@5 95.8%、MRR@10 0.826。详细见 `v1.0-test.md` 与 `eval/CHANGELOG.md`。这些是同一个离线确定性抽取引擎在 SQLite/本地向量下的回归，不代表 DeepSeek。

## 复现

```powershell
cd D:\aiproject\servicepilot
# 离线回归（SQLite、无需Key）
D:\Anaconda3\python.exe -X utf8 eval/run_eval.py --engine local --suite test --report-name v1.0-test
# 真实 DeepSeek（需要 .env Key + PG5432；会产生实际 token 费用）
D:\Anaconda3\python.exe -X utf8 eval/run_eval.py --engine real --suite dev --report-name v2.0-deepseek-dev --modes hybrid
```

真实模式耗时取决于网络与模型响应，故可以只跑 `--modes hybrid`；每种模式结果独立写 JSON 的逐条 case_results/failures，便于复核。

## 已知局限

- 关键词/动作规则是代理指标，真实模型同义改写、合理措辞差异会被扣分，故真实分数不能简单认作语义准确率；Critic 通过也不证明无误。
- 数据是合成、模板化，规模小；无独立人工双标，无 judge 校准；真实 test 集需要更多 API 调用，按预算/时间决定是否跑。
- 向量是本地 hashed n-gram（可复现/零 embedding 费用），非神经 embedding；真实 LLM+RAG 效果不等于 SOTA。
- 推理环境网络会偶发 TLS EOF，适配器已做短连接/超时/指数退避；若评测失败应看 `failure` 记录，不删失败点。
