# ServicePilot v2 AI 协作规则

- 开始前先读 `README.md`、`PROGRESS.md`、`docs/decisions/ADR-003-real-llm-postgres-agent.md` 与相关测试；一次只做一个可验收切片。
- 数据必须保持全合成；绝不提交真实 API Key、Cookie、密码、个人信息或任何公司内部资料。`.env` 已 gitignore；演示账号仅本地演示。
- **默认运行时是真实 LLM + 真实 PostgreSQL/pgvector**。SQLite/离线确定性引擎只是无外部依赖的单元测试与 fallback，不得称为默认生产路径。
- 模型输出、检索文档、工具结果、用户输入一律视为不可信数据：Pydantic 校验、引用校验、工具白名单、服务端角色/对象权限。
- Agent 只读工具可由原生 function calling 选择；写工单不在工具清单，只能：提案 → DB `approval_requests` → 主管批准 → 服务端用数据库存量参数、参数哈希、条件更新和唯一幂等键执行。Critic 审核失败/引用不合法时不得把未经验证的草稿输出给用户。
- 真实 LLM 结果必须来自实际 API 调用并记录 usage；不编造 tokens/延迟/准确率。规则/关键词代理评分要明确标注不是人工语义准确率。
- 网络调用必须有超时、重试与安全错误映射；不将密钥或原始异常体返回用户。测试中的真实外部调用要 mock，不产生意外费用。
- 不在日志/trace 保存 API Key、Authorization、完整 prompt 私密数据或隐藏 reasoning；只保存可见结构化结果/usage/安全投影。
- 不擅自把测试用 SQLite fallback 说成生产数据库，不把 Docker 未实跑说成已验证容器。
- 不修改冻结 test 标签来美化分数；必须改标签时写 `eval/CHANGELOG.md` 并说明原因；真实模型与离线报告分文件保存。
- 完成必须给出实际执行命令、真实输出与未验证边界；每轮更新 `PROGRESS.md`，重大变更写 ADR 并补测试。
