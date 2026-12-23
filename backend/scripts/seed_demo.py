"""Create the SQLite schema, seed synthetic data and ingest the knowledge base."""

from __future__ import annotations

import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.config import Settings
from app.database import Base, make_engine, make_session_factory
from app.retrieval import Retriever, ingest_knowledge_base
from app.seed import seed_demo_data
from sqlalchemy import text


def main() -> None:
    settings = Settings.from_env()
    engine = make_engine(settings.database_url)
    if engine.dialect.name == "postgresql":
        with engine.begin() as conn:
            conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
    Base.metadata.create_all(engine)
    SessionLocal = make_session_factory(engine)
    with SessionLocal() as session:
        counts = seed_demo_data(session, settings.root_dir)
        ingest = ingest_knowledge_base(
            session, settings.root_dir, embedding_dim=settings.embedding_dim
        )
    with SessionLocal() as session:
        chunks = Retriever(dim=settings.embedding_dim, session_factory=SessionLocal).rebuild(session)
    print("Database:", settings.database_url)
    print("Seed counts:", counts)
    print("Knowledge ingestion:", ingest)
    print("Active chunks indexed:", chunks)
    print("LLM mode:", settings.llm_mode, "-", settings.model_label)


if __name__ == "__main__":
    main()
