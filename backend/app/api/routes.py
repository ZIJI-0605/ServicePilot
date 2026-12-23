"""HTTP routes for ServicePilot."""

from __future__ import annotations

import time
from collections import defaultdict, deque
from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy import case, func, select, text
from sqlalchemy.orm import Session

from .. import __version__, models
from ..ai_engine import AIEngineError
from ..security import create_session_token, decode_session_token, verify_password
from ..services import (
    ServiceError,
    add_audit,
    iso,
    serialize_approval,
    serialize_user,
)
from ..config import Settings
from ..schemas import (
    ConversationCreate,
    DecisionRequest,
    LoginRequest,
    TurnRequest,
)


router = APIRouter(prefix="/api/v1")
SESSION_COOKIE = "sp_session"
SESSION_MAX_AGE = 24 * 3600


class SlidingWindowLimiter:
    def __init__(self) -> None:
        self.events: dict[str, deque[float]] = defaultdict(deque)

    def check(self, key: str, limit: int, window: float = 60.0) -> None:
        now = time.monotonic()
        bucket = self.events[key]
        while bucket and bucket[0] <= now - window:
            bucket.popleft()
        if len(bucket) >= limit:
            raise ServiceError("RATE_LIMITED", "操作过于频繁，请稍后再试。", 429)
        bucket.append(now)


def get_context(request: Request) -> Any:
    return request.app.state.ctx


def get_db(request: Request):
    with request.app.state.ctx.SessionLocal() as session:
        yield session


def get_settings(request: Request) -> Settings:
    return request.app.state.ctx.settings


