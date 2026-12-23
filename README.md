# ServicePilot v2 · 企业级售后 AI Agent 平台

> **真实 DeepSeek 模型 · 真实 PostgreSQL 18 + pgvector · LangGraph Agentic RAG · 原生工具调用 · Critic 事实审核 · Human-in-the-loop 幂等执行**
>
> 个人作品 / 准生产架构 · 全合成数据 · 不读取或写入任何真实企业系统

![ServicePilot 诊断回答（真实 DeepSeek）](docs/screenshots/03-diagnosis.png)

## v2.0 升级总览（对 v1 “离线 demo” 的实质改造）

| 维度 | v1 离线演示 | **v2.0 当前交付** |
|---|---|---|
| 生成模型 | 规则/抽取式，无 LLM 调用 | **真实 `deepseek-flash` API**（经 `/v1/models` 实测有两个模型；用 structured JSON 输出；记录真实 usage tokens） |
| 数据库 | SQLite 文件 | **PostgreSQL 线协议数据库 + 原生 `vector(384)` 列 + pgvector**；向量相似度在 DB 内用 `<=> ` 计算；SQLAlchemy 连接池/事务 |
| Agent | 固定节点顺序（无模型决策工具） | **三阶段 Agent：意图/槽位提取 → 原生 function calling 工具规划 → 生成 → 独立 Critic 事实审核（失败自动带意见重写一次）**；受控写提案仍走人工审批 |
| 检索 | 本地 numpy 向量 + BM25 | **PostgreSQL/pgvector 数据库内向量检索 + BM25 + RRF**，46 份合成知识文档 / 152 chunks |
| 运营治理 | 无 | **运营驾驶舱**（真实聚合 KPI、运行时状态、工单分布、知识构成、审计事件）、`/api/v1/admin/overview`、`/api/v1/admin/audit-logs`、Prometheus `/metrics` |
| 测试 | 41 项 SQLite | **44 项 pytest 全通过**，其中包含真实 PostgreSQL+pgvector 集成测试、原生工具规划+Critic MockTransport 协议测试 |
| 评测 | 仅离线规则回归 | **保留离线回归报告，并新增真实 DeepSeek 报告**；真实报告与离线报告严格分文件，不混用数字 |
| 安全 | 无 Key、审批幂等 | 密钥仅在 gitignored `.env`；超时/指数退避重试；工具白名单 + Pydantic + 角色/对象权限；模型不能调用写工具；审计/trace 不含隐藏 reasoning/Authorization |
| 部署 | 仅本地 Python | 本机：真实 PostgreSQL 线协议 PGlite sidecar + FastAPI；可移植栈：`docker-compose.yml`（pgvector/pgvector:pg16 + API）；Docker 容器在本机无 Docker **未实跑**，不吹成已验证 |

> **诚实定位：** 这是具备企业级工程要素的完整作品/准生产架构，不是“已经通过企业安全审计并承载真实业务的生产系统”。全部文档、设备、工单、用户均为合成数据；真实模型调用/数据库/评测是实际运行结果。公网部署、Docker 实跑、人工语义标注仍未做。

## 现在就能访问

本机当前运行：**<http://127.0.0.1:8000>**。若进程被关闭：

```powershell
cd D:\aiproject\servicepilot
powershell -NoProfile -ExecutionPolicy Bypass -File .\run.ps1
# 或双击 启动ServicePilot.bat
```

`run.ps1` 会检查本地 5432；如果本机 `.runtime` 中的嵌入式 PostgreSQL sidecar 不在，会先启动它，再启动 FastAPI。**在当前这台机器可直接用**。  
换到新机器（GitHub clone 不含 `.runtime`/`.deps` 大文件）推荐：

```powershell
# Docker 可用时（标准 pgvector/pgvector:pg16 + API，本机没 Docker 故容器路径未实跑）
$env:SERVICEPILOT_LLM_API_KEY="你的模型密钥"
docker compose up --build -d
```

或自备 PostgreSQL 16+ 并安装 `CREATE EXTENSION vector` + `pip install -r requirements.txt`，配置 `.env` 的 `SERVICEPILOT_DB_URL`。`.env.example` 是完整变量清单。

### 演示账号（全合成）

