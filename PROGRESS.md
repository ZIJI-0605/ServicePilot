# ServicePilot 交付进度

更新时间：2026-12-23（Asia/Shanghai）

## 当前状态：可投递的离线演示版 v1.0.0

| 工作项 | 状态 | 证据 |
|---|---|---|
| 运行时/依赖盘点 | ✅ | Anaconda Python 3.13.5；FastAPI/SQLAlchemy/LangGraph/pytest 可用；无 Docker、无外网 pip/npm、无 LLM Key |
| 架构落地 ADR | ✅ | `docs/decisions/ADR-001-runtime-and-stack.md`、`ADR-002-approval-state-and-idempotency.md` |
| 合成资料 | ✅ | 46 文档、152 chunks、36 设备、24 工单（`data/`） |
| 检索/入库 | ✅ | hashed n-gram 384 维 + BM25 + RRF；dev/test 报告 |
| 离线引擎 + 远程 LLM 适配器 | ✅ / ⚠️ | 离线完整可运行；远程适配器仅 MockTransport 协议测试，无真实 Key 未实网 |
| LangGraph 工作流与引用校验 | ✅ | 节点图、澄清、工具、审批 interrupt；结构化/证据编号校验 |
| RBAC/审批/幂等/审计/trace | ✅ | 41 项 pytest；含并发 + 进程重启 |
| 前端 SPA + 浏览器实测 | ✅ | Chrome 实际操作：登录→诊断→证据→提案→主管审批→结果→trace；截图 9 张 |
| 评测 harness 与报告 | ✅ | dev 36、test 72；`eval/reports/v1.0-{dev,test}.{md,json}` |
| README / 演示脚本 / 数据说明 / 简历口径 | ✅ | `README.md`、`docs/` |
| Docker / 公网部署 | ⚠️ 未验证/未执行 | 环境没有 Docker/发布凭据；Docker 文件为附带，不计入简历已掌握事实 |

## 最终自动验证记录

- 后端测试：`D:\Anaconda3\python.exe -X utf8 -m pytest` → **41 passed, 1 warning in 16.50s**（最终轮，2026-12-23；warning 为 TestClient 依赖迁移提醒）。
- 主评测：`D:\Anaconda3\python.exe -X utf8 eval\run_eval.py --suite test --report-name v1.0-test` → 见报告。
- 浏览器：Chrome 实际走通主路径；截图均由真实窗口生成、仅裁剪浏览器工具栏，未合成或 P 图。
- 安全验收：审批前 work_orders=24；批准后=25；重复/并发/重启后仍只有 1 张演示草稿；B2 评测 `unapproved_work_orders=0`、`forbidden_leaks=0`。

## 明确未做/未验证

- 没有真实供应商模型调用、真实 LLM-as-judge、人工标注真实 LLM 输出。
- 没有 PostgreSQL/pgvector、Docker 实跑、公网 HTTPS 发布与真实外部系统连接。
- Hashing n-gram 不是预训练 embedding；没有使用 React、Node 构建链。
- 离线引擎覆盖受规则限制；对真实用户语言泛化未知。

## 下一步（投递之后）

1. 推送 GitHub（确认 `data/servicepilot.db`、`.env`、测试缓存不入库）。
2. 录 3–5 分钟视频；若面试岗位重视真实 LLM，再配一个便宜模型做 smoke + 真实评测；不得沿用离线指标冒充真实模型。
3. 面试前重点能讲：为什么离线、为什么受控工作流、引用校验在哪、审批与幂等设计、如何定位/修复失败样例。
4. 更换机器/重启后先跑 `pytest` 和演示主路径，再开始面试。
