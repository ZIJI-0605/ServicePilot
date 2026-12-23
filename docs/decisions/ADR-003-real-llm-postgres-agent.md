# ADR-003：真实 LLM + PostgreSQL/pgvector + 工具型 Agent 的企业级升级

- 状态：已采纳（v2.0.0）
- 日期：2026-12-23
- 触发：用户认为 v1 SQLite/离线确定性引擎“太 low”，要求真实数据库、Agent 与企业级完整度，并提供 DeepSeek API Key 与 GitHub 仓库。

## 决策

1. **真实生成模型：** 默认 `deepseek-flash`（由 `/v1/models` 实测确认可用），OpenAI-compatible Chat Completions；所有结构化任务使用 `thinking: disabled` 以保证确定性/低延迟，记录真实 API usage tokens。密钥仅存本机 `.env`（gitignored），不出现于仓库、日志或回答。
2. **真实关系数据库：** PostgreSQL 线协议 + `vector` 扩展；SQLAlchemy 的 embedding 列在 PG 上为原生 `vector(384)`，`Retriever.search` 使用 `embedding <=> CAST(:qvec AS vector)` 在数据库内计算 cosine；BM25/RRF 仍为进程内辅助。SQLite JSON 嵌入只用于无服务的单元测试。
3. **本地无 Docker 的演示：** 本机不能以管理员运行原生 PG 二进制。采用 PGlite 0.6.4（PostgreSQL 19.0 WASM）作为本地 PostgreSQL 线协议服务端 + `@electric-sql/pglite-pgvector`；psycopg3 通过 TCP 5432 连接，禁用服务器端 prepared statements 以兼容其多路复用器。这是开发/演示运行时；可移植生产栈在 `docker-compose.yml` 使用 `pgvector/pgvector:pg16`，但本机无 Docker 未实跑容器。
4. **真 Agent 行为：** 
   - 意图/槽位分析 LLM；
   - 原生 function calling（`tools` + `tool_calls`）由模型在只读工具白名单 `lookup_device/get_work_order` 中选择；服务端再校验参数、执行并记录 span；确定性槽位安全网只补齐明显缺失的读取；
   - RAG 回答由 LLM 基于编号证据生成；
   - 独立 **Critic** 二次 LLM 调用逐条核对引用原文与草稿；不通过则带着 issues 重写一次，再次不通过中止输出；
   - 写操作仍不暴露给模型工具，只能走“提案 → 主管审批 → 服务端幂等执行”。
5. **Enterprise controls：** `/api/v1/admin/overview` 运营驾驶舱（真实数据库聚合）、`/api/v1/admin/audit-logs` 审计查询、`/metrics` Prometheus 指标、前端“运营总览”；RBAC/对象隔离/审计/trace 沿用并复核。
6. **真实评测：** `eval/run_eval.py --engine real` 在 PostgreSQL eval 库 URL（默认 `servicepilot_eval`）上调用真实 DeepSeek，分别产出真实模型报告与保留的离线回归报告，严格分开，不用离线 100% 冒充真实模型。**边界：本机 PGlite 的 CREATE DATABASE 未实现真正隔离，评测数据实测落入同一后端；评测后已清空主库并重新 seed，交付为0会话干净状态。独立 PostgreSQL 上才可期待物理隔离。**

## 后果

- v1 的“完全离线、无 Key、零依赖”优势保留为 fallback/CI 单测（`LocalAIEngine`）；生产默认改为真实依赖，需 PG 与模型 Key。
- 真实调用增加了延迟/成本/网络故障面：适配器加指数退避重试（4 次）、超时映射、Pydantic 校验；真实成本金额未配置供应商单价，不编造，只列真实 tokens。
- 仍需诚实：这是企业级**作品/准生产架构**，不是已通过企业安全审计或承载真实业务的生产系统；公网部署/容器尚未实跑。
