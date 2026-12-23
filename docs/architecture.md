# ServicePilot 架构说明

## 1. 组件与数据流

```mermaid
flowchart LR
    U[原生 JS SPA<br/>对话 · 证据抽屉 · 审批 · trace] -->|HTTPS同源 / JSON| API[FastAPI<br/>Cookie会话 · RBAC · 会话 · 审批 · trace]
    API --> WF[LangGraph 工作流<br/>analyze → merge → clarify/direct/tool→retrieve→compose→validate]
    WF --> RET[Retriever<br/>hashed n-gram 384d + BM25 + RRF]
    WF --> AI[AI Engine<br/>默认本地抽取 / 可选 OpenAI-compatible]
    WF --> TOOLS[只读工具白名单<br/>lookup_device · get_work_order]
    API --> DB[(SQLite WAL<br/>users/conversations/messages/runs<br/>documents/chunks/approvals/audit/trace)]
    RET --> DB
    TOOLS --> DB
    WF --> DB
```

**请求路径（读）：** Cookie 会话认证 → 归属校验 → 会话最近消息/结构化槽位 → LangGraph `analyze_request` → `merge_slots` → 缺失则 `clarify`；直接意图走 `direct_response`；否则 `call_read_tools`（确定性工具计划，基于槽位）→ `retrieve_evidence` → `compose_answer` → `validate_answer` → `persist_normal`。

**写路径（HITL）：** `validate_answer` 仅在 `create_work_order` 且 lookup 已核验时允许保留结构化提案 → `propose_approval` 创建 `approval_requests(pending)` 并保存提案消息，`run.status=awaiting_approval` → `wait_for_approval` 调 `interrupt()`，API 返回待审批响应，**此时工单表无新增** → 只有 supervisor 的决策 API 执行条件状态迁移 → 恢复图/重启兜底调用 `ApprovalService.execute_if_approved`；服务端用数据库固化参数与哈希，创建唯一幂等键的 `draft` 工单；写入 `approval_outcome` 消息、更新 run、审计、返回。

## 2. 模块职责

| 模块 | 职责 | 关键边界 |
|---|---|---|
| `app/main.py` | app 工厂、静态资源、异常映射、Request-ID、安全头 | 不在响应中回传堆栈/密钥；未捕获错误统一 500 |
| `app/api/routes.py` | 登录、会话、turn、审批收件箱/决策、trace、health | 对象归属校验；审批仅主管；模型调用或业务错误仅安全消息 |
| `app/config.py` | 环境变量配置 | 默认无 Key 为本地模式；演示密码仅合成账号 |
| `app/database.py` `models.py` | SQLAlchemy 数据表、SQLite WAL/外键 | 业务表、审批表、审计、trace 分离；`idempotency_key UNIQUE` |
| `app/security.py` | scrypt 哈希、JWT HttpOnly Cookie | 不含真实密钥；生产需换 session secret 与 secure cookie |
| `app/retrieval.py` `textutil.py` | 标题感知切片、入库幂等、混合检索 | 仅 active 文档；模型元数据过滤；不改外部数据 |
| `app/ai_engine.py` | 本地确定性引擎；可选 OpenAI-compatible 适配器 | Pydantic 输出校验；外部输出视为不可信；无 Key 本地模式 |
| `app/workflow.py` | LangGraph 状态图、trace、引用校验、审批恢复 | 写操作仅通过审批服务；不返回隐藏思维链 |
| `app/tools.py` | 只读业务工具 + 参数校验 | 固定白名单，禁止通用 SQL/HTTP |
| `app/services.py` | 审批状态机、幂等写、审计、序列化 | 写入只在此处；执行以数据库为准 |
| `app/context.py` `seed.py` | 依赖装配、初始化、合成种子 | 新库自动 seed + ingest；幂等可重跑 |
| `frontend/*` | 登录、对话、引用、审批中心、trace、错误/加载态 | 所有动态文本转义；不渲染未清洗 HTML |

## 3. LangGraph 状态与恢复

- 编译图带 `InMemorySaver`，`thread_id=run_id`；节点返回局部状态更新。
- 等待节点无可重复副作用；中断前已完成并提交待审批记录与首条回复。
- 恢复需决策已经由 API 事务提交；图节点重新读取数据库权威审批，不依赖 resume 载荷中的权限或参数。
- **重启容错：** 新进程/新 app 的内存 checkpointer 为空，但审批表/工单表/幂等键在 SQLite；决策 API 检测无 checkpoint 时执行同一幂等执行器并持久化 outcome。测试 `test_approval_survives_process_restart` 验证。
- 局限：任意非审批中途节点中断/崩溃的完整恢复未承诺；当前只对人工审批路径做权威落库及恢复。

## 4. 检索与回答校验

1. **切片：** 按 Markdown `##` 结构；chunk 带 `doc_id#cNN`、section、hash、token 估算和 384 维向量；文档元数据含 version/effective_date/status/device_models/source/license。
2. **向量：** 对 ASCII/型号词 + 中文 2/3-gram 做带符号 feature hashing，L2 归一化。Query 扩展是显式小型词典（同义词/口语），不是隐藏模型。
3. **BM25：** 中文单字+双字、ASCII 词和型号；与向量各取 Top-20，RRF k=60 融合。Hydrid 比 vector 在 test Recall@5 95.8→100%（72 条合成集，仅本数据结论）。
4. **上下文：** Top-10 候选交给确定性抽取器；显示时只挑出被引用证据（citation 列表按 `E` 标签排序）。若 top manual 证据不足阈值，返回“没有找到足够依据”。
5. **校验：** `validate_answer` 检查 findings/steps 每个 citation ID 均在本次证据；没有 ID 或编造 ID → 安全中止；`_citations_for` 只输出已引用证据；抽取式验证每条结论文本在引用原文中可找到。真实 LLM 适配器另有 JSON/Pydantic/重试测试，但实网语义忠实性未验证。
6. **查询压缩：** 用户假设性尾句（“，是升级失败吗？”）在检索前剥离，避免用户猜测锚定检索；原话仍保留于分析/槽位/界面。

## 5. 数据一致性与审计

- 审批状态：`pending → approved/rejected`（条件 UPDATE），`approved → executed/failed`；已结束状态反向决策 409。
- `approval_requests` 唯一 `(run_id, action_type, args_hash)`；`work_orders.idempotency_key` 唯一。
- 工单写入 + 审批 executed + 结果 + 审计在同一事务；冲突重读已有工单返回相同结果。
- 审计关键动作：`auth.login_failed`、`auth.login`、`approval.created`、`approval.approved/rejected`、`work_order.created_draft`、`approval.executed`、`approval.execution_failed`。
- trace 只存安全投影：节点/耗时/Token/工具名/脱敏参数/检索命中摘要；不存密码、Cookie、Authorization、隐藏 CoT。

## 6. 前端状态

- 登录态恢复 `GET /auth/me`；登录页演示角色快填；所有 API 401 自动返回登录。
- 会话页显示结构化摘要、发现、步骤、业务事实、限制/下一步、可点引用、审批卡、outcome。
- 主管额外可见审批中心与角标：待审批优先，展示完整固化参数、引用依据快览、审批意见、已执行结果；决策后服务端重新取会话/列表，不靠前端乐观伪造。
- 运行轨迹抽屉：拉取 `/runs/{id}/trace`，实际 span/耗时/Token/检索命中/工具参数；可类型分组/时间顺序切换。
- 无构建步骤；缓存由浏览器/服务端正常提供。所有截图来自此界面。
