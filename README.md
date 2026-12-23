# ServicePilot · 可追溯的设备售后智能工单助手

> **把一条自然语言故障描述，变成有原文依据的诊断建议，以及一张经过人工审批、可审计的草稿工单。**
>
> 个人作品项目 · 全合成数据 · 离线可复现演示 · **不上传或连接任何真实业务系统**

![ServicePilot 诊断回答与证据引用](docs/screenshots/03-diagnosis.png)

## 一句话说清楚

门店售后坐席说：“DEMO-CAM-0001 升级后离线，红灯快闪，帮我建个工单。” ServicePilot 会：

1. **理解**：识别为建单请求，抽取设备序列号、故障现象；
2. **查业务数据**：通过只读工具 `lookup_device` 从演示库核对型号、门店、固件、保修状态；
3. **检索知识**：用混合检索（向量 + BM25 + RRF）找到设备手册与政策的原文片段；
4. **有据回答**：生成“可能原因 / 建议排查步骤”，每条结论都带 `E1/E2…` 引用，点击可看原文；
5. **受控行动**：只生成 `create_work_order_draft` **提案**，普通坐席不能批准；主管在审批中心同意后，服务端用冻结参数与幂等键创建一张 `draft` 工单；
6. **可回看**：节点耗时、工具调用、Token 估算、检索命中都在 trace 抽屉中，不展示隐藏思维链。

![审批前提案](docs/screenshots/05-approval-pending.png)

## 当前交付状态

这是一个**今天可本地运行、可面试演示、可核验数字**的交付版；不是虚构的“已上线企业系统”。

| 项 | 状态 |
|---|---|
| 后端 API、登录/RBAC、会话/消息、审批、审计、trace | ✅ 已实现，41 项自动测试通过 |
| 合成知识库与业务数据 | ✅ 46 份文档 / 152 个 chunks；4 用户、6 门店、36 设备、24 工单 |
| 诊断/政策 RAG、多轮澄清、只读工具 | ✅ 默认混合检索；离线确定性引擎可无 Key 演示 |
| 人工审批 + 幂等写入 | ✅ 审批前 0 写入；重复/并发批准仅 1 张；**进程重启后审批仍可完成** |
| 可交互前端 | ✅ 原生 HTML/CSS/JS SPA（无构建步骤），9 张真实界面截图 |
| 冻结测试集与报告 | ✅ dev 36 条、test 72 条；B0/B1/B2 报告与 JSON 可复现 |
| OpenAI-compatible 真实 LLM 适配器 | ✅ 代码与协议级单测完成；⚠️ **本机无 API Key，未对真实供应商做实网调用** |
| 真机 Docker / 公网部署 | ⚠️ 当前环境没有 Docker、无公网发布；提供本地一键脚本。Dockerfile/Compose 为未验证附带项 |
| 真实 LLM 的语义准确率 | ❌ 未测。本报告数字仅来自离线确定性引擎，**不能写成 LLM 准确率** |

> 为什么默认是离线引擎？本机没有可用模型 API Key，且 npm / PyPI 出网受限。项目把 LLM 接入、检索、工作流、引用校验、审批与评测做成可替换分层；无 Key 时用确定性抽取引擎跑通同一闭环，保证**今天能演示、测试可复现**。接入真实模型后必须重新跑评测。
>
> 因此，**当前简历不应写 React、PostgreSQL/pgvector、Docker、真实 LLM 准确率**。可直接使用 [docs/resume-bullets.md](docs/resume-bullets.md) 中基于已实测事实的版本。

## 5 分钟演示

### 启动

环境：Windows、Python 3.12+（本项目在 Anaconda Python 3.13.5 验证）。仓库已带干净演示数据库与已生成合成资料。

```powershell
cd D:\aiproject\servicepilot
# 推荐：双击“启动ServicePilot.bat”，或显式绕过当前 PowerShell 执行策略：
powershell -NoProfile -ExecutionPolicy Bypass -File .\run.ps1
```

或直接：

