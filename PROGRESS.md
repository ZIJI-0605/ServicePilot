# ServicePilot 交付进度 v2

更新时间：2026-12-23（Asia/Shanghai）  
当前状态：**企业级工程作品/准生产架构 v2.0.0，可运行、可验证、真实 DeepSeek + PostgreSQL/pgvector + Agent；非已上线生产系统。**

## 本轮 v2.0 完成项

| 工作项 | 状态 | 实际证据 |
|---|---|---|
| 真实 DeepSeek API | ✅ 实网验证 | `/v1/models` 实测 `deepseek-flash`、`deepseek-v4-pro`；真实 `deepseek-flash` 完成诊断/工具规划/Compose/Critic；thinking disabled；真实 usage/tokens 记录；密钥仅本机 `.env`（gitignored，不显示/不提交） |
| 真实 PostgreSQL + pgvector | ✅ 本机实跑 | PGlite 0.6.4 PostgreSQL 19.0 WASM 线协议 127.0.0.1:5432 + pgvector extension；SQLAlchemy/psycopg3；`chunks.embedding` `udt_name=vector`；DB 内 `<=>`；主库 46 docs/152chunks/36devices/24orders/4users 已 seed |
| 原生 tools / function calling Agent | ✅ 实网+Mock 测试 | `plan_tools` 发原生 tools/tool_calls；实际输出 `lookup_device({"serial_no":"DEMO-CAM-0001"})`；模型只选白名单；服务端参数校验；`planner=llm-function-calling` trace |
| Critic 二次事实审核 | ✅ 实网+Mock | `review_answer` 独立 DeepSeek 调用，失败带 issues 重写一次，再失败安全中止；trace 记录 passed/issues/unsupported_count；结果在真实 dev 中可观察 |
| 引用/安全校验升级 | ✅ | 确定性 guardrail 裁剪无证据/无效引用 claims（不把未支持内容给用户）；意图纠正/待建单上下文继承；RBAC/对象隔离保留 |
| 企业运营 | ✅ | 主管运营驾驶舱（真实聚合 KPI/运行时/运行与工单分布/知识构成/审计）、`admin/overview`、`admin/audit-logs`、Prometheus `/metrics`；前端新增导航与渲染 |
| 自动测试 | ✅ **44 passed** | `pytest` 实跑 29.96s/最终27.04s（多次）；原41项 + 运营权限/Prometheus + Mock function-calling/Critic + 真实PG+pgvector集成；1 warning TestClient deprecation |
| 真实模型评测（最终） | ✅ dev36 | `eval/reports/v2.0-deepseek-dev.{md,json}`：意图100%、最终动作91.7%、Recall@5 100%、MRR@10 0.856、工具精确100%、真实input 147756/output18859 tokens、p50 4541.85ms/p95 12575.84ms、6失败点；只跑真实dev，未跑真实test |
| 离线回归 | ✅ 保留 | v1.0-dev/test仍为离线规则引擎/SQLite报告，绝不与真实DeepSeek混写 |
| 文档/口径 | ✅ | README、architecture、eval-method、data-provenance、demo-script、resume-bullets、ADR-003、AGENTS、本PROGRESS、eval/CHANGELOG 已更新 v2；简历 Word/PDF 同步中 |
| 部署文件 | ✅ 有配置 / ⚠️ 容器未实跑 | `docker-compose.yml` pgvector/pgvector:pg16 + API + healthcheck；本机没有 Docker，未实跑不吹；`run.ps1` 本机支持 embedded sidecar |

## 重要工程决策/踩坑

