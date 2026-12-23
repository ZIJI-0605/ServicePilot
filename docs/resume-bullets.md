# ServicePilot v2 简历/面试口径（只写实际做到）

## 一句话项目定位

**ServicePilot — 企业级售后 AI Agent 平台（个人全栈项目）**：真实 DeepSeek 模型 + PostgreSQL/pgvector + LangGraph，原生 function calling 只读工具、Critic 事实审核、Human-in-the-loop 审批与幂等执行，配套运营驾驶舱、Prometheus 指标与真实模型评测。

## 简历项目条目（建议 v2 版本，3–4 条）

- 设计并实现售后客服 **Agentic RAG** 工作流（FastAPI + LangGraph + DeepSeek）：模型完成意图/槽位分析、原生 function calling 规划只读工具、依据 46 份合成手册/案例生成带 E编号的结构化回答；独立 **Critic** 逐条审核引用支持，不通过带意见自动重写一次后仍不通过则安全中止，降低无依据输出。
- 将持久化升级为**真实 PostgreSQL 线协议 + pgvector**：原生 `vector(384)` 列、数据库内 cosine 距离 + BM25 + RRF 混合检索，SQLAlchemy 连接池/事务覆盖用户、会话、工单、审批、审计、trace。信息模式/集成测试验证 `udt_name=vector` 与 `retriever.vector_backend=pgvector`。
- 保持**人机边界**：写工具不对模型暴露，只生成受约束提案 → 主管审批（Human-in-the-loop interrupt）→ 服务端固化参数哈希、DB 条件更新与唯一幂等键，批准前0写入，重复/并发/进程重启只建一张 draft；RBAC、对象隔离、不可变审计。
- 建设企业可观测与评测：主管**运营驾驶舱**（真实 DB 聚合KPI/工单分布/审计）、`/metrics` Prometheus；**真实 `deepseek-flash` dev 36条** 端到端规则代理评测：意图100%、最终动作91.7%、Recall@5 100%、MRR@10 0.856、工具参数100%、p50 4.54s / p95 12.58s，累计 147,756/18,859 真实输入/输出 tokens；未审批建单0。另有 v1 离线回归与 **44 pytest 全部通过**（含真实 PG/pgvector 集成、原生工具调用+Critic 协议 Mock）。

## 技术栈（只列实际使用）

Python、FastAPI、Pydantic、SQLAlchemy 2、psycopg3、**PostgreSQL 18/19 线协议 + pgvector**、LangGraph（StateGraph/interrupt）、DeepSeek API（OpenAI-compatible Chat Completions / 原生 tools function calling）、httpx、NumPy（本地 hashed n-gram 特征向量 + BM25）、原生 HTML/CSS/JS SPA、pytest、Prometheus client、Dockerfile/docker-compose（容器未在本机实跑）。

## 面试 STAR（建议）

- **S**：售后坐席知识分散、回答无出处、模型建单有越权风险；v1 只有 SQLite/离线规则引擎，不能证明真实 LLM/数据库/Agent 能力。
- **T**：升级为真实数据库、真实模型与可审计的 Agent，同时不牺牲“建单必须人工批准”的安全边界。
- **A**：重写模型适配器（短连接/硬超时/退避、Pydantic JSON、usage、`thinking: disabled`），增加原生 function-calling 工具规划、Critic 二次审核、确定性引用校验/无依据裁剪；迁移真实 PostgreSQL+pgvector 并解决本机无 Docker/管理员不能起原生 PG → 用 PGlite 真实 PostgreSQL WASM 线协议 sidecar + psycopg 禁用命名 prepared statement 兼容；补运营总览/Prometheus/真实评测。
- **R**：44 tests全过；真实 dev（36条）意图100%/动作91.7%/Recall@5 100%/p95 12.58s/真实 tokens 166,615；审批前0写入、并发/重启1张草稿；6个真实失败点完整记录，不夸称人工准确率/生产上线。

## 关键数字及边界（必须带口径）

| 数字 | 口径 |
|---|---|
| 真实 dev 36，意图100%、最终动作91.7% | `deepseek-flash` + PostgreSQL/pgvector；规则/关键词代理评分，非人工语义准确率；含2条HTTP级安全失败；只跑 dev，未跑真实 test |
| Recall@5 100%、MRR@10 0.856、工具精确匹配100%（34条有效轨迹） | 合成语料/检索标签与工具参数代理；不能外推真实业务 |
| 抽取式逐字可追溯 20.5% | 只做逐字匹配，真实模型改写会低估；**不能写成语义准确率/正确率** |
| p50 4.54s / p95 12.58s、147,756 / 18,859 tokens | TestClient 端到端实际、API usage 实际；没有供应商计价不报金额 |
| 离线 v1 test72 B2 动作100%，Recall@5 100%，MRR0.898 | **离线确定性规则引擎/SQLite 回归，不是真实 LLM**，绝不混写 |
| 44 pytest passed | 本轮实跑含真实 PG 集成测试1项 + Mock LLM Agent1项 + 其他42；1 warning 为 TestClient deprecation |
| PostgreSQL / pgvector | 本机是真实 PostgreSQL 19.0 WASM 线协议（PGlite）非独立生产 PG；容器 pgvector16 compose 未实跑 |
| 46 docs / 152 chunks / 36 devices / 24 orders | 全合成数据 |

## 可能被追问

- “Agent在哪里？” → 原生 function calling 由模型选工具/参数 + Analyze/Compose/Critic 多角色 LLM + LangGraph 状态机 + 工具/审批边界；trace 可看真实 planner、review_answer 与 tokens。
- “是不是只是 langchain prompt？” → 不是，langgraph状态图 + 服务端白名单、Pydantic、引用硬校验、DB幂等执行；可展示代码和 trace。
- “真的数据库吗？” → 是，PostgreSQL wire + 真实 pgvector扩展/vector列/DB-side operator，44测试有 PG 集成；SQLite只是隔离单测fallback。
- “企业级？” → 有运营驾驶舱/RBAC/审计/Prometheus/幂等/测试/真实评测；但**不是已上线生产系统**：未公网部署、未Docker实跑、未SSO/密钥管理/真实业务接入、未人工标注评测。这是准生产架构作品，不能吹生产上线。
