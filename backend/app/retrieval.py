"""Markdown chunking, ingestion and hybrid retrieval."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import asdict, dataclass
from datetime import date
from pathlib import Path
from typing import Any

import numpy as np
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from . import models
from .textutil import (
    BM25Index,
    bm25_tokens,
    estimate_tokens,
    hashed_embedding,
    sha256_text,
)


SECTION_RE = re.compile(r"^##\s+(.+?)\s*$", re.M)
LOCAL_EMBEDDING_MODEL = "local-hash-ngram-384"


@dataclass(slots=True)
class ChunkDraft:
    chunk_id: str
    doc_id: str
    chunk_index: int
    section_path: str
    content: str
    content_hash: str
    token_count: int


@dataclass(slots=True)
class Evidence:
    label: str
    chunk_id: str
    doc_id: str
    title: str
    section_path: str
    doc_type: str
    version: str
    effective_date: str
    content: str
    excerpt: str
    score: float
    vector_score: float = 0.0
    lexical_score: float = 0.0
    retrieval_route: str = "vector"
    device_models: list[str] | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _split_paragraphs(text: str) -> list[str]:
    pieces = [p.strip() for p in re.split(r"\n\s*\n", text.strip()) if p.strip()]
    return pieces


def _split_long(text: str, target_chars: int) -> list[str]:
    if len(text) <= target_chars:
        return [text]
    sentences = [s for s in re.split(r"(?<=[。！？；\n])", text) if s.strip()]
    pieces: list[str] = []
    buf = ""
    for sentence in sentences:
        if len(buf) + len(sentence) <= target_chars:
            buf += sentence
        else:
            if buf.strip():
                pieces.append(buf.strip())
            if len(sentence) > target_chars:
                for i in range(0, len(sentence), target_chars):
                    pieces.append(sentence[i : i + target_chars].strip())
                buf = ""
            else:
                buf = sentence
    if buf.strip():
        pieces.append(buf.strip())
    return [p for p in pieces if p]


def chunk_markdown(
    markdown: str, *, doc_id: str, target_chars: int = 430, overlap_chars: int = 55
) -> list[ChunkDraft]:
    """Heading-aware chunker. Each `##` section becomes one or more chunks."""

    matches = list(SECTION_RE.finditer(markdown))
    sections: list[tuple[str, str]] = []
    if not matches:
        body = re.sub(r"^#\s+.*$", "", markdown, count=1, flags=re.M).strip()
        sections.append(("正文", body))
    else:
        for i, match in enumerate(matches):
            heading = match.group(1).strip()
            start = match.end()
            end = matches[i + 1].start() if i + 1 < len(matches) else len(markdown)
            body = markdown[start:end].strip()
            if body:
                sections.append((heading, body))

    drafts: list[ChunkDraft] = []
    index = 0
    for heading, body in sections:
        paragraphs = _split_paragraphs(body)
        blocks: list[str] = []
        for paragraph in paragraphs:
            blocks.extend(_split_long(paragraph, target_chars))
        buf = ""
        pieces: list[str] = []
        for block in blocks:
            candidate = f"{buf}\n\n{block}".strip() if buf else block
            if len(candidate) <= target_chars:
                buf = candidate
            else:
                if buf.strip():
                    pieces.append(buf.strip())
                # carry a small tail overlap to preserve context across cuts
                tail = buf[-overlap_chars:] if buf and overlap_chars else ""
                buf = f"{tail}\n\n{block}".strip() if tail else block
        if buf.strip():
            pieces.append(buf.strip())
        for piece in pieces:
            content = f"[{heading}]\n{piece.strip()}"
            content_hash = sha256_text(content)
            drafts.append(
                ChunkDraft(
                    chunk_id=f"{doc_id}#c{index:02d}",
                    doc_id=doc_id,
                    chunk_index=index,
                    section_path=heading,
                    content=content,
                    content_hash=content_hash,
                    token_count=estimate_tokens(content),
                )
            )
            index += 1
    return drafts


def load_manifest(root_dir: Path) -> list[dict[str, Any]]:
    manifest_path = root_dir / "data" / "kb" / "manifest.json"
    if not manifest_path.exists():
        return []
    data = json.loads(manifest_path.read_text(encoding="utf-8"))
    return data.get("documents", []) if isinstance(data, dict) else data


def ingest_knowledge_base(
    session: Session, root_dir: Path, *, embedding_dim: int = 384, rebuild: bool = False
) -> dict[str, int]:
    """Idempotently upsert documents and chunks from the generated Markdown KB."""

    manifest = load_manifest(root_dir)
    raw_dir = root_dir / "data" / "kb" / "raw"
    if rebuild:
        for chunk in session.query(models.Chunk).all():
            session.delete(chunk)
        for doc in session.query(models.Document).all():
            session.delete(doc)
        session.flush()

    docs_created = 0
    chunks_written = 0
    for entry in manifest:
        doc_id = entry["doc_id"]
        path = raw_dir / f"{doc_id}.md"
        if not path.exists():
            raise FileNotFoundError(f"Knowledge document missing: {path}")
        markdown = path.read_text(encoding="utf-8")
        checksum = hashlib.sha256(markdown.encode("utf-8")).hexdigest()
        doc = session.execute(
            select(models.Document).where(models.Document.doc_id == doc_id)
        ).scalar_one_or_none()
        previous_checksum = doc.checksum if doc is not None else None
        effective = date.fromisoformat(entry["effective_date"])
        if doc is None:
            doc = models.Document(
                doc_id=doc_id,
                title=entry["title"],
                doc_type=entry["doc_type"],
                version=entry["version"],
                effective_date=effective,
                status=entry.get("status", "active"),
                language=entry.get("language", "zh-CN"),
                source_type=entry.get("source_type", "synthetic"),
                license=entry.get("license", "project-synthetic"),
                device_models=entry.get("device_models", []),
                checksum=checksum,
            )
            session.add(doc)
            docs_created += 1
        else:
            # Update metadata on newer revisions of the same synthetic doc.
            doc.title = entry["title"]
            doc.doc_type = entry["doc_type"]
            doc.version = entry["version"]
            doc.effective_date = effective
            doc.status = entry.get("status", "active")
            doc.device_models = entry.get("device_models", [])
            doc.checksum = checksum
        # Ensure the parent document row exists before inserting chunks (SQLite FK).
        session.flush()

        drafts = chunk_markdown(markdown, doc_id=doc_id)
        # On content change, replace that document's chunks deterministically.
        existing = session.execute(
            select(models.Chunk).where(models.Chunk.doc_id == doc_id)
        ).scalars().all()
        if existing and previous_checksum == checksum and len(existing) == len(drafts):
            continue
        if existing:
            for old in existing:
                session.delete(old)
            session.flush()
        for draft in drafts:
            model_name = f"local-hash-ngram-{embedding_dim}"
            session.add(
                models.Chunk(
                    chunk_id=draft.chunk_id,
                    doc_id=doc_id,
                    chunk_index=draft.chunk_index,
                    section_path=draft.section_path,
                    content=draft.content,
                    token_count=draft.token_count,
                    embedding=hashed_embedding(
                        f"{entry['title']} {draft.content}", dim=embedding_dim
                    ),
                    content_hash=draft.content_hash,
                    embedding_model=model_name,
                )
            )
            chunks_written += 1
        session.flush()
    session.commit()
    total_docs = session.query(models.Document).count()
    total_chunks = session.query(models.Chunk).count()
    return {
        "docs_created": docs_created,
        "chunks_written": chunks_written,
        "total_docs": total_docs,
        "total_chunks": total_chunks,
    }


class Retriever:
    """Hybrid retriever using PostgreSQL pgvector + BM25/RRF (SQLite fallback for tests)."""

    def __init__(self, dim: int = 384, session_factory: Any | None = None):
        self.dim = dim
        self.session_factory = session_factory
        self.entries: list[dict[str, Any]] = []
        self.matrix: np.ndarray | None = None
        self.bm25: BM25Index | None = None
        self.vector_backend = "numpy"

    def rebuild(self, session: Session) -> int:
        rows = session.execute(
            select(models.Chunk, models.Document)
            .join(models.Document, models.Chunk.doc_id == models.Document.doc_id)
            .where(models.Document.status == "active")
            .order_by(models.Document.doc_id, models.Chunk.chunk_index)
        ).all()
        entries: list[dict[str, Any]] = []
        vectors: list[list[float]] = []
        for chunk, doc in rows:
            emb = list(chunk.embedding) if chunk.embedding is not None else []
            if len(emb) != self.dim:
                continue
            source = doc
            entries.append(
                {
                    "chunk_id": chunk.chunk_id,
                    "doc_id": chunk.doc_id,
                    "title": source.title,
                    "section_path": chunk.section_path,
                    "doc_type": source.doc_type,
                    "version": source.version,
                    "effective_date": source.effective_date.isoformat(),
                    "content": chunk.content,
                    "device_models": list(source.device_models or []),
                    "embedding": np.asarray(emb, dtype=np.float32),
                }
            )
            vectors.append(emb)
        self.entries = entries
        self.matrix = np.asarray(vectors, dtype=np.float32) if vectors else None
        self.bm25 = BM25Index(
            [bm25_tokens(entry["title"] + " " + entry["content"]) for entry in entries]
        )
        self.vector_backend = (
            "pgvector"
            if session.bind is not None and session.bind.dialect.name == "postgresql"
            else "numpy"
        )
        return len(entries)

    def _eligible(self, entry: dict[str, Any], device_model: str | None) -> bool:
        if not device_model:
            return True
        models_list = entry.get("device_models") or []
        return not models_list or device_model in models_list

    def search(
        self,
        query: str,
        *,
        top_k: int = 5,
        mode: str = "hybrid",
        device_model: str | None = None,
    ) -> list[Evidence]:
        if not self.entries or self.matrix is None:
            return []
        qvec = np.asarray(hashed_embedding(query, self.dim, is_query=True), dtype=np.float32)
        if self.vector_backend == "pgvector" and self.session_factory is not None:
            qliteral = "[" + ",".join(f"{float(v):.7f}" for v in qvec) + "]"
            with self.session_factory() as session:
                rows = session.execute(
                    text(
                        "SELECT chunk_id, 1 - (embedding <=> CAST(:qvec AS vector)) AS score "
                        "FROM chunks"
                    ),
                    {"qvec": qliteral},
                ).all()
            by_chunk = {row[0]: float(row[1]) for row in rows}
            dense_scores = np.asarray(
                [by_chunk.get(entry["chunk_id"], -1.0) for entry in self.entries],
                dtype=np.float32,
            )
        else:
            dense_scores = self.matrix @ qvec
        eligible = [
            i for i, entry in enumerate(self.entries) if self._eligible(entry, device_model)
        ]
        if not eligible:
            eligible = list(range(len(self.entries)))
        dense_rank = sorted(eligible, key=lambda i: float(dense_scores[i]), reverse=True)
        dense_candidates = dense_rank[:20]

        lexical_scores: dict[int, float] = {}
        if mode == "hybrid" and self.bm25 is not None:
            raw_scores = self.bm25.scores(bm25_tokens(query, is_query=True))
            for i in eligible:
                lexical_scores[i] = float(raw_scores[i])
            lexical_rank = sorted(
                [i for i in eligible if lexical_scores[i] > 0],
                key=lambda i: lexical_scores[i],
                reverse=True,
            )[:20]
            fused: dict[int, float] = {}
            for rank, i in enumerate(dense_candidates, start=1):
                fused[i] = fused.get(i, 0.0) + 1.0 / (60 + rank)
            for rank, i in enumerate(lexical_rank, start=1):
                fused[i] = fused.get(i, 0.0) + 1.0 / (60 + rank)
            order = sorted(fused, key=lambda i: fused[i], reverse=True)
            route = "hybrid-rrf"
        else:
            fused = {i: float(dense_scores[i]) for i in dense_candidates}
            order = dense_rank
            route = "vector"

        results: list[Evidence] = []
        for i in order[:top_k]:
            entry = self.entries[i]
            content = entry["content"]
            results.append(
                Evidence(
                    label="",
                    chunk_id=entry["chunk_id"],
                    doc_id=entry["doc_id"],
                    title=entry["title"],
                    section_path=entry["section_path"],
                    doc_type=entry["doc_type"],
                    version=entry["version"],
                    effective_date=entry["effective_date"],
                    content=content,
                    excerpt=content[:320].replace("\n", " ").strip()
                    + ("…" if len(content) > 320 else ""),
                    score=round(float(fused.get(i, 0.0)), 6),
                    vector_score=round(float(dense_scores[i]), 6),
                    lexical_score=round(float(lexical_scores.get(i, 0.0)), 6),
                    retrieval_route=route,
                    device_models=entry["device_models"],
                )
            )
        for idx, ev in enumerate(results, start=1):
            ev.label = f"E{idx}"
        return results