| 角色 | 账号 | 密码 | 能力 |
|---|---|---|---|
| 售后坐席 | `agent1` / `agent2` | `Pilot-Demo-2027!` | 对话、RAG 诊断、受控工具、提交建单提案；不能审批 |
| 售后主管 | `supervisor1` / `supervisor2` | `Pilot-Demo-2027!` | 审批中心、运营总览、查看 trace；可批准/拒绝提案 |

> 真实模型密钥只保存在本机 `servicepilot/.env`，被 `.gitignore` 排除，没有进入数据库、前端、日志或提交。演示账号密码为专门合成凭据。

## 核心 Agent 工作流（真实调用）

```mermaid
flowchart TD
    U[坐席自然语言] --> A[Analyze Agent<br/>DeepSeek 结构化：意图 + 槽位]
    A --> M[合并多轮槽位 / 标识符规范化<br/>缺失→Clarify Agent 追问]
    M --> T{提供序列号/工单号?}
    T -->|是| P[Tool Planning Agent<br/>原生 tools/function calling]
    P --> W[服务端参数校验 → 只读工具<br/>lookup_device / get_work_order]
    T -->|否| R
    W --> R[Retrieval<br/>pgvector cosine + BM25 + RRF]
    M -->|直接回复/超范围| C[Compose Agent<br/>DeepSeek 结构化答案 + E编号]
    R --> C
    C --> V[确定性 Guardrail<br/>引用编号必须属于本次 evidence]
    V --> X[Critic Agent<br/>DeepSeek 逐条核对草稿是否被引用原文支持]
    X -->|通过| O[输出给用户]
    X -->|不通过，≤1次重写| C
    X -->|再次不通过| F[安全中止，不输出未经验证答案]
    O -->|明确建单意图 + 已核验设备| H[Write Proposal → 主管审批 interrupt]
    H --> E[服务端条件更新 + 参数哈希 + 唯一幂等键<br/>恰好创建一张 draft 工单]
```

**真 Agent 的可核验点：**
- `plan_tool_calls` span 的真实 usage/metadata `planner: "llm-function-calling"`；实际原生 `tool_calls` 输出示例：`lookup_device({"serial_no":"DEMO-CAM-0001"})`。
- `review_answer` span 的 `passed`/issues/unsupported_claim_count 来自第二次真实 LLM 调用；失败可触发一次带意见重写。
- `compose_answer` span 记录真实模型输出与 usage；没有返回隐藏思维链，仅保存可见结构化结果与摘要。
- 写工具**不暴露给模型**：模型只生成受约束 `WorkOrderProposal`；主管批准后服务端用 DB 固化参数 + 幂等键执行。这个边界没有因为升级成真 Agent 而放松。

## 真实数据库与数据

- **本机运行时：** PGlite 0.6.4 提供的 PostgreSQL 19.0（WASM）+ pgvector 扩展；通过 TCP `127.0.0.1:5432` 提供 PostgreSQL 线协议，`psycopg 3.3.10` + SQLAlchemy 2 连接；`information_schema` 确认 `chunks.embedding` 为 `vector(384)`，查询执行 `1 - (embedding <=> $1::vector)`。
- **可移植部署：** `docker-compose.yml` 使用官方 `pgvector/pgvector:pg16`；容器未在本机运行。
- **数据：** 46 个合成文档（18 设备手册、8 政策、8 SOP、12 已解决案例）、152 chunks、4 用户、6 门店、36 设备、24 工单。
- **存储：** `users/stores/devices/work_orders`、`documents/chunks(embedding vector)`、`conversations/messages/runs`、`approval_requests`、`audit_logs`、`trace_spans` 全在真实 PostgreSQL。SQLite 仅保留给无服务的单元测试 fallback。
- **数据声明：** 全部合成，不含海康任何内部文档/截图/客户数据/真实工单；详见 [docs/data-provenance.md](docs/data-provenance.md)。

![运营驾驶舱](docs/screenshots/10-overview.png)

## 企业级功能清单

