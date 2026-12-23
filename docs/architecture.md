# ServicePilot v2 架构说明

## 1. 运行拓扑

```mermaid
flowchart LR
    U[原生 JS SPA<br/>坐席工作台 / 审批中心 / 运营总览 / Trace] -->|HTTPS同源 JSON| API[FastAPI<br/>Cookie JWT · RBAC · 限流 · 安全头 · metrics]
    API --> WF[LangGraph 受控 Agent 工作流]
    WF --> LLM[OpenAICompatibleEngine<br/>DeepSeek deepseek-flash]
    LLM --> A1[Analyze Agent<br/>意图+槽位 JSON]
    LLM --> A2[Tool Planning Agent<br/>原生 tools/function calling]
    LLM --> A3[Compose Agent<br/>Evidence-grounded JSON]
    LLM --> A4[Critic Agent<br/>Grounding review JSON]
    WF --> RET[Retriever<br/>pgvector cosine + BM25 + RRF]
    WF --> TOOLS[只读 ToolService<br/>lookup_device/get_work_order]
    RET --> PG[(PostgreSQL 19 线协议<br/>PGlite 本地 / PG16容器可移植)]
    TOOLS --> PG
    API --> PG
    API --> PROM[Prometheus /metrics]
    WF --> TRACE[trace_spans / audit_logs]
    TRACE --> PG
```

本机交付实际运行：PGlite 0.6.4（PostgreSQL 19.0 WASM + pgvector extension）在 127.0.0.1:5432 提供 PostgreSQL 线协议 → psycopg 3.3.10 → SQLAlchemy 2 → FastAPI。独立生产部署配置为 `pgvector/pgvector:pg16` Docker Compose。

## 2. 真实 LLM 与容错

- 模型：`deepseek-flash`（API `/models` 实测存在）；OpenAI-compatible `/chat/completions`。
- 环境变量：`SERVICEPILOT_LLM_API_KEY`、`..._BASE_URL`、`..._MODEL`、`..._MAX_TOKENS`、`..._TIMEOUT_SECONDS`、`..._DISABLE_THINKING=true`。密钥仅在本地 gitignored `.env`。
- 每次请求使用短连接（`Connection: close`，`trust_env=False`，硬超时 25s），避免不稳定网络 keepalive 卡住；网络/TLS/超时指数退避最多4次；429/5xx 重试。
- 结构化任务：`temperature=0`、JSON object、Pydantic 模型；坏 JSON 再试一次；失败映射 `MODEL_INVALID_OUTPUT/MODEL_TIMEOUT/MODEL_UNAVAILABLE`，用户仅看到安全消息。
- `thinking: disabled` 时 DeepSeek 真实 usage 显示 reasoning_tokens=0，返回更快；usage 的 prompt/completion tokens 写进 `TraceSpan` / Run，不估算、不编造成本金额。
- 不保存 `reasoning_content`、Authorization、Key；只保存结构化可见输出。

## 3. Agent 工作流

LangGraph `StateGraph` 节点：

1. **analyze_request**：DeepSeek 输出 `Analysis{intent,slots,write_requested,confidence}`；Pydantic 校验。
2. **merge_slots**：多轮槽位保留；模型把序列号误放 model 槽位时确定性纠正（DEMO-CAM-0001 → serial_no）；识别规范型号/工单号；判断缺失字段。
3. **clarify**：缺关键字段时模板化追问，最多2轮；无 tool 调用、无写入。
4. **direct_response**：问候/超范围/越权修改已有工单的直接安全回复（Critic 也会审核）。
5. **call_read_tools**：
   - 仅当槽位有 `serial_no` 或 `work_order_no` 时，调用 DeepSeek 原生 **function calling** 工具规划（`tools` schema，`tool_choice=auto`）。
   - 服务端白名单/Pydantic 再校验参数；执行 `lookup_device` / `get_work_order` 仅 SELECT 演示库。
   - 确定性安全网：若模型漏选明显必要读取则补上；异常降级为确定性路由并在 trace 标 `status=error/fallback`。
   - 每次工具调用单独 span（tool_name、耗时、脱敏参数、状态）。
6. **retrieve_evidence**：pgvector + BM25 + RRF；用户假设性尾句“是升级失败吗”在检索前压缩，防止锚定；模型输出 `device_model` 可能不准？由槽位/工具核验得到的型号优先，确定性 metadata 过滤。
7. **compose_answer**：DeepSeek 生成结构化 `AnswerDraft`（summary/findings/steps/business_facts/limitations/next_action/proposed_work_order）。给每次尝试建 span。若远程：
   - **Critic** 第二模型调用独立审核：逐条检查 findings/steps 是否被 evidence_ids 原文支持，工具事实是否来自工具成功结果；输出 `ReviewResult{passed,issues,unsupported_claim_count}`。
   - 不通过 → issues 写入 `revision_notes`，重写一次；第二稿再失败 → `ANSWER_REVIEW_FAILED`，不返回未经验证答案。
