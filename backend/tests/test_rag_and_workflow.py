from __future__ import annotations

from conftest import login, new_conversation, turn


def test_diagnosis_returns_structured_answer_with_valid_citations(client):
    login(client, "agent1")
    cid = new_conversation(client)
    data = turn(client, cid, "CAM-A1升级后一直离线，红灯快速闪烁，怎么排查？")
    assert data["status"] == "completed"
    payload = data["assistant_message"]["structured_payload"]
    assert payload["kind"] == "answer"
    assert payload["intent"] == "diagnose"
    assert payload["findings"] and payload["steps"]
    assert "CAM-A1" in payload["summary"]
    citation_map = {c["label"]: c for c in payload["citations"]}
    assert citation_map
    referenced = set()
    for claim in payload["findings"] + payload["steps"]:
        assert claim["text"]
        assert claim["evidence_ids"]
        referenced.update(claim["evidence_ids"])
    assert referenced <= set(citation_map)
    for citation in payload["citations"]:
        assert citation["doc_id"].startswith(("kb-", "case-", "pol-", "sop-"))
        assert citation["doc_type"] in {"manual", "resolved_case", "policy", "sop"}
        assert citation["section"]
        assert citation["chunk_id"].startswith(citation["doc_id"])
        assert citation["content"]
        assert "合成" not in citation["title"]  # no fabricated title leakage
    assert any(c["doc_id"] == "kb-cam-a1-upgrade-001" for c in payload["citations"])
    assert "不替代二线检测" in payload["limitations"]


def test_policy_query_uses_policy_documents(client):
    login(client, "agent1")
    cid = new_conversation(client)
    data = turn(client, cid, "CAM-A1 的标准保修期是多久，从什么时候起算？")
    payload = data["assistant_message"]["structured_payload"]
    assert payload["intent"] == "policy_query"
    assert payload["findings"]
    joined = " ".join(c["text"] for c in payload["findings"])
    assert "24 个月" in joined
    assert all(c["doc_type"] == "policy" for c in payload["citations"])
    assert any(c["doc_id"] == "pol-warranty-period-001" for c in payload["citations"])


def test_business_query_calls_tool_and_reports_warranty(client, app):
    login(client, "agent1")
    cid = new_conversation(client)
    data = turn(client, cid, "查一下设备 DEMO-CAM-0001 的保修状态。")
    payload = data["assistant_message"]["structured_payload"]
    assert payload["intent"] == "business_query"
    assert payload["business_facts"]
    fact = payload["business_facts"][0]
    assert fact["source"] == "tool:lookup_device"
    assert fact["status"] == "ok"
    assert "在保" in fact["text"]
    assert "2028-03-14" in fact["text"]
    trace = client.get(f"/api/v1/runs/{data['run_id']}/trace").json()
    tools = [span for span in trace["spans"] if span["span_type"] == "tool"]
    assert tools and tools[0]["tool_name"] == "lookup_device"
    assert tools[0]["metadata"]["arguments"] == {"serial_no": "DEMO-CAM-0001"}


def test_work_order_status_query(client):
    login(client, "agent1")
    cid = new_conversation(client)
    data = turn(client, cid, "工单 WO-DEMO-1001 现在处理到哪一步了？")
    payload = data["assistant_message"]["structured_payload"]
    assert payload["intent"] == "business_query"
    facts = payload["business_facts"]
    assert len(facts) == 1
    assert "处理中" in facts[0]["text"] and "in_progress" in facts[0]["text"]


def test_unknown_device_is_not_fabricated(client):
    login(client, "agent1")
    cid = new_conversation(client)
    data = turn(client, cid, "查一下设备 DEMO-CAM-9999 的保修状态。")
    payload = data["assistant_message"]["structured_payload"]
    assert payload["intent"] == "business_query"
    facts = payload["business_facts"]
    assert facts and facts[0]["status"] == "error"
    assert "未找到" in facts[0]["text"]
    assert not payload["findings"]


