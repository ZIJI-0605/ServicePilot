# ServicePilot v2 演示脚本（真实 DeepSeek + PostgreSQL）

> 建议 5–8 分钟。访问 <http://127.0.0.1:8000>。全部是合成数据/演示账号，不展示 API Key。

## 0. 开场定位（30 秒）

“ServicePilot 是企业级架构的售后 AI Agent 作品：真实 DeepSeek 规划只读工具并基于手册证据回答；独立 Critic 审核引用；主管审批后服务端幂等创建工单；PostgreSQL+pgvector 持久化并带运营驾驶舱。”

## 1. 登录与运行证明（30 秒）

- 坐席 `agent1 / Pilot-Demo-2027!` 登录。
- 打开 `/api/v1/readyz` 或 `/api/v1/meta`（新标签页）：`status=ready`、`engine_mode=remote`、`label=deepseek-flash`、`retrieval_mode=hybrid`。
- 强调：不是离线规则引擎；本机使用 PostgreSQL 线协议 PGlite sidecar + pgvector，Eval 报告是真实 API usage/延迟。
- 注意不要公开 `.env` 或 Key。

## 2. 真实 Agent 诊断 + 证据 + Trace（2 分钟）

输入：
> CAM-A1 升级后一直离线，红灯快速闪烁，怎么排查？

预期：
- Analyze 解析 `intent=diagnose`、型号 CAM-A1、症状“升级后离线/红灯快闪”。
- RAG 命中升级/离线/红灯不匹配等合成证据；回答包含“持续超过5分钟”“升级包型号匹配/PoE供电”等有出处内容。
- 打开“查看依据/证据抽屉”，看到引用手册/案例原文与版本。
- 打开 Trace：可见 `analyze_request`、`retrieve_evidence`、`compose_answer`、`review_answer`（Critic passed=true）、`validate_answer`，真实 input/output tokens、耗时。
- 若回答失败，应显示安全错误而非胡编；v2 的 Critic 若首次未过会带意见重写一次。

## 3. 原生 Function Calling 工具（1.5 分钟）

输入：
> 查一下设备 DEMO-CAM-0001 的保修状态。

预期：
- `business_query`，槽位 `serial_no=DEMO-CAM-0001`。
- Tool Planning Agent 通过**原生 function calling** 发出 `lookup_device({"serial_no":"DEMO-CAM-0001"})`；服务端白名单再校验后查真实 PG。
- Trace 中 `plan_tool_calls` metadata `planner=llm-function-calling`；`call_read_tools` 有 `lookup_device` span。
- 回答给出型号 CAM-A1、在保、截止 2028-03-14 等；事实来自工具结果，不是模型编造。
- 可再问：`WO-DEMO-1001 现在处理得怎么样了？`（查工单）。
- 对比普通诊断“CAM-A1 离线怎么办？”：没有具体标识符时不应调用工具（避免无意义权限使用）。

## 4. Human-in-the-loop 写操作（2 分钟）

### 坐席发起

输入（可两轮）：
> 帮我建一个维修工单。

预期第一轮：缺故障/序列号，澄清追问（不调用写工具，不写工单）。

输入：
> DEMO-CAM-0001 升级后离线，红灯快闪。

预期：
- 上下文继承待建单意图；工具先查设备（型号/门店/保修）。
- 回答显示“提案尚未写入工单，请主管在审批中心核对…”。
- 页面出现待审批卡片/状态 `awaiting_approval`；`work_orders` 数量尚未增加（审批前0写入）。
- 可展示 Trace 中 `propose_approval` 的 `write_performed=false`、`args_hash`。
- 关键：写工具没有暴露给模型；提案的结构化参数/证据由服务端固化。

### 主管批准

切换 `supervisor1 / Pilot-Demo-2027!` → 审批中心：
- 看到提案：设备、门店、问题摘要、优先级、证据、请求人。
- 点击批准：状态 `approved → executed`；恰好写入一张 `draft` 工单；显示“已创建草稿工单 WO-…”（以当次为准）。
- 再点/刷新/重启进程/重复批准：仍是同一张工单，不重复创建（幂等）。
- 新主管可拒绝另一提案：`rejected`，工单不增加。
- 说明：Agent/坐席不能自己批准（403）；审批后只创建合成演示库草稿，不真实派单/上门。

## 5. 运营驾驶舱 + Prometheus（1 分钟）

主管登录后点左侧 **运营总览**：
- KPI 卡：DeepSeek 模型、文档/Chunks、工单/已执行、Agent运行/待审批、Avg延迟、真实 tokens。
- 运行时面板：`postgresql`、`pgvector (pgvector extension)`、`openai-compatible · deepseek-flash`、LangGraph/HITL。
- 图：Agent 运行状态、工单状态、知识库文档构成；最近审计事件。
- 点“刷新数据”重新从 DB 取数；数据不写死。
- 新标签 `/metrics`：Prometheus 文本，请求计数/延迟直方图（给面试官看可读的头几行）。

## 6. 真实评测报告与自动测试（1 分钟）

- 打开 `eval/reports/v2.0-deepseek-dev.md`：注明**真实 deepseek-flash**、样本36、实际tokens/延迟、规则代理评分与失败列表；不是人工语义准确率。
- 强调与 `v1.0-test.md` 离线规则回归严格分开，不能拿离线 100% 冒充模型。
- `pytest`：**44 passed**，含真实PostgreSQL+pgvector集成测试、原生工具规划+Critic协议测试、41项审批/并发/重启/RBAC原测试。
- 坦诚边界：Docker 未实跑、PGlite 本地运行时、合成数据、Critic非证明、未公网生产部署。

## 7. 常见追问口径

- **“你的 Agent 是不是只是提示词套壳？”** → 不是：有结构化状态图、原生 tools/function calling、模型选工具但服务端白名单、Critic 二次审核、trace真实tokens；写操作严格人工审批+幂等 DB 执行。可展示 Trace。
- **“数据库是不是 SQLite？”** → 默认运行是真实 PostgreSQL 线协议 + pgvector `vector(384)`；SQLite仅隔离单测 fallback，不冒充生产。
- **“DeepSeek 准确率多少？”** → 真实 dev 36 条规则代理指标（以当前最终报告为准），如 intent/action/Recall@5/真实p50,p95/tokens；说明这是合成集上代理指标，不是人工语义准确率，也不是别的模型/真实业务效果。
- **“真的生产可用吗？”** → 不吹：企业级工程作品/准生产架构，还缺独立PG公网部署、SSO、密钥管理、人工校准、真实业务系统集成；目前全合成。
