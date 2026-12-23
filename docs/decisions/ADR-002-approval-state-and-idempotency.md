# ADR-002：人工审批以数据库为权威、执行幂等

- 状态：已采纳
- 日期：2026-12-23

## 背景

LangGraph `interrupt()` 恢复时从节点开头重跑；仅依赖内存 checkpointer 无法承受进程重启。模型输出不可信，前端按钮也不可作为授权依据。

## 决策

1. 模型只生成受约束的 `WorkOrderProposal`，不持有写工具。独立节点幂等创建 `approval_requests(status=pending)`；审批前 `work_orders` 不新增。（v2 起持久化在 PostgreSQL，原则不变。）
2. 独立 `wait_for_approval` 节点无副作用，只调用 `interrupt()`；批准/拒绝只由主管 API 执行，服务端使用带 `WHERE status='pending'` 的条件 UPDATE 持久化决定。
3. 执行器只读取审批表：`args_json`、`args_hash` 是唯一权威；忽略客户端修改参数、哈希或状态。执行前再次验证门店/设备归属与设备状态。
4. `WorkOrder.idempotency_key = "approval:<approval_id>"` 唯一约束；写工单、状态 `executed`、结果与审计事件在事务中提交。重复/并发/重试用同一结果。
5. 进程重启丢失内存 checkpoint 时，决策 API 从审批表与固化参数直接执行并持久化同样的结果消息；已存在 outcome 时幂等返回。
6. 拒绝不执行写工具；已拒绝/已执行后相反操作 409；执行参数校验失败标 `failed` 并告知，不伪装成功。

## 验证

`backend/tests/test_approval_and_idempotency.py`：审批前不写、批准恰一、重复批准同 ID、5 线程并发仍一、拒绝不写、客户端伪造参数无效、新 app 实例（空 checkpointer）仍能批准并只建一张。