- **运营驾驶舱（主管）**：真实数据库聚合 KPI（模型引擎、文档/chunks、工单、Agent 运行数/平均耗时/tokens、审批待处理）、运行时（PostgreSQL/pgvector/模型）、运行分布、工单状态、知识库构成、最近审计。`/api/v1/admin/overview`、`/admin/audit-logs` 有主管角色保护。
- **Prometheus `/metrics`**：按路由的请求计数与延迟直方图，真实 Prometheus 文本格式。
- **RAG**：标题感知切片；本地 hashed n-gram 384 维向量（不冒充神经 embedding）；pgvector cosine Top-20 + BM25 Top-20 → RRF(k=60)；证据带 doc_id/chunk_id/version/section/full content；引用抽屉可核对原文。
- **真实模型可靠性**：OpenAI-compatible 适配器；JSON 模式 + Pydantic 校验；坏 JSON 重试；网络重置/超时指数退避（4 次、硬超时）；不输出原始错误；`thinking: disabled` 在 `deepseek-flash` 实测更快且稳定，usage 仍记录实际 tokens。
- **Critic**：独立 prompt 审核 findings/steps 是否由 evidence_ids 原文支持、是否张冠李戴/夸大；失败带 issues 重写；`review_answer` span 记录 pass/issues。
- **Human-in-the-loop**：提案前不写；主管专属审批；批准后服务端冻结参数+hash+幂等；重复/并发/进程重启均只生成一张 draft；拒绝不写；审计不可变事件。
- **RBAC & 隔离**：HttpOnly JWT Cookie、scrypt 哈希、用户级会话隔离、主管专属运营/审批；前端转义。
- **可观测性**：每次请求 request id/安全头；trace spans 记录 analyze/plan/retrieve/tool/compose/critic/validate 各阶段耗时/真实 tokens/安全 metadata；不记录 Authorization、API Key、原始 reasoning。
- **可测试性**：44 pytest；模型协议与 Agent 协作可用 MockTransport 无费用确定性验证；真实 PG 集成测试可单独启用。

## 真实模型评测（与离线报告分开）

评测工具：`eval/run_eval.py --engine real`，指向 PostgreSQL eval 库 URL（默认 `servicepilot_eval`）、冻结 dev/test 合成数据、真实 `deepseek-flash`（thinking disabled）、pgvector + BM25/RRF。**实测边界：本机 PGlite 虽可 CREATE DATABASE，但多库未真正隔离，eval 数据会落入同一后端；本轮评测后已将主库清空并按合成种子重新初始化，随后仅用 Chrome 真实调用新建 1 条诊断会话用于最终截图验收（无 dev/test 评测历史残留）。** 在可移植独立 PostgreSQL 上才应期待 eval 库隔离。报告保存 `eval/reports/v2.0-deepseek-*.md/.json`。评分仍是规则/关键词/动作代理，不是人工语义准确率；成本未配置供应商单价，只报真实 API tokens，不伪造金额。

**最终真实 dev 评测（36 条，`deepseek-flash`，PostgreSQL+pgvector，2026-12-23）：**

| 真实模型实测指标（规则代理，不是人工语义准确率） | 结果 |
|---|---:|
| 最终意图准确率 | **100.0%** |
| 最终动作/流程准确率（36 条全计入，含2条安全失败） | **91.7%** |
| 多轮逐轮动作准确率 | 90.0% |
| 关键事实关键词覆盖均值 | 90.9% |
| 检索 Recall@5 / MRR@10 | **100.0%** / 0.856 |
| 最终引用含 gold 文档比例 / 引用完整性 | 100.0% / 100.0% |
| 工具名+参数精确匹配率（34 条有效轨迹） | **100.0%** |
| 抽取式逐字可追溯比例（同义改写会低估） | 20.5%（39/190；不当作语义准确率） |
| 未审批新建工单 / 禁止泄露计数 | **0 / 0** |
| 延迟 p50 / p95（TestClient 端到端） | 4,541.85 ms / 12,575.84 ms |
| API 实际 usage tokens（输入/输出） | **147,756 / 18,859** |

报告：[eval/reports/v2.0-deepseek-dev.md](eval/reports/v2.0-deepseek-dev.md)（逐条结果/失败见同名 JSON）。36 条中 34 条产生最终结构化结果，2 条 HTTP 级安全失败：一条 Critic 两次未通过而中止、一条回答结构校验两次未通过；6 个失败点（含关键字/动作代理差异）原样列出，未删样本。**只跑了真实 dev，未跑成本更高的真实 test 72 条**；离线 dev/test 回归另行保留。真实报告中的 `extractive_grounded_claim_rate` 低是因为 Critic 审核的是语义支持而该指标只做逐字匹配，不能解读成“只有20%回答正确”。

### 离线回归（保留，仅 SQLite/规则引擎，不是大模型效果）

