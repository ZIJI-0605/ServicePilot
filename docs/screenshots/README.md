# 当前 v2 截图（真实 Chrome + 真实 DeepSeek + PostgreSQL）

截图均由本次在 Chrome 实际打开 <http://127.0.0.1:8000> 后通过 CUA 获取的窗口截图保存（PNG仅做格式转换，不 P 图/不合成）；只读取页面本身，不包含 Key/密码输入/Authorization。

| 文件 | 内容 |
|---|---|
| `01-login.png` | v2 登录页：合成数据声明、演示账号快捷登录 |
| `02-workspace.png` | v2 工作台空状态：真实模型徽标 `deepseek-flash / OpenAI-compatible`（与v1“离线确定性引擎”区分） |
| `03-diagnosis.png` | 真实 DeepSeek 调用的 CAM-A1 升级后离线/红灯快闪诊断：结构化 findings/steps、E2/E6/E9等可点引用，Answer 标记故障诊断 + deepseek-flash |
| `09-trace.png` | 同一真实 run 的 trace：分析/合并/检索/生成/Critic 审核各 span 耗时，真实 Token usage（输入4018/输出560），Critic审核通过。注：该截图拍摄于前端把“估算 Token”文案改为“Token 用量”之前，数值是真实API usage，界面标签已于源码修正 |
| `10-overview.png` | 主管真实运营总览：deepseek-flash、PostgreSQL、pgvector、46 docs/152 chunks、24工单、真实运行KPI与状态分布 |

> `archive-v1/` 中的 04–08 是 v1 离线确定性引擎阶段的历史审批/证据截图，仅留历史记录；包含旧徽标，不代表 v2 当前界面。当前 README/简历只用上表的 v2 截图。