def get_current_user(
    request: Request,
    session: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> models.User:
    token = request.cookies.get(SESSION_COOKIE)
    user_id = decode_session_token(token, settings.session_secret) if token else None
    user = session.get(models.User, user_id) if user_id else None
    if user is None or not user.is_active:
        raise ServiceError("UNAUTHENTICATED", "请先登录。", 401)
    return user


def require_supervisor(user: models.User = Depends(get_current_user)) -> models.User:
    if user.role != "supervisor":
        raise ServiceError("FORBIDDEN", "此操作需要售后主管权限。", 403)
    return user


def _client_key(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def _conversation_dict(conversation: models.Conversation) -> dict[str, Any]:
    return {
        "id": conversation.id,
        "user_id": conversation.user_id,
        "title": conversation.title,
        "created_at": iso(conversation.created_at),
        "updated_at": iso(conversation.updated_at),
    }


def _message_dict(message: models.Message) -> dict[str, Any]:
    return {
        "id": message.id,
        "conversation_id": message.conversation_id,
        "role": message.role,
        "content": message.content,
        "structured_payload": message.structured_payload,
        "run_id": message.run_id,
        "created_at": iso(message.created_at),
    }


@router.get("/meta")
def meta(request: Request) -> dict[str, Any]:
    settings: Settings = request.app.state.ctx.settings
    return {
        "name": "ServicePilot",
        "version": __version__,
        "synthetic_data": True,
        "engine": {
            "mode": settings.llm_mode,
            "label": settings.model_label,
            "provider": request.app.state.ctx.ai.provider,
        },
        "retrieval_mode": settings.retrieval_mode,
    }


@router.post("/auth/login")
def login(
    payload: LoginRequest,
    request: Request,
    response: Response,
    session: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    limiter: SlidingWindowLimiter = request.app.state.login_limiter
    limiter.check(f"login:{_client_key(request)}", limit=min(settings.rate_limit_per_minute, 30))
    username = payload.username.strip().lower()
    user = session.execute(
        select(models.User).where(models.User.username == username)
    ).scalar_one_or_none()
    if user is None or not user.is_active or not verify_password(payload.password, user.password_hash):
        add_audit(
            session,
            actor_id=None,
            actor_role="anonymous",
            action="auth.login_failed",
            resource_type="session",
            resource_id=username[:64],
            metadata={"reason": "invalid_credentials"},
        )
        session.commit()
        raise ServiceError("INVALID_CREDENTIALS", "用户名或密码不正确。", 401)
    token = create_session_token(user.id, settings.session_secret, ttl_hours=24)
    response.set_cookie(
        key=SESSION_COOKIE,
        value=token,
        max_age=SESSION_MAX_AGE,
        httponly=True,
        samesite="lax",
        secure=settings.cookie_secure,
        path="/",
    )
    add_audit(
        session,
        actor_id=user.id,
        actor_role=user.role,
        action="auth.login",
        resource_type="session",
        resource_id=user.id,
    )
    session.commit()
    return {"user": serialize_user(user)}


@router.post("/auth/logout")
def logout(response: Response) -> dict[str, bool]:
    response.delete_cookie(SESSION_COOKIE, path="/")
    return {"ok": True}


@router.get("/auth/me")
def me(user: models.User = Depends(get_current_user)) -> dict[str, Any]:
    return {"user": serialize_user(user)}


@router.post("/conversations")
def create_conversation(
    payload: ConversationCreate,
    user: models.User = Depends(get_current_user),
    session: Session = Depends(get_db),
) -> dict[str, Any]:
    title = (payload.title or "").strip() or "新对话"
    conversation = models.Conversation(user_id=user.id, title=title[:120], context_json={})
    session.add(conversation)
    session.commit()
    session.refresh(conversation)
    return {"conversation": _conversation_dict(conversation)}


@router.get("/conversations")
def list_conversations(
    user: models.User = Depends(get_current_user),
    session: Session = Depends(get_db),
) -> dict[str, Any]:
    rows = session.scalars(
        select(models.Conversation)
        .where(models.Conversation.user_id == user.id)
        .order_by(models.Conversation.updated_at.desc())
        .limit(100)
    ).all()
    return {"conversations": [_conversation_dict(c) for c in rows]}


@router.get("/conversations/{conversation_id}")
def get_conversation(
    conversation_id: str,
    user: models.User = Depends(get_current_user),
    session: Session = Depends(get_db),
) -> dict[str, Any]:
    conversation = session.get(models.Conversation, conversation_id)
    if conversation is None or conversation.user_id != user.id:
        raise ServiceError("NOT_FOUND", "未找到该会话。", 404)
    messages = session.scalars(
        select(models.Message)
        .where(models.Message.conversation_id == conversation.id)
        .order_by(models.Message.created_at, models.Message.id)
    ).all()
    approvals = session.scalars(
        select(models.ApprovalRequest)
        .where(models.ApprovalRequest.conversation_id == conversation.id)
        .order_by(models.ApprovalRequest.created_at)
    ).all()
    return {
        "conversation": _conversation_dict(conversation),
        "messages": [_message_dict(m) for m in messages],
        "approvals": [serialize_approval(session, a) for a in approvals],
    }


@router.post("/conversations/{conversation_id}/turns")
def create_turn(
    conversation_id: str,
    payload: TurnRequest,
    request: Request,
    user: models.User = Depends(get_current_user),
    session: Session = Depends(get_db),
) -> dict[str, Any]:
    ctx = request.app.state.ctx
    requester_limiter: SlidingWindowLimiter = request.app.state.turn_limiter
    requester_limiter.check(f"turn:{user.id}", limit=ctx.settings.rate_limit_per_minute)
    conversation = session.get(models.Conversation, conversation_id)
    if conversation is None or conversation.user_id != user.id:
        raise ServiceError("NOT_FOUND", "未找到该会话。", 404)
    if payload.client_turn_id:
        existing = session.execute(
            select(models.Run).where(
                models.Run.conversation_id == conversation_id,
                models.Run.user_id == user.id,
                models.Run.client_turn_id == payload.client_turn_id,
            )
        ).scalar_one_or_none()
        if existing is not None:
            if existing.response_json:
                return existing.response_json
            raise ServiceError("CONFLICT", "该消息正在处理中，请稍候。", 409)

    previous = session.scalars(
        select(models.Message)
        .where(models.Message.conversation_id == conversation.id)
        .order_by(models.Message.created_at.desc(), models.Message.id.desc())
        .limit(6)
    ).all()
    recent = [{"role": m.role, "content": m.content[:800]} for m in reversed(previous)]
    now = models.utcnow()
    run = models.Run(
        id=models.new_id(),
        conversation_id=conversation.id,
        user_id=user.id,
        client_turn_id=payload.client_turn_id,
        status="running",
        started_at=now,
    )
    session.add(run)
    session.flush()
    session.add(
        models.Message(
            conversation_id=conversation.id,
            role="user",
            content=payload.message,
            run_id=run.id,
            created_at=now,
        )
    )
    if conversation.title in {"新对话", "新的对话", ""}:
        clean = " ".join(payload.message.split())
        conversation.title = (clean[:28] + "…") if len(clean) > 28 else clean
    conversation.updated_at = now
    session.commit()
    run_id = run.id
    context = dict(conversation.context_json or {})

    try:
        response = ctx.workflow.start_turn(
            run_id=run_id,
            conversation_id=conversation.id,
            user_id=user.id,
            user_role=user.role,
            message=payload.message,
            context=context,
            recent_messages=recent,
        )
        return response
    except (ServiceError, AIEngineError) as exc:
        code = exc.code if isinstance(exc, AIEngineError) else exc.code
        _mark_run_failed(ctx, run_id, code)
        raise
    except Exception:
        _mark_run_failed(ctx, run_id, "INTERNAL_ERROR")
        raise


def _mark_run_failed(ctx: Any, run_id: str, code: str) -> None:
    try:
        with ctx.SessionLocal() as session:
            run = session.get(models.Run, run_id)
            if run is not None and run.status == "running":
                run.status = "failed"
                run.error_code = code
                run.finished_at = models.utcnow()
                if run.started_at:
                    run.latency_ms = round((run.finished_at - run.started_at).total_seconds() * 1000, 2)
                session.commit()
    except Exception:
        pass


@router.get("/approvals")
def list_approvals(
    status: str = "all",
    supervisor: models.User = Depends(require_supervisor),
    session: Session = Depends(get_db),
) -> dict[str, Any]:
    query = select(models.ApprovalRequest)
    if status in {"pending", "approved", "rejected", "executed", "failed"}:
        query = query.where(models.ApprovalRequest.status == status)
    query = query.order_by(
        case((models.ApprovalRequest.status == "pending", 0), else_=1),
        models.ApprovalRequest.created_at.desc(),
    ).limit(100)
    rows = session.scalars(query).all()
    pending_count = len(query_pending(session))
    return {
        "approvals": [serialize_approval(session, a) for a in rows],
        "pending_count": pending_count,
    }


def query_pending(session: Session) -> list[str]:
    return list(
        session.scalars(
            select(models.ApprovalRequest.id).where(models.ApprovalRequest.status == "pending")
        ).all()
    )


@router.post("/approvals/{approval_id}/decision")
def decide_approval(
    approval_id: str,
    payload: DecisionRequest,
    request: Request,
    supervisor: models.User = Depends(require_supervisor),
    session: Session = Depends(get_db),
) -> dict[str, Any]:
    # Verify the object exists before invoking the worker; authorization is role-based.
    if session.get(models.ApprovalRequest, approval_id) is None:
        raise ServiceError("NOT_FOUND", "未找到该审批请求。", 404)
    ctx = request.app.state.ctx
    decision_limiter: SlidingWindowLimiter = request.app.state.decision_limiter
    decision_limiter.check(f"decision:{supervisor.id}", limit=ctx.settings.rate_limit_per_minute)
    try:
        return ctx.workflow.decide_approval(
            approval_id=approval_id,
            decision=payload.decision,
            comment=payload.comment,
            supervisor_id=supervisor.id,
            supervisor_role=supervisor.role,
        )
    except (ServiceError, AIEngineError):
        raise


@router.get("/runs/{run_id}/trace")
def get_trace(
    run_id: str,
    user: models.User = Depends(get_current_user),
    session: Session = Depends(get_db),
) -> dict[str, Any]:
    run = session.get(models.Run, run_id)
    if run is None:
        raise ServiceError("NOT_FOUND", "未找到该运行记录。", 404)
    authorized = run.user_id == user.id
    if not authorized and user.role == "supervisor":
        authorized = (
            session.execute(
                select(models.ApprovalRequest.id).where(models.ApprovalRequest.run_id == run.id)
            ).first()
            is not None
        )
    if not authorized:
        raise ServiceError("NOT_FOUND", "未找到该运行记录。", 404)
    return get_trace_payload(session, run)


def get_trace_payload(session: Session, run: models.Run) -> dict[str, Any]:
    from ..workflow import WorkflowService

    return WorkflowService.get_trace(session, run)


@router.get("/healthz")
def healthz() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/readyz")
def readyz(request: Request) -> dict[str, Any]:
    ctx = request.app.state.ctx
    with ctx.SessionLocal() as session:
        session.execute(text("SELECT 1"))
        docs = session.scalar(select(func.count()).select_from(models.Document)) or 0
        chunks = session.scalar(select(func.count()).select_from(models.Chunk)) or 0
    return {
        "status": "ready" if docs > 0 and chunks > 0 else "not_ready",
        "documents": docs,
        "chunks": chunks,
        "retrieval_mode": ctx.settings.retrieval_mode,
        "engine_mode": ctx.settings.llm_mode,
    }


@router.get("/admin/overview")
def admin_overview(
    request: Request,
    supervisor: models.User = Depends(require_supervisor),
    session: Session = Depends(get_db),
) -> dict[str, Any]:
    """Operations cockpit data for supervisors (aggregated, non-sensitive)."""

    def count(model: Any) -> int:
        return int(session.scalar(select(func.count()).select_from(model)) or 0)

    work_by_status = {
        status: int(total)
        for status, total in session.execute(
            select(models.WorkOrder.status, func.count()).group_by(models.WorkOrder.status)
        ).all()
    }
    approval_by_status = {
        status: int(total)
        for status, total in session.execute(
            select(models.ApprovalRequest.status, func.count()).group_by(models.ApprovalRequest.status)
        ).all()
    }
    run_by_status = {
        status: int(total)
        for status, total in session.execute(
            select(models.Run.status, func.count()).group_by(models.Run.status)
        ).all()
    }
    run_stats = session.execute(
        select(
            func.coalesce(func.avg(models.Run.latency_ms), 0.0),
            func.coalesce(func.sum(models.Run.input_tokens), 0),
            func.coalesce(func.sum(models.Run.output_tokens), 0),
        ).where(models.Run.status == "completed")
    ).one()
    doc_type_counts = {
        doc_type: int(total)
        for doc_type, total in session.execute(
            select(models.Document.doc_type, func.count())
            .where(models.Document.status == "active")
            .group_by(models.Document.doc_type)
        ).all()
    }
    embedding_model = session.scalar(select(func.max(models.Chunk.embedding_model))) or ""
    ctx = request.app.state.ctx
    audit_rows = session.scalars(
        select(models.AuditLog).where(models.AuditLog.action.not_in(["auth.login_failed"]))
        .order_by(models.AuditLog.id.desc()).limit(12)
    ).all()
    audit = [
        {
            "id": row.id,
            "action": row.action,
            "actor_role": row.actor_role,
            "resource_type": row.resource_type,
            "resource_id": row.resource_id,
            "from_state": row.from_state,
            "to_state": row.to_state,
            "created_at": iso(row.created_at),
        }
        for row in audit_rows
    ]
    return {
        "generated_at": iso(models.utcnow()),
        "counts": {
            "users": count(models.User),
            "stores": count(models.Store),
            "devices": count(models.Device),
            "documents": count(models.Document),
            "chunks": count(models.Chunk),
            "work_orders": count(models.WorkOrder),
            "conversations": count(models.Conversation),
            "messages": count(models.Message),
            "audit_events": count(models.AuditLog),
        },
        "work_orders_by_status": work_by_status,
        "approvals_by_status": approval_by_status,
        "runs_by_status": run_by_status,
        "runs": {
            "total": count(models.Run),
            "avg_latency_ms": round(float(run_stats[0] or 0.0), 2),
            "input_tokens": int(run_stats[1] or 0),
            "output_tokens": int(run_stats[2] or 0),
        },
        "knowledge": {"documents_by_type": doc_type_counts, "embedding_model": embedding_model},
        "runtime": {
            "database_dialect": ctx.engine.dialect.name,
            "vector_backend": ctx.retriever.vector_backend,
            "llm_mode": ctx.settings.llm_mode,
            "llm_model": ctx.settings.model_label,
            "llm_provider": ctx.ai.provider,
        },
        "audit": audit,
    }


@router.get("/admin/audit-logs")
def admin_audit_logs(
    limit: int = 50,
    supervisor: models.User = Depends(require_supervisor),
    session: Session = Depends(get_db),
) -> dict[str, Any]:
    rows = session.scalars(
        select(models.AuditLog).order_by(models.AuditLog.id.desc()).limit(max(1, min(limit, 200)))
    ).all()
    return {
        "events": [
            {
                "id": row.id,
                "action": row.action,
                "actor_id": row.actor_id,
                "actor_role": row.actor_role,
                "resource_type": row.resource_type,
                "resource_id": row.resource_id,
                "run_id": row.run_id,
                "from_state": row.from_state,
                "to_state": row.to_state,
                "created_at": iso(row.created_at),
            }
            for row in rows
        ]
    }
