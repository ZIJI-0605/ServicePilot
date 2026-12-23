from __future__ import annotations

import math

from sqlalchemy import func, select

from app import models
from app.retrieval import Retriever, chunk_markdown, ingest_knowledge_base
from app.textutil import hashed_embedding


def test_chunking_is_heading_aware_and_deterministic():
    text = "# 标题\n\n## 可能原因\n\n- 原因甲。\n- 原因乙。\n\n## 建议排查步骤\n\n1. 第一步。\n2. 第二步。\n"
    first = chunk_markdown(text, doc_id="demo-doc")
    second = chunk_markdown(text, doc_id="demo-doc")
    assert [c.chunk_id for c in first] == [c.chunk_id for c in second]
    assert [c.chunk_id for c in first] == ["demo-doc#c00", "demo-doc#c01"]
    assert first[0].section_path == "可能原因"
    assert "原因甲" in first[0].content
    assert first[1].section_path == "建议排查步骤"
    assert first[1].content.startswith("[建议排查步骤]")
    assert all(len(c.content_hash) == 64 for c in first)


def test_ingestion_counts_idempotency_and_metadata(app):
    with app.state.ctx.SessionLocal() as session:
        docs = session.scalar(select(func.count()).select_from(models.Document))
        chunks = session.scalar(select(func.count()).select_from(models.Chunk))
        assert docs == 46
        assert chunks == 152
        second = ingest_knowledge_base(session, app.state.ctx.settings.root_dir)
        assert second["docs_created"] == 0
        assert second["chunks_written"] == 0
        assert second["total_docs"] == 46
        assert second["total_chunks"] == 152
        statuses = session.scalars(select(models.Document.status)).all()
        assert set(statuses) == {"active"}
        types = set(session.scalars(select(models.Document.doc_type)).all())
        assert types == {"manual", "policy", "sop", "resolved_case"}
        source_types = set(session.scalars(select(models.Document.source_type)).all())
        assert source_types == {"synthetic"}
        assert session.query(models.Chunk).filter(models.Chunk.embedding_model != "local-hash-ngram-384").count() == 0


def test_offline_embedding_is_normalized_and_query_aware():
    a = hashed_embedding("CAM-A1 升级后离线，红灯快闪。", is_query=False)
    b = hashed_embedding("CAM-A1 升级后离线，红灯快闪。", is_query=True)
    assert len(a) == 384
    assert abs(math.sqrt(sum(x * x for x in a)) - 1.0) < 1e-5
    assert abs(math.sqrt(sum(x * x for x in b)) - 1.0) < 1e-5
    assert a != b
    zero = hashed_embedding("", is_query=False)
    assert all(x == 0 for x in zero)


def test_vector_and_hybrid_retrieve_expected_documents(app):
    retriever = Retriever(dim=384)
    with app.state.ctx.SessionLocal() as session:
        assert retriever.rebuild(session) == 152
    cases = [
        ("CAM-A1升级后一直离线，红灯快速闪烁，怎么排查？", "CAM-A1", {"kb-cam-a1-upgrade-001", "kb-cam-a1-offline-001"}),
        ("CAM-A1 的标准保修期是多久，从什么时候起算？", None, {"pol-warranty-period-001"}),
        ("NVR-B2 橙灯慢闪，所有通道都没有录像，怎么办？", "NVR-B2", {"kb-nvr-b2-storage-001", "case-nvr-no-disk-001"}),
        ("GW-C3 红灯快闪，平台提示证书过期", "GW-C3", {"kb-gw-c3-certificate-001"}),
    ]
    for query, model, expected in cases:
        hybrid = retriever.search(query, top_k=5, mode="hybrid", device_model=model)
        assert hybrid and hybrid[0].retrieval_route == "hybrid-rrf"
        assert {ev.doc_id for ev in hybrid} & expected
        assert [ev.label for ev in hybrid] == ["E1", "E2", "E3", "E4", "E5"]
    vector = retriever.search("GW-C3 红灯快闪，平台提示证书过期", top_k=5, mode="vector", device_model="GW-C3")
    assert vector[0].doc_id == "kb-gw-c3-certificate-001"
    assert vector[0].retrieval_route == "vector"


def test_retrieval_metadata_filter_and_empty_query(app):
    retriever = Retriever(dim=384)
    with app.state.ctx.SessionLocal() as session:
        retriever.rebuild(session)
    results = retriever.search("红灯快闪怎么办", top_k=10, mode="hybrid", device_model="NVR-B2")
    allowed = {"NVR-B2"}
    for ev in results:
        if ev.device_models:
            assert set(ev.device_models) & allowed
    assert retriever.search("", top_k=5, mode="hybrid")[0].chunk_id


def test_hybrid_improves_unanswerable_margin_on_a_known_hard_query(app):
    retriever = Retriever(dim=384)
    with app.state.ctx.SessionLocal() as session:
        retriever.rebuild(session)
    query = "设备进水还能免费保修吗？"
    vector = retriever.search(query, top_k=5, mode="vector")
    hybrid = retriever.search(query, top_k=5, mode="hybrid")
    # Honest regression check: lexical retrieval recovers pol-warranty-scope-001
    # while pure hashed vector retrieval misses it in the top five.
    assert vector[0].doc_id != "pol-warranty-scope-001"
    assert hybrid[0].doc_id == "pol-warranty-scope-001"
