# ADR-001：离线优先的运行时与技术栈（v1 历史方案，数据库/生成部分已被 ADR-003 取代）

- 状态：已采纳
- **v2 更新（2026-12-23）**：用户提供了真实 DeepSeek API 与 GitHub 仓库并要求企业级升级。SQLite/离线确定性引擎已降级为自动化测试/无 Key 回退；默认生产路径已迁移至真实 PostgreSQL+pgvector 与真实 `deepseek-flash`，详见 [ADR-003](ADR-003-real-llm-postgres-agent.md)。本文保留为 v1 取舍历史记录。
- 日期：2026-12-23
- 背景：计划书原推荐 PostgreSQL/pgvector、React/Vite、OpenAI-compatible LLM 与 Docker；交付时本机环境为 Windows + Anaconda Python 3.13.5，**无 Docker、PyPI/npm 出网受限、无 LLM API Key**。用户当天需要可运行、可演示、可写简历的作品。

## 决策

1. 后端使用已安装的 FastAPI + Pydantic 2 + SQLAlchemy 2；**SQLite WAL** 替代 PostgreSQL 作为演示库，所有硬约束（角色、审批、幂等、外键、唯一键）由服务端与 SQLite 约束保证。
2. 检索在进程内用 numpy 计算 **本地 hashed n-gram 384 维向量**，自实现 BM25 并用 RRF 融合；不使用预训练 embedding/重排器。
3. 生成侧建立 `LocalAIEngine`（确定性抽取/规则）与 `OpenAICompatibleEngine`；默认本地模式无 Key 可运行，远程模式需配置后 smoke 与重评。
4. 前端用**原生 HTML/CSS/JS SPA**，FastAPI 同时托管静态文件；不引入 npm/React 构建。
5. 用 LangGraph 1.2.9 显式状态图；checkpointer 为内存实现，审批恢复的权威状态在 SQLite，执行器幂等；因此“人工审批可跨重启完成”，但不宣称任意运行中断点都可持久化恢复。

## 后果

- 正面：当天零网络依赖可运行；41 项测试稳定；模型、检索、前端可替换；数字真实可复现。
- 代价：不是生产架构；hashing 召回有语义局限；规则引擎不等同真实 LLM；没有容器/公网验收。
- 简历必须用实际栈：Python/FastAPI/SQLAlchemy/SQLite/LangGraph/BM25/RRF/原生前端；**不要写** PostgreSQL、pgvector、React、Docker、真实 LLM 准确率。
- 升级路径：用 `pgvector` 迁移向量、换中文 embedding、接真实模型并重评；接口与测试边界已隔离。