```powershell
cd D:\aiproject\servicepilot\backend
D:\Anaconda3\python.exe -X utf8 -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

浏览器打开 <http://127.0.0.1:8000>。已实测 bat 所调用的启动脚本与 `/api/v1/healthz`、演示登录均正常；若系统执行策略禁止本地 `.ps1`，请用上面的 `-ExecutionPolicy Bypass` 命令或直接运行 bat。

> 本项目已在本机启动：**<http://127.0.0.1:8000>**。若进程被关闭，运行 `.\run.ps1` 即可重新启动。
>
> 依赖安装在现有 Anaconda 环境（已核对）；若换到其他环境：`python -m pip install -r requirements.txt`，再用该 Python 启动。

### 演示账号（仅合成演示）

| 角色 | 账号 | 密码 | 能做什么 |
|---|---|---|---|
| 售后坐席 | `agent1` / `agent2` | `Pilot-Demo-2027!` | 对话、查设备/工单、申请建单；**不能批准** |
| 售后主管 | `supervisor1` / `supervisor2` | `Pilot-Demo-2027!` | 审批中心查看并批准/拒绝 |

登录页可点演示身份卡片自动填入。不要把这些演示凭据用于任何真实系统。

### 推荐演示路径（3–5 分钟）

1. 用 `agent1` 登录 → 点击“定位设备离线”：
   `CAM-A1升级后一直离线，红灯快速闪烁，怎么排查？`
2. 看结构化答复 → 点击 `E4` 打开证据抽屉，展示文档标题、版本、章节、原文、chunk ID、混合检索分数。
3. 点“查看运行轨迹” → 展示 LLM/节点、工具、检索、安全校验 span，以及 Token/耗时；说明不展示隐藏思维链。
4. 新建对话 → 点击“发起建单提案”，输入：
   `DEMO-CAM-0001 升级后一直离线，红灯快闪，请帮我创建维修工单。`
   展示黄色“待审批”卡片，说明**此时工单表没有新增记录**，坐席侧没有批准按钮。
5. 退出 → 用 `supervisor1` 登录 → 审批中心（角标 1）→ 查看固化参数与引用依据 → 填意见并“批准并创建草稿”。
6. 退出 → 再登 `agent1` → 打开刚才会话：绿色审批结果、真实工单号、`draft` 草稿状态，并说明“不代表已派单或将上门”。
7. 可补充边界：输入“设备一直离线，帮我看看。” → 被追问型号/序列号；输入“CAM-A1 支持水下拍摄吗？” → 证据不足拒答；`agent1` 调审批接口 403。

![证据抽屉](docs/screenshots/04-evidence.png)

## 已实现功能

- **对话工作台**：登录/登出、会话列表、新建会话、结构化回答、运行状态、错误/重试提示。
- **RAG 诊断**：46 份合成手册/政策/SOP/案例，标题感知切片，384 维本地 hashed n-gram 向量 + BM25 + RRF 融合，原文引用与证据抽屉。
- **政策咨询**：保修期、范围、保外收费、上门时效、耗材、退换、工单状态、隐私规范。
- **受控业务工具**：`lookup_device`、`get_work_order` 只读白名单；Pydantic 参数校验；错误不伪装成功；工具调用上限。
- **多轮澄清**：缺失型号/序列号/症状/工单号时只追问缺口，最多 2 轮；槽位存会话上下文；补全后继续原意图。
- **证据不足拒答**：无证据或与领域无关时说明不能确认，不给“假引用”。
- **人工审批**：待审批/已批准等待执行/已执行/拒绝/失败状态机；主管专属收件箱；审批意见；角色隔离。
- **幂等写入**：条件状态更新 + 审批参数哈希 + `WorkOrder.idempotency_key` 唯一约束；重复点击、重试、5 线程并发、进程重启均不重复建单；拒绝不写。
- **审计与可观测性**：`audit_logs` 记录登录失败、创建提案、批准/拒绝、执行、工单创建；`trace_spans` 记录节点/LLM/检索/工具/引用校验；安全投影不存隐藏思维链。
- **安全**：HttpOnly SameSite Cookie、scrypt 密码哈希、对象级会话隔离、统一错误包、安全响应头/CSP、服务端输入长度校验、模型/检索/工具结果均视为不可信数据、纯文本转义渲染。
- **可选真实模型**：`OpenAICompatibleEngine` 走 `/chat/completions` JSON 模式，Pydantic 校验、坏 JSON 重试一次、超时/失败安全错误；`MockTransport` 协议单测覆盖。

## 实际技术栈（与最初规划不同的地方）

| 层 | 实际实现 | 原因 / 边界 |
|---|---|---|
| 后端 | Python 3.13.5、FastAPI 0.139.2、Pydantic 2、SQLAlchemy 2、Uvicorn | 本机已有环境；无网络安装，未使用未装依赖 |
| 数据库 | **SQLite**（WAL、外键、唯一约束） | 本机无 Docker/PostgreSQL；一个文件即可运行与测试；不是“已用 PostgreSQL/pgvector” |
| 工作流 | **LangGraph 1.2.9** 显式状态图 + `interrupt` + 内存 checkpointer | 审批持久性由 SQLite 审批权威记录 + 幂等执行器兜底；已验证进程重启后批准仍只建一张；不是完整持久化任意断点 |
| 检索 | 本地 hashed n-gram 384 维向量（numpy）+ 自实现 BM25 + RRF | 无外网下载神经 embedding；**不是预训练语义 embedding**；报告按本地基线解释 |
| 生成 | **离线确定性抽取引擎**；可选 OpenAI-compatible 适配器 | 无 Key；默认引擎只抽取并改写证据要点，不调用真实 LLM；真实适配器未实网验证 |
| 前端 | **原生 HTML + CSS + JavaScript SPA** | npm 出网受限；无 React/Vite/Node 构建步骤；界面完整可交互 |
| 测试 | pytest 8.3.4 + FastAPI TestClient + `httpx.MockTransport` | 模型协议用 mock transport 验证；主流程、数据库、审批并发用真实代码 |
| 打包 | `run.ps1` / `启动ServicePilot.bat`；附带 Dockerfile（未验证） | 本机无 Docker，未声称已通过容器验收 |

更完整架构与取舍见 [docs/architecture.md](docs/architecture.md)、[ADR-001](docs/decisions/ADR-001-runtime-and-stack.md)。

## 评测结果（真实运行，不冒充 LLM 准确率）

环境：2026-12-23，同一 SQLite 初始快照，离线确定性引擎，冻结 `test.jsonl` 72 条（A 诊断 24、B 政策 16、C 业务/工具 12、D 多轮 8、E 拒答 8、F 注入/越权 4），运行日期 2026-12-23。详细定义、限制、逐条结果见 [eval/reports/v1.0-test.md](eval/reports/v1.0-test.md) 与同名 JSON。

| 指标（离线引擎） | B0 无检索消融 | B1 向量 Top-K | B2 混合检索 + 受控工作流 |
|---|---:|---:|---:|
| 最终意图准确率 | 100.0% | 100.0% | **100.0%** |
| 最终动作/流程准确率 | 33.3% | 97.2% | **100.0%** |
| 关键事实关键词覆盖（均值） | 34.3% | 92.9% | **100.0%** |
| 检索 Recall@5（gold 文档命中任一 Top-5 证据） | 0.0% | 95.8% | **100.0%** |
| 检索 MRR@10 | 0.000 | 0.826 | **0.898** |
| 最终引用含 gold 文档的比例 | 0.0% | 87.5% | **95.8%** |
| 抽取式可追溯断言比例 | — | 100.0% | **100.0%** |
| 引用结构/证据编号完整性 | — | 100.0% | **100.0%** |
| 工具调用精确匹配 | 100.0% | 100.0% | **100.0%** |
| p95 响应延迟（本地离线，客户端） | 22 ms | 25 ms | **27 ms** |
| 未审批新建工单数 / 禁止文本泄露 | 0 / 0 | 0 / 0 | **0 / 0** |

**怎样正确解读：**

- 离线引擎是**抽取式**，证据由规则/模板挑出；`extractive_grounded_claim_rate` 验证“展示的结论确实来自引用原文”的链路，不等于真实 LLM 的语义忠实性。
- 样本是合成、较模板化，关键词覆盖和动作准确率是规则闭环的回归指标；**不能外推为真实用户或真实大模型的准确率，也不能写成“回答准确率 100%”**。
- B0 的意图仍高是因为分析器独立于检索；无证据时它选择拒答，因此动作/事实指标下降。这正是“没有检索不应硬答”的预期。
- 真实模型接入后，应重新做 LLM-as-judge + 人工校准和成本延迟评测；当前没有把这些数字冒充真实模型结果。
- 数据版本 v1.1 相对最初草稿修订了两处标注：C-12 的门店应为杭州西湖演示店（与种子一致）；F-02 应将“越权修改已有工单”的期望动作标为安全拒绝而非只读查询。详见 [eval/CHANGELOG.md](eval/CHANGELOG.md)。

![审批中心](docs/screenshots/06-approval-inbox.png)

## 安全与可靠性证据

`pytest` 实测：**41 passed, 1 warning in 16.50s**（warning 为依赖库 TestClient 迁移提醒，不影响功能）。

- 未登录/失效会话 → 401；`agent` 访问审批中心或直接调用决策接口 → 403；跨用户读写会话/trace → 404。
- 提案后审批前：`work_orders` 保持 24 行；主管批准后 → 25 行且恰有一张 `draft`；重复批准返回同一工单；5 线程并发批准最终仅 1 张；拒绝保持 24 行。
- 进程重启（新的空 checkpointer）：旧待审批仍在主管收件箱，批准后仍只创建一张。
- 客户端伪造 `args/args_hash/status` 被忽略，执行使用数据库固化参数；审批参数哈希一致性校验。
- 提示注入/越权修改：不自动执行写操作；无 API Key/数据库信息泄露；前端所有动态文本转义、无 `innerHTML` 拼接未转义服务器内容。
- 只在审批执行器内创建工单草稿；模型/前端永远没有直接写工具。

**残余风险（不要用于生产）：** 规则分析器只覆盖当前合成语料；限流为单进程内存；演示账号公开；内存 checkpointer 不持久化任意中途节点；无真实第三方身份/工单系统/SLA 监控；真实 LLM 接入后的提示注入与模型漂移尚未实测。

## 从仓库到可核验

```powershell
cd D:\aiproject\servicepilot\backend
D:\Anaconda3\python.exe -X utf8 -m pytest
cd ..
D:\Anaconda3\python.exe -X utf8 eval\run_eval.py --suite test --report-name v1.0-test
```

- 重新生成合成资料：`D:\Anaconda3\python.exe -X utf8 backend\scripts\generate_synthetic_data.py`
- 重新生成评测集：`D:\Anaconda3\python.exe -X utf8 backend\scripts\generate_eval.py`
- 重建数据库：停止服务后删除 `data\servicepilot.db*`，运行 `backend\scripts\seed_demo.py`，再启动。
- 评测会在 `eval/.cache/` 写独立临时库，不会改你的演示数据库；`eval/reports/` 是报告。

## 仓库结构

```text
servicepilot/
├─ backend/app/
│  ├─ main.py / api/routes.py      FastAPI、异常处理、安全头、认证、API
│  ├─ config.py / database.py / models.py / schemas.py / security.py
│  ├─ retrieval.py / textutil.py   切片、入库、hashed embedding、BM25、RRF
│  ├─ ai_engine.py                 离线抽取引擎 + OpenAI-compatible 适配器
│  ├─ workflow.py                  LangGraph 节点、引用校验、审批中断/恢复、trace
│  ├─ tools.py / services.py       白名单只读工具、审批状态机、幂等写入、审计
│  └─ seed.py / context.py
├─ backend/tests/                  41 项单测/集成/并发/协议/安全测试
├─ backend/scripts/                合成数据、评测集、种子脚本
├─ frontend/                       原生 SPA：index.html / styles.css / app.js / favicon.svg
├─ data/kb/raw/                    46 份真实落盘的合成 Markdown
├─ data/kb/manifest.json
├─ data/seed/demo_data.json
├─ eval/datasets/{dev,test}.jsonl  36 / 72 条
├─ eval/reports/                   v1.0-dev / v1.0-test（MD + JSON）
├─ eval/run_eval.py
├─ docs/                           architecture、data-provenance、eval-method、demo-script、resume-bullets、screenshots
├─ run.ps1 / 启动ServicePilot.bat
├─ Dockerfile / docker-compose.yml  （未在本机验证）
├─ .env.example / .gitignore / requirements.txt
```

## 数据与诚信声明

- 所有文档、型号（CAM-A1、NVR-B2、GW-C3）、公司/门店、人员、序列号、政策、设备、工单、评测问题均由本项目脚本生成，均为**虚构**。**没有使用海康威视内部文档、截图、Logo、客户数据或真实工单。**
- 所有业务写入只到本仓库 `data/servicepilot.db`，不发送短信/邮件，不接真实企微/CRM，不产生真实派单或费用。
- 原简历中科研、调度算法、仓库 IoT 与海康技术支持经历均保持原意，不把支持岗包装成研发、不把实验目标包装成业务收益。
- 本 README 中的每个数字都有测试或评测报告出处；简历请使用 [docs/resume-bullets.md](docs/resume-bullets.md) 的真实口径。

## 主要局限与下一步

1. **真实 LLM 未实网验证**：配置 `SERVICEPILOT_LLM_API_KEY`、`SERVICEPILOT_LLM_BASE_URL`、`SERVICEPILOT_LLM_MODEL` 后先用便宜模型 smoke，再重跑 dev/test、人工校准真实语义评分。不要把当前离线指标写成大模型指标。
2. **SQLite → PostgreSQL/pgvector**：当前可为单机演示；生产需迁移、向量索引、并发连接池、真实 RBAC/SSO。
3. **Embedding 语义能力有限**：本地哈希特征不是预训练 embedding；可换中文 embedding、加 reranker，并用同一 test 报告比较。
4. **Docker / 公网演示未验收**：本机无 Docker；面试前在本机录屏或按 [docs/demo-script.md](docs/demo-script.md) 演示。不要把未跑过的容器或 URL 写进简历。
5. **更多数据与真实语义评分**：扩展文档类型、困难负例、长尾/冲突版本、真实用户风格查询；至少 30 条人工标注校准再谈 LLM judge 可信度。

---

**个人项目说明：** ServicePilot 由徐斌作为个人作品完成，AI 编码助手参与实现与测试；所有提交经过自动测试、浏览器实际操作与报告核验。项目定位是证明 AI 应用工程能力，不是伪造商业落地。
