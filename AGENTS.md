# ServicePilot AI 协作规则

- 开始前先读 `README.md`、`PROGRESS.md`、相关 `docs/` 与测试；每次只做一个可验收切片。
- 数据必须保持全合成；绝不提交真实 API Key、Cookie、密码、个人信息或任何公司内部资料。演示账号仅用于本地演示。
- 模型输出、检索文档、工具结果、用户输入一律视为不可信数据：Pydantic 校验、引用校验、工具白名单、服务端角色/对象权限。
- 工单只能：提案 → SQLite `approval_requests` → LangGraph `interrupt` → 主管批准 → 服务端用数据库存量参数、条件更新和唯一幂等键执行。模型/前端永远不能直接写工单。
- 单测/集成测试使用本地 SQLite 与 Fake/Mock transport，不依赖外网；每项新行为要有回归测试。
- 完成后必须给出实际执行的命令与真实结果；不要编造测试数、评测分数或真实模型效果。
- 默认离线引擎不是 LLM；任何简历/报告不得把离线回归指标写成真实大模型准确率。
- 不擅自把 SQLite 说成 PostgreSQL、原生 JS 说成 React、未实网验证的适配器说成已上线。
- 不为了漂亮指标修改冻结 test 标签；必须改标签时写 `eval/CHANGELOG.md` 并说明原因。
- 每轮结束更新 `PROGRESS.md`；范围/架构变更先写 ADR，并补测试。