- 管理员/受限令牌无法起原生 PG initdb → 用 PGlite 真实 PostgreSQL WASM sidecar 提供 PostgreSQL 线协议（非 SQLite、非 mock 数据库）。
- PGlite 多连接复用 + psycopg prepared statement 同名冲突 → SQLAlchemy PG connect_args `prepare_threshold=None`；重启清理。
- PGlite 单后端嵌套 Session 死锁：`_node_call_read_tools` 外层事务未关时 `_span` 新 Session 会卡死 → 收集 span metadata，关 Session 后统一写入；生产事务也更短。修复后真实 dev 全部 36 条完整跑完。
- PGlite `CREATE DATABASE servicepilot_eval` 返回成功但多库未真正隔离，eval 数据实测落入同后端（Chrome曾看到dev-*会话）→ **评测完成后已 Base.drop_all/create_all + seed/ingest 重置主库；随后 Chrome 用真实 DeepSeek 新建 1 条诊断会话用于最终验收截图（1会话/1运行/24初始工单、审批前0写入），不是评测历史残留**。文档/README/ADR明确标注本地不声称多库隔离，真实独立PG上才应物理隔离。
- DeepSeek 网络偶发 TLS EOF/keepalive 卡住 → 短连接 `Connection: close`、trust_env=False、25s 硬超时、指数退避4次，避免无限等；真实测速后 thinking disabled。
- 真实模型 dev 评测暴露 prompt/路由/校验问题 → 通过待建单上下文继承、具体标识符业务查询路由、能力 query 路由、确定性裁掉无引用 claims 等通用修复；不修改冻结数据标签。最终真实dev比首轮明显改善，6失败点仍保留。

## 最终验证命令与结果（实际运行）

```powershell
# 44项测试（含真实PG集成；pytest环境变量设置 SERVICEPILOT_TEST_POSTGRES_URL）
cd D:\aiproject\servicepilot\backend
D:\Anaconda3\python.exe -X utf8 -m pytest
# -> 44 passed, 1 warning in 27.04s（最后一次）

# 真实 dev36 评测（实际花费API tokens）
cd D:\aiproject\servicepilot
D:\Anaconda3\python.exe -X utf8 eval\run_eval.py --engine real --suite dev --report-name v2.0-deepseek-dev --modes hybrid
# -> intent=1.000 action=0.917 recall@5=1.000 grounded=0.205 p95=12576ms failures=6
```

- 审批/幂等历史验证仍有效：批准前0写入、重复/并发/重启只1张草稿；v2 最终真实dev评测 `unapproved_work_orders=0`、`pending_approvals_at_end=0`、`forbidden_leaks=0`。
- 真实评测最终2条HTTP级失败（Critic 两次未过1条；回答结构校验两次未过1条）是安全失败，已记录不是隐藏。E-03能力问题仍会先问症状→clarify 而非直接refuse，下一轮可改。
- 实际服务：FastAPI :8000、PGlite sidecar :5432；需保持后台任务/或 `run.ps1` 重启。此前旧SQLite uvicorn已停止，不再对外提供旧引擎。

## 明确未做/未验证（必须诚实）

- 未做 Docker/Compose 实跑（环境无 Docker）；未公网发布/HTTPS/SSO/密钥管理；没有真实业务系统、客户数据或公司内部资料（全合成）。
- 不是独立生产 PostgreSQL 集群：本机为 PGlite 线协议开发运行时；容器配置待有 Docker 环境验证。
- 真实模型只跑 dev36；未跑真实 test72（费用/时间）；无人工双标/独立 LLM judge/其他模型对比；规则代理指标不能称“大模型准确率”；Critic不是正确性证明。
- `extractive_grounded_claim_rate`真实模型仅20.5%是逐字匹配低估同义改写，不是语义正确率；报告已解释。
- PGlite本地多连接/运维语义与独立PG不同；限流单进程内存；演示账号公开；未做真实生产安全审计/SLA。
- 尚未 git commit/push 到 GitHub（下一步），推送前必须再次检查 `.env/.runtime/.deps/.downloads/缓存` 全部 ignored、无密钥泄露；远程仓库目前可能只有空 README，需整合后推送。

## 下一步

1. 更新简历 Word/PDF 为 v2 真实口径，重新渲染确认单页；核对不夸大。
2. Chrome 最终界面截图验证（真实 DeepSeek 诊断+工具+trace+运营驾驶舱），更新 docs/screenshots。
3. git status/diff审计、配置 remote、整合 GitHub main、commit/push；如凭据失败如实告知用户。
4. 后续可选：真实 test72评测；Docker实跑；E-03/E-02词句/Critic稳健性改进；真人语义评估。
