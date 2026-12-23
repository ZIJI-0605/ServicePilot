"""Approval, idempotent work-order creation, audit and serialization services."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from . import models
from .schemas import PRIORITY_LABELS, STATUS_LABELS, WorkOrderProposal


class ServiceError(Exception):
    def __init__(self, code: str, message: str, status_code: int = 400):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


def iso(value: datetime | None) -> str | None:
    return value.isoformat(timespec="seconds") if value else None


def public_evidence(ev: dict[str, Any]) -> dict[str, Any]:
    return {
        "label": ev.get("label"),
        "chunk_id": ev.get("chunk_id"),
        "doc_id": ev.get("doc_id"),
        "title": ev.get("title"),
        "doc_type": ev.get("doc_type"),
        "section": ev.get("section_path"),
        "version": ev.get("version"),
        "effective_date": ev.get("effective_date"),
        "excerpt": ev.get("excerpt"),
        "content": ev.get("content"),
        "score": ev.get("score"),
        "vector_score": ev.get("vector_score"),
        "lexical_score": ev.get("lexical_score"),
        "retrieval_route": ev.get("retrieval_route"),
    }


def add_audit(
    session: Session,
    *,
    actor_id: str | None,
    actor_role: str,
    action: str,
    resource_type: str,
    resource_id: str,
    run_id: str | None = None,
    from_state: str | None = None,
    to_state: str | None = None,
    metadata: dict[str, Any] | None = None,
) -> None:
    session.add(
        models.AuditLog(
            actor_id=actor_id,
            actor_role=actor_role,
            action=action,
            resource_type=resource_type,
            resource_id=resource_id,
            run_id=run_id,
            from_state=from_state,
            to_state=to_state,
            metadata_json=metadata or {},
        )
    )


def serialize_user(user: models.User) -> dict[str, Any]:
    return {
        "id": user.id,
        "username": user.username,
        "display_name": user.display_name,
        "role": user.role,
    }


def serialize_approval(session: Session, approval: models.ApprovalRequest) -> dict[str, Any]:
    requester = session.get(models.User, approval.requested_by)
    decider = session.get(models.User, approval.decided_by) if approval.decided_by else None
    return {
        "id": approval.id,
        "run_id": approval.run_id,
        "conversation_id": approval.conversation_id,
        "requested_by": approval.requested_by,
        "requested_by_name": requester.display_name if requester else "未知用户",
        "action_type": approval.action_type,
        "action_label": "创建维修工单草稿",
        "args": approval.args,
        "args_hash": approval.args_hash,
        "evidence_ids": approval.evidence_ids,
        "evidence": approval.evidence_snapshot or [],
        "reason_summary": approval.reason_summary,
        "status": approval.status,
        "status_label": {
            "pending": "待审批",
            "approved": "已批准，等待执行",
            "rejected": "已拒绝",
            "executed": "已批准并创建草稿",
            "failed": "执行失败",
        }.get(approval.status, approval.status),
        "decided_by": approval.decided_by,
        "decided_by_name": decider.display_name if decider else None,
        "decided_at": iso(approval.decided_at),
        "decision_comment": approval.decision_comment,
        "executed_at": iso(approval.executed_at),
        "result": approval.result_json,
        "created_at": iso(approval.created_at),
        "updated_at": iso(approval.updated_at),
    }


class ApprovalService:
    def __init__(self, *, max_tool_calls: int = 4):
        self.max_tool_calls = max_tool_calls

    @staticmethod
    def args_hash(args: dict[str, Any]) -> str:
        canonical = json.dumps(args, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    def create_pending(
        self,
        session: Session,
        *,
        run_id: str,
        conversation_id: str,
        requested_by: str,
        requested_by_role: str,
        args: dict[str, Any],
        evidence: list[dict[str, Any]],
        evidence_ids: list[str],
        reason_summary: str,
    ) -> models.ApprovalRequest:
        digest = self.args_hash(args)
        existing = session.execute(
            select(models.ApprovalRequest).where(
                models.ApprovalRequest.run_id == run_id,
                models.ApprovalRequest.action_type == "create_work_order_draft",
                models.ApprovalRequest.args_hash == digest,
            )
        ).scalar_one_or_none()
        if existing is not None:
            return existing
        allowed_ids = set(evidence_ids)
        snapshot = [public_evidence(ev) for ev in evidence if ev.get("label") in allowed_ids]
        approval = models.ApprovalRequest(
            id=models.new_id(),
            run_id=run_id,
            conversation_id=conversation_id,
            requested_by=requested_by,
            action_type="create_work_order_draft",
            args=args,
            args_hash=digest,
            evidence_ids=sorted(allowed_ids),
            evidence_snapshot=snapshot,
            reason_summary=reason_summary,
            status="pending",
        )
        session.add(approval)
        try:
            session.flush()
        except IntegrityError:
            session.rollback()
            return session.execute(
                select(models.ApprovalRequest).where(
                    models.ApprovalRequest.run_id == run_id,
                    models.ApprovalRequest.action_type == "create_work_order_draft",
                    models.ApprovalRequest.args_hash == digest,
                )
            ).scalar_one()
        add_audit(
            session,
            actor_id=requested_by,
            actor_role=requested_by_role,
            action="approval.created",
            resource_type="approval_request",
            resource_id=approval.id,
            run_id=run_id,
            to_state="pending",
            metadata={"action_type": approval.action_type, "args_hash": digest},
        )
        session.flush()
        return approval

    def decide(
        self,
        session: Session,
        *,
        approval_id: str,
        decision: str,
        comment: str | None,
        supervisor_id: str,
        supervisor_role: str,
    ) -> models.ApprovalRequest:
        approval = session.get(models.ApprovalRequest, approval_id)
        if approval is None:
            raise ServiceError("NOT_FOUND", "未找到该审批请求", 404)
        target = "approved" if decision == "approve" else "rejected"
        if decision == "approve":
            if approval.status in {"rejected", "failed", "cancelled"}:
                raise ServiceError("APPROVAL_NOT_PENDING", "该审批已结束，不能再次批准", 409)
            if approval.status in {"approved", "executed"}:
                return approval
        else:
            if approval.status in {"approved", "executed", "failed"}:
                raise ServiceError("APPROVAL_NOT_PENDING", "该审批已批准或执行，不能再拒绝", 409)
            if approval.status == "rejected":
                return approval
            if approval.status != "pending":
                raise ServiceError("APPROVAL_NOT_PENDING", "该审批当前不可决策", 409)

        now = models.utcnow()
        result = session.execute(
            update(models.ApprovalRequest)
            .where(
                models.ApprovalRequest.id == approval_id,
                models.ApprovalRequest.status == "pending",
            )
            .values(
                status=target,
                decided_by=supervisor_id,
                decided_at=now,
                decision_comment=(comment or "").strip()[:500] or None,
                updated_at=now,
            )
        )
        if result.rowcount == 1:
            action = "approval.approved" if decision == "approve" else "approval.rejected"
            add_audit(
                session,
                actor_id=supervisor_id,
                actor_role=supervisor_role,
                action=action,
                resource_type="approval_request",
                resource_id=approval_id,
                run_id=approval.run_id,
                from_state="pending",
                to_state=target,
                metadata={"args_hash": approval.args_hash, "comment_present": bool(comment)},
            )
            session.commit()
        else:
            session.rollback()
        session.expire_all()
        return session.get(models.ApprovalRequest, approval_id)  # type: ignore[return-value]

    def execute_if_approved(self, session: Session, approval_id: str) -> dict[str, Any] | None:
        """The only function that creates a work order for an approved proposal.

        It reloads the authoritative DB row and stored args every time. Repeated
        calls return the same work order thanks to the unique idempotency key.
        """

        approval = session.get(models.ApprovalRequest, approval_id)
        if approval is None:
            raise ServiceError("NOT_FOUND", "未找到该审批请求", 404)
        if approval.status in {"pending", "rejected"}:
            return None
        if approval.status == "executed" and approval.result_json:
            return approval.result_json
        if approval.status == "failed" and approval.result_json:
            return approval.result_json
        if approval.status != "approved":
            return approval.result_json

        idem = f"approval:{approval.id}"
        existing = session.execute(
            select(models.WorkOrder).where(models.WorkOrder.idempotency_key == idem)
        ).scalar_one_or_none()
        now = models.utcnow()
        if existing is not None:
            result = self._order_result(session, existing)
            approval.status = "executed"
            approval.executed_at = now
            approval.result_json = result
            approval.updated_at = now
            session.commit()
            return result

        args = dict(approval.args or {})
        error = None
        device = None
        store = None
        try:
            proposal = WorkOrderProposal.model_validate(
                {
                    "title": args.get("title"),
                    "issue_summary": args.get("issue_summary"),
                    "priority": args.get("priority", "normal"),
                }
            )
            device = session.execute(
                select(models.Device).where(models.Device.serial_no == args.get("device_serial"))
            ).scalar_one_or_none()
            store = session.execute(
                select(models.Store).where(models.Store.code == args.get("store_code"))
            ).scalar_one_or_none()
            if device is None or store is None:
                error = "门店或设备在演示业务库中不存在"
            elif device.store_id != store.id:
                error = "设备不属于提案中的门店"
            elif device.status != "active":
                error = "设备当前不是可用状态"
        except Exception as exc:
            error = f"提案参数校验失败：{exc}"
            proposal = None

        if error:
            failure = {"ok": False, "error": {"code": "VALIDATION_ERROR", "message": error}}
            approval.status = "failed"
            approval.executed_at = now
            approval.result_json = failure
            add_audit(
                session,
                actor_id=approval.decided_by,
                actor_role="supervisor",
                action="approval.execution_failed",
                resource_type="approval_request",
                resource_id=approval.id,
                run_id=approval.run_id,
                from_state="approved",
                to_state="failed",
                metadata={"reason": error},
            )
            session.commit()
            return failure

        assert proposal is not None and device is not None and store is not None
        order = models.WorkOrder(
            id=models.new_id(),
            work_order_no=f"WO-DEMO-{approval.id[:8].upper()}",
            store_id=store.id,
            device_serial=device.serial_no,
            title=proposal.title,
            issue_summary=proposal.issue_summary,
            priority=proposal.priority,
            status="draft",
            source="servicepilot_demo",
            idempotency_key=idem,
            created_by=approval.requested_by,
            created_at=now,
            updated_at=now,
        )
        session.add(order)
        session.flush()
        result = self._order_result(session, order)
        approval.status = "executed"
        approval.executed_at = now
        approval.result_json = result
        approval.updated_at = now
        add_audit(
            session,
            actor_id=approval.requested_by,
            actor_role="agent",
            action="work_order.created_draft",
            resource_type="work_order",
            resource_id=order.work_order_no,
            run_id=approval.run_id,
            to_state="draft",
            metadata={"approval_id": approval.id, "idempotency_key": idem},
        )
        add_audit(
            session,
            actor_id=approval.decided_by,
            actor_role="supervisor",
            action="approval.executed",
            resource_type="approval_request",
            resource_id=approval.id,
            run_id=approval.run_id,
            from_state="approved",
            to_state="executed",
            metadata={"work_order_no": order.work_order_no, "args_hash": approval.args_hash},
        )
        try:
            session.commit()
        except IntegrityError:
            session.rollback()
            existing = session.execute(
                select(models.WorkOrder).where(models.WorkOrder.idempotency_key == idem)
            ).scalar_one()
            approval = session.get(models.ApprovalRequest, approval_id)
            assert approval is not None
            result = self._order_result(session, existing)
            approval.status = "executed"
            approval.executed_at = now
            approval.result_json = result
            session.commit()
        return result

    @staticmethod
    def _order_result(session: Session, order: models.WorkOrder) -> dict[str, Any]:
        store = session.get(models.Store, order.store_id)
        return {
            "ok": True,
            "work_order": {
                "id": order.id,
                "work_order_no": order.work_order_no,
                "status": order.status,
                "status_label": STATUS_LABELS.get(order.status, order.status),
                "store_code": store.code if store else None,
                "device_serial": order.device_serial,
                "title": order.title,
                "issue_summary": order.issue_summary,
                "priority": order.priority,
                "priority_label": PRIORITY_LABELS.get(order.priority, order.priority),
                "created_at": iso(order.created_at),
            },
        }