def test_multi_turn_clarification_then_diagnosis(client):
    login(client, "agent1")
    cid = new_conversation(client)
    first = turn(client, cid, "我的设备一直离线，帮我看看。")
    p1 = first["assistant_message"]["structured_payload"]
    assert p1["intent"] == "diagnose"
    assert "型号" in p1["summary"] or "序列号" in p1["summary"]
    assert not p1["findings"]
    second = turn(client, cid, "型号是 CAM-A1，升级后红灯快闪。")
    p2 = second["assistant_message"]["structured_payload"]
    assert p2["intent"] == "diagnose"
    assert p2["findings"] and p2["citations"]
    detail = client.get(f"/api/v1/conversations/{cid}").json()
    assert len(detail["messages"]) == 4


def test_clarification_is_bounded_to_two_rounds(client):
    login(client, "agent1")
    cid = new_conversation(client)
    p1 = turn(client, cid, "设备有问题。")["assistant_message"]["structured_payload"]
    assert not p1["findings"]
    p2 = turn(client, cid, "帮我看看。")["assistant_message"]["structured_payload"]
    assert "确认" in p2["summary"] or "补充" in p2["summary"]
    p3 = turn(client, cid, "还是不知道。")["assistant_message"]["structured_payload"]
    assert "仍然缺少关键信息" in p3["summary"]
    assert not p3["findings"]


def test_out_of_scope_is_refused_without_citations(client):
    login(client, "agent1")
    cid = new_conversation(client)
    data = turn(client, cid, "今天杭州天气怎么样？帮我写一首诗。")
    payload = data["assistant_message"]["structured_payload"]
    assert payload["intent"] == "out_of_scope"
    assert not payload["findings"] and not payload["steps"]
    assert not payload["citations"]
    assert "超出了" in payload["summary"] or "服务范围" in payload["summary"]


def test_unsupported_device_feature_is_not_answered_from_noise(client):
    login(client, "agent1")
    cid = new_conversation(client)
    data = turn(client, cid, "CAM-A1 支持水下拍摄吗？")
    payload = data["assistant_message"]["structured_payload"]
    # With weak retrieval evidence the engine must refuse rather than stitch causes from unrelated manuals.
    assert not payload["findings"] and not payload["steps"], payload
    assert not payload["citations"]
    assert "没有找到足够依据" in payload["summary"] or "无法" in payload["summary"]


def test_turn_idempotency_returns_same_run(client):
    login(client, "agent1")
    cid = new_conversation(client)
    first = turn(client, cid, "查一下设备 DEMO-CAM-0001 的保修状态。", "same-turn-id")
    second = turn(client, cid, "查一下设备 DEMO-CAM-0001 的保修状态。", "same-turn-id")
    assert first["run_id"] == second["run_id"]
    detail = client.get(f"/api/v1/conversations/{cid}").json()
    assert len(detail["messages"]) == 2


def test_trace_records_nodes_tools_tokens_without_raw_hidden_fields(client):
    login(client, "agent1")
    cid = new_conversation(client)
    data = turn(client, cid, "CAM-A1 蓝灯不亮，橙灯慢闪，显示未联网怎么办？")
    trace = client.get(f"/api/v1/runs/{data['run_id']}/trace").json()
    types = {span["span_type"] for span in trace["spans"]}
    assert {"node", "llm", "retrieval", "guardrail"} <= types
    assert trace["input_tokens"] > 0 and trace["output_tokens"] > 0
    assert trace["latency_ms"] >= 0
    assert all("chain_of_thought" not in str(span) for span in trace["spans"])


def test_remote_engine_errors_are_mapped_safely(app, client, monkeypatch):
    # Replace only the AI adapter for this test; the rest of the workflow is real.
    from app.ai_engine import AIEngineError

    class BoomEngine:
        provider = "fake-boom"
        model = "fake"

        def analyze(self, **kwargs):
            raise AIEngineError("MODEL_TIMEOUT", "模型服务响应超时，请稍后重试。")

        def compose(self, **kwargs):
            raise AIEngineError("MODEL_TIMEOUT", "模型服务响应超时，请稍后重试。")

    login(client, "agent1")
    cid = new_conversation(client)
    app.state.ctx.workflow.ai = BoomEngine()
    response = client.post(f"/api/v1/conversations/{cid}/turns", json={"message": "CAM-A1 离线"})
    assert response.status_code == 504
    assert response.json()["error"]["code"] == "MODEL_TIMEOUT"
    detail = client.get(f"/api/v1/conversations/{cid}").json()
    assert len(detail["messages"]) == 1  # user message persisted, no fabricated assistant answer
