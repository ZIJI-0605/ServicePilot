from __future__ import annotations

import json
import os
from datetime import date

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text

from app.ai_engine import OpenAICompatibleEngine
from app.config import Settings
from app.database import Base
from app.main import create_app
from conftest import login, logout, make_settings, new_conversation, turn


def test_admin_overview_metrics_and_rbac(client):
    login(client, "agent1")
    assert client.get("/api/v1/admin/overview").status_code == 403
    assert client.get("/api/v1/admin/audit-logs").status_code == 403
    logout(client)
    login(client, "supervisor1")
    overview = client.get("/api/v1/admin/overview")
    assert overview.status_code == 200, overview.text
    data = overview.json()
    assert data["counts"]["documents"] == 46
    assert data["counts"]["chunks"] == 152
    assert data["counts"]["devices"] == 36
    assert data["counts"]["work_orders"] == 24
    assert data["runtime"]["database_dialect"] == "sqlite"  # unit-test fallback; PG test below
    assert data["knowledge"]["embedding_model"].startswith("local-hash-ngram")
    audit = client.get("/api/v1/admin/audit-logs?limit=5")
    assert audit.status_code == 200
    assert len(audit.json()["events"]) >= 1
    metrics = client.get("/metrics")
    assert metrics.status_code == 200
    assert "servicepilot_http_requests_total" in metrics.text


def test_model_driven_tool_planning_and_critic_are_in_workflow(tmp_path):
    settings = make_settings(tmp_path, "remote-unit.db")
    settings.llm_api_key = "unit-test-key"
    settings.llm_model = "deepseek-test"
    settings.llm_disable_thinking = True
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        system = body["messages"][0]["content"]
        usage = {"prompt_tokens": 11, "completion_tokens": 7}
        if "意图分析器" in system:
            calls.append("analyze")
            payload = {
                "intent": "business_query",
                "slots": {"model": None, "serial_no": "DEMO-CAM-0001", "work_order_no": None, "symptom": None, "store_code": None},
                "write_requested": False,
                "confidence": 0.95,
            }
            return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(payload, ensure_ascii=False)}}], "usage": usage})
        if "tools" in body:
            calls.append("plan_tools")
            # Native function calling, exactly like the real provider response.
            return httpx.Response(
                200,
                json={
                    "choices": [{"message": {"content": None, "tool_calls": [{"id": "call_1", "type": "function", "function": {"name": "lookup_device", "arguments": '{"serial_no":"DEMO-CAM-0001"}'}}]}}],
                    "usage": {"prompt_tokens": 20, "completion_tokens": 9},
                },
            )
        if "审核员 Critic" in system:
            calls.append("review")
            payload = {"passed": True, "issues": [], "unsupported_claim_count": 0}
            return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(payload)}}], "usage": usage})
        if "售后辅助坐席" in system:
            calls.append("compose")
            payload = {
                "summary": "已查询演示业务系统，设备在保。",
                "findings": [],
                "steps": [],
                "business_facts": [{"text": "设备 DEMO-CAM-0001 当前在保，保修截止 2028-03-14。", "source": "tool:lookup_device", "status": "ok"}],
                "limitations": "合成演示数据。",
                "next_action": "",
                "proposed_work_order": None,
            }
            return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(payload, ensure_ascii=False)}}], "usage": usage})
        raise AssertionError(f"unexpected system prompt: {system[:50]}")

    engine = OpenAICompatibleEngine(settings, transport=httpx.MockTransport(handler))
    application = create_app(settings, ai_engine=engine, today_provider=lambda: date(2026, 12, 23))
    with TestClient(application) as client:
        login(client, "agent1")
        cid = new_conversation(client)
        data = turn(client, cid, "查一下 DEMO-CAM-0001 的保修状态。")
        payload = data["assistant_message"]["structured_payload"]
        assert payload["intent"] == "business_query"
        assert payload["action"] == "answered"
        assert payload["business_facts"][0]["status"] == "ok"
        assert payload["engine"]["mode"] == "remote"
        assert calls == ["analyze", "plan_tools", "compose", "review"]
        trace = client.get(f"/api/v1/runs/{data['run_id']}/trace").json()
        by_node = {span["node_name"]: span for span in trace["spans"]}
        assert by_node["plan_tool_calls"]["metadata"]["planner"] == "llm-function-calling"
        assert by_node["review_answer"]["metadata"]["passed"] is True
        assert any(span["span_type"] == "tool" and span["tool_name"] == "lookup_device" for span in trace["spans"])
        assert trace["input_tokens"] > 0
    engine.client.close()


@pytest.mark.skipif(not os.getenv("SERVICEPILOT_TEST_POSTGRES_URL"), reason="set SERVICEPILOT_TEST_POSTGRES_URL for real PostgreSQL integration test")
def test_real_postgresql_pgvector_backend():
    url = os.environ["SERVICEPILOT_TEST_POSTGRES_URL"]
    engine = create_engine(url, connect_args={"prepare_threshold": None})
    assert engine.dialect.name == "postgresql"
    with engine.connect() as conn:
        version = conn.execute(text("SELECT extversion FROM pg_extension WHERE extname='vector'")).scalar_one()
        udt = conn.execute(text("SELECT udt_name FROM information_schema.columns WHERE table_name='chunks' AND column_name='embedding'")).scalar_one()
        assert version
        assert udt == "vector"
    engine.dispose()
    from app.retrieval import Retriever
    from app.database import make_session_factory
    settings = Settings.from_env()
    # Uses the passed real PG URL and read-only retrieval; does not mutate the DB.
    live_engine = create_engine(url, connect_args={"prepare_threshold": None})
    SessionLocal = make_session_factory(live_engine)
    retriever = Retriever(dim=384, session_factory=SessionLocal)
    with SessionLocal() as session:
        assert retriever.rebuild(session) >= 152
    assert retriever.vector_backend == "pgvector"
    hits = retriever.search("CAM-A1升级后离线，红灯快闪", top_k=5, mode="hybrid", device_model="CAM-A1")
    assert hits and hits[0].doc_id.startswith("kb-cam-a1")
    live_engine.dispose()