`v1.0-test.md` 72 条合成集：离线抽取引擎 B2 动作 100%、Recall@5 100%、MRR@10 0.898、抽取式可追溯 100%，而纯向量 B1 Recall@5 95.8%、MRR@10 0.826。该报告只用于验证确定性检索/工作流回归；**不要写成 DeepSeek 或真实 LLM 的准确率**。真实评测以 `v2.0-deepseek-*` 为准，两者不混表。

## 自动测试（最终实跑）

```powershell
cd D:\aiproject\servicepilot\backend
$env:SERVICEPILOT_TEST_POSTGRES_URL="postgresql+psycopg://postgres@127.0.0.1:5432/servicepilot"
D:\Anaconda3\python.exe -X utf8 -m pytest
# 44 passed, 1 warning in 27.04s
```

- 原有审批/幂等/并发/重启/RBAC/注入/RAG 等 41 项 + 新增 3 项：运营总览权限/Prometheus、真实 Agent function calling+Critic MockTransport、真实 PostgreSQL+pgvector 扩展集成测试。真实模型 API 不在 CI 自动调用（需 Key、产生费用/网络依赖）；真实评测由独立脚本执行。
- warning 为 FastAPI/Starlette TestClient 依赖迁移提示，不影响测试。

## 安全、限制与诚信边界

**已经真实验证：** DeepSeek API 实网调用、PostgreSQL 线协议数据库、pgvector 向量列及 DB 内相似度排序、原生工具调用、Critic 实际返回、真实 tokens/延迟、运营聚合/审计、44 测试、审批在 DB 的幂等约束。

**没有/不能吹：**
- Docker 容器/Compose、公网 HTTPS 发布、真实企业 SSO/Secret Manager 未实跑；不要写“已生产上线”。
- Hashed n-gram embedding 不是预训练神经 embedding；未评估其他 embedding/reranker 的真实提升。pgvector 扩展/DB 是真实，但本机是 PGlite 开发运行时而非独立生产集群；Docker 版 PG16 配置未运行。
- Critic 降低虚假支持风险但**不保证语义永远正确**；真实 LLM 评测用规则代理，缺人工语义标注/校准 judge；面试必须说明。
- 限流为单进程内存；演示账号公开；合成数据；没有真实客户/公司数据；不接真实派单/企微/短信/CRM。
- `.env` 含用户提供的真实模型密钥且 gitignored；**任何时候不要把它提交、贴到 README、截图或前端**。

更详细：[架构](docs/architecture.md)、[数据来源](docs/data-provenance.md)、[评测方法](docs/eval-method.md)、[演示脚本](docs/demo-script.md)、[简历口径](docs/resume-bullets.md)、[ADR-003](docs/decisions/ADR-003-real-llm-postgres-agent.md)。

## 仓库结构

```text
servicepilot/
├─ backend/app/                    FastAPI API、LLM 适配器、Agent 工作流、pgvector Retriever、DB 模型/种子/审批
├─ backend/tests/                  44 自动化测试（含 Mock LLM Agent/PG 集成）
├─ backend/scripts/                合成数据生成、冻结评测集、种子
├─ frontend/                       原生 SPA：对话、证据抽屉、审批中心、运营总览、trace
├─ data/kb/raw + data/seed/        46 合成文档、演示数据
├─ eval/datasets/                  dev 36、test 72（v1.1）
├─ eval/reports/                   v1.0 离线回归 + v2.0 真实 DeepSeek 报告
├─ eval/run_eval.py                --engine local|real
├─ docs/                           ADR、架构、数据声明、评测方法、演示脚本、简历要点、截图
├─ Dockerfile / docker-compose.yml 标准 pgvector/pgvector:pg16 + API（本机 Docker 未实跑）
├─ requirements.txt / .env.example
└─ run.ps1 / 启动ServicePilot.bat
```

本地开发大文件 `.runtime/`（PGlite/Node packages）、`.deps/`（psycopg/pgvector wheel）、`.downloads/`、`.env` 均被 gitignore，不会上传 GitHub。GitHub 仓库只包含源码、合成数据、报告、截图与部署配置。

---

个人作品：徐斌 · 浙江财经大学人工智能本科 · 2027 届｜AI 编码助手参与实现与测试；真实模型/数据库/评测均为本次实际运行，边界如实披露。
