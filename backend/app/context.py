"""Application context wiring for API, scripts and tests."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from sqlalchemy.engine import Engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy import text

from .ai_engine import build_engine
from .config import Settings
from .database import Base, make_engine, make_session_factory
from .retrieval import Retriever, ingest_knowledge_base
from .seed import seed_demo_data
from .services import ApprovalService
from .tools import ToolService
from .workflow import WorkflowService


@dataclass
class AppContext:
    settings: Settings
    engine: Engine
    SessionLocal: sessionmaker
    retriever: Retriever
    ai: Any
    tools: ToolService
    approvals: ApprovalService
    workflow: WorkflowService

    @classmethod
    def create(
        cls,
        settings: Settings | None = None,
        *,
        ai_engine: Any | None = None,
        bootstrap: bool = True,
        today_provider: Any | None = None,
    ) -> "AppContext":
        settings = settings or Settings.from_env()
        engine = make_engine(settings.database_url)
        SessionLocal = make_session_factory(engine)
        if engine.dialect.name == "postgresql":
            with engine.begin() as conn:
                conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
        Base.metadata.create_all(engine)
        retriever = Retriever(dim=settings.embedding_dim, session_factory=SessionLocal)
        if bootstrap:
            with SessionLocal() as session:
                seed_demo_data(session, settings.root_dir)
                ingest_knowledge_base(
                    session, settings.root_dir, embedding_dim=settings.embedding_dim
                )
            with SessionLocal() as session:
                retriever.rebuild(session)
        ai = ai_engine if ai_engine is not None else build_engine(settings)
        tools_kwargs: dict[str, Any] = {}
        if today_provider is not None:
            tools_kwargs["today_provider"] = today_provider
        tools = ToolService(**tools_kwargs)
        approvals = ApprovalService(max_tool_calls=settings.max_tool_calls)
        workflow = WorkflowService(
            settings=settings,
            session_factory=SessionLocal,
            retriever=retriever,
            ai_engine=ai,
            tools=tools,
            approvals=approvals,
        )
        return cls(
            settings=settings,
            engine=engine,
            SessionLocal=SessionLocal,
            retriever=retriever,
            ai=ai,
            tools=tools,
            approvals=approvals,
            workflow=workflow,
        )