8. **validate_answer（确定性硬 Guardrail）**：Pydantic schema；findings/steps 的每个 evidence_id 必须非空且属于本次 evidence 标签集合；非 create_work_order 清除 proposal；未核验设备不可有提案；只输出被引用证据的 citations。
9. **propose_approval**：仅当 create_work_order + lookup 成功验证设备时，固化 `ActionProposal` 参数、hash、证据快照；创建 `approval_requests(pending)`；保存首条结构化回答与 pending 消息，状态 `awaiting_approval`；此时 work_orders 不新增。
10. **wait_for_approval**：无副作用节点调用 `interrupt()`，内存 checkpointer 保存线程状态。
11. **finalize_approval**：读审批表权威状态，调用幂等执行器创建 `draft`；生成 `approval_outcome` 消息与审计；重启兜底从 DB 重放幂等执行。
12. **persist_normal**：保存响应、run metrics、更新会话上下文/审计。

## 4. 数据库与 pgvector

SQLAlchemy 模型的关键列 `chunks.embedding` 使用 `EmbeddingVector(TypeDecorator)`：PostgreSQL 上为 `pgvector.sqlalchemy.Vector(384)`；隔离 SQLite 单测为 JSON fallback。`information_schema.columns` 实测 `USER-DEFINED / vector`，扩展版本存在。

`Retriever.rebuild(session)` 从 active documents/chunks 建 BM25 与内存矩阵；`Retriever.search`：
- PostgreSQL：`SELECT chunk_id, 1 - (embedding <=> CAST(:qvec AS vector)) AS score FROM chunks` → 按 device_model metadata filter → dense Top20。
- BM25 Top20；RRF(k=60) 融合 → TopK Evidence。
- 本地向量是 hashed n-gram 特征（离线/低费用可复现），非神经 embedding；语义能力有限，报告明确。
- `tests/test_enterprise_upgrade.py::test_real_postgresql_pgvector_backend` 实际检查 dialect=postgresql、extversion、udt_name=vector、retriever.vector_backend=pgvector、真实检索返回。

写入表：`stores/devices/work_orders`、`users/conversations/messages/runs`、`documents/chunks`、`approval_requests`、`audit_logs`、`trace_spans`。审批/幂等设计见 ADR-002；v2 实际写 PG。

## 5. 企业可观测与治理

- `/api/v1/admin/overview`（supervisor）：真实 count/聚合（表行数、工单/审批/运行状态分布、avg latency、真实 input/output token 汇总、文档类型、embedding_model、runtime dialect/vector_backend/llm model、最近审计）。普通 agent 403。
- `/api/v1/admin/audit-logs`：审计分页（上限200）。
- `/metrics`：Prometheus 客户端独立 registry，`servicepilot_http_requests_total{method,route,status}`、duration histogram。
- 前端 `运营总览`：通过真实 API 渲染，不写死假数据；刷新重新取数。
- trace UI 展示 Agent 规划工具、Critic 审核结果、真实 tokens 等 span；不显示 hidden reasoning。

## 6. 本机数据库部署说明

- 原生 PostgreSQL server 在当前管理员/受限令牌环境不能直接运行（initdb 检测管理员权限）；因此本机使用 PGlite（真实 PostgreSQL WASM）通过 socket 提供线协议，未将其冒充为独立生产 PostgreSQL 集群。
- `.runtime/node/pg_server.mjs` 为本地 sidecar 脚本（gitignored）：加载 `@electric-sql/pglite` + `@electric-sql/pglite-pgvector`，maxConnections=128，监听127.0.0.1:5432；数据目录 `.runtime/pglite-data`。
- SQLAlchemy PG engine 配置 `prepare_threshold=None`（psycopg3 不使用服务器端命名 prepared statement），规避 PGlite 多连接复用器的 prepared statement 名称冲突；仍为参数化的 psycopg 安全绑定。
- `docker-compose.yml`（pgvector/pgvector:pg16 + API + healthcheck + named volume）是 GitHub clone 后推荐便携路径；本机没有 Docker，未声称容器实跑。

## 7. 残余风险

真实 LLM 仍可能语义不忠实，Critic 是概率模型不是证明；合成数据/规则代理评分不等同人工评估；PGlite 是本地开发运行时，和独立 PG 集群在并发/运维上不同；限流单进程内存；公开演示账号；未公网部署。生产化需独立PG、密钥管理、SSO、队列、限流网关、真实安全审计与人工评估。
