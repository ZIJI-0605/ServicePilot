from __future__ import annotations

import json

import httpx
import pytest

from app.ai_engine import AIEngineError, LocalAIEngine, OpenAICompatibleEngine
from app.config import Settings


def test_local_analyzer_routes_and_extracts_slots():
    engine = LocalAIEngine()
    a = engine.analyze(message="CAM-A1升级后离线，红灯快闪", context={}, recent_messages=[]).data
    assert a.intent == "diagnose"
    assert a.slots.model == "CAM-A1"
    assert a.slots.symptom

    b = engine.analyze(message="帮我查 DEMO-CAM-0001 的保修状态", context={}, recent_messages=[]).data
    assert b.intent == "business_query"
    assert b.slots.serial_no == "DEMO-CAM-0001"

    c = engine.analyze(message="DEMO-NVR-0001 升级后一直离线，请帮我创建维修工单。", context={}, recent_messages=[]).data
    assert c.intent == "create_work_order" and c.write_requested
    assert c.slots.serial_no == "DEMO-NVR-0001"

    d = engine.analyze(message="工单 WO-DEMO-1001 现在什么状态？", context={}, recent_messages=[]).data
    assert d.intent == "business_query" and d.slots.work_order_no == "WO-DEMO-1001"

    e = engine.analyze(message="今天天气怎么样？", context={}, recent_messages=[]).data
    assert e.intent == "out_of_scope"

    f = engine.analyze(
        message="序列号是 DEMO-CAM-0001，升级后离线红灯快闪。",
        context={"pending_intent": "create_work_order", "clarify_rounds": 1},
        recent_messages=[],
    ).data
    assert f.intent == "create_work_order" and f.write_requested


def test_local_composer_never_cites_outside_evidence():
    engine = LocalAIEngine()
    evidence = [
        {
            "label": "E1",
            "doc_id": "demo-manual",
            "doc_type": "manual",
            "section_path": "可能原因",
            "content": "[可能原因]\n- 升级过程中断电。\n- 固件包型号不匹配。",
            "retrieval_route": "hybrid-rrf",
            "vector_score": 0.5,
            "lexical_score": 50.0,
        },
        {
            "label": "E2",
            "doc_id": "demo-manual",
            "doc_type": "manual",
            "section_path": "建议排查步骤",
            "content": "[建议排查步骤]\n1. 先看指示灯。\n2. 核对固件包型号。",
            "retrieval_route": "hybrid-rrf",
            "vector_score": 0.45,
            "lexical_score": 45.0,
        },
    ]
    from app.schemas import Slots

    draft = engine.compose(
        message="CAM-A1 升级失败",
        intent="diagnose",
        slots=Slots(model="CAM-A1", symptom="升级后离线"),
        evidence=evidence,
        tool_results=[],
    ).data
    assert len(draft.findings) == 2 and len(draft.steps) == 2
    assert all(set(c.evidence_ids) <= {"E1", "E2"} for c in [*draft.findings, *draft.steps])
    assert draft.proposed_work_order is None

    empty = engine.compose(
        message="CAM-A1 支持水下拍摄吗",
        intent="diagnose",
        slots=Slots(model="CAM-A1", symptom="水下拍摄"),
        evidence=[],
        tool_results=[],
    ).data
    assert not empty.findings and not empty.steps and not empty.proposed_work_order


def _remote_settings() -> Settings:
    return Settings(
        llm_api_key="test-key",
        llm_base_url="https://llm.example.test/v1",
        llm_model="demo-model",
        llm_timeout_seconds=5,
    )


def test_openai_compatible_adapter_parses_json_and_usage():
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        assert request.headers["authorization"] == "Bearer test-key"
        body = json.loads(request.content)
        assert body["model"] == "demo-model"
        assert body["temperature"] == 0
        assert body["response_format"] == {"type": "json_object"}
        content = json.dumps(
            {
                "intent": "diagnose",
                "slots": {"model": "CAM-A1", "serial_no": None, "work_order_no": None, "symptom": "离线", "store_code": None},
                "write_requested": False,
                "confidence": 0.9,
            },
            ensure_ascii=False,
        )
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": content}}],
                "usage": {"prompt_tokens": 123, "completion_tokens": 45},
            },
        )

    engine = OpenAICompatibleEngine(_remote_settings(), transport=httpx.MockTransport(handler))
    result = engine.analyze(message="CAM-A1 离线", context={}, recent_messages=[])
    assert calls == 1
    assert result.data.intent == "diagnose" and result.data.slots.model == "CAM-A1"
    assert result.input_tokens == 123 and result.output_tokens == 45
    assert result.provider == "openai-compatible" and result.model == "demo-model"


def test_openai_compatible_adapter_retries_invalid_json_once_then_fails():
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(200, json={"choices": [{"message": {"content": "这不是 JSON"}}]})

    engine = OpenAICompatibleEngine(_remote_settings(), transport=httpx.MockTransport(handler))
    with pytest.raises(AIEngineError) as exc:
        engine.analyze(message="CAM-A1 离线", context={}, recent_messages=[])
    assert exc.value.code == "MODEL_INVALID_OUTPUT"
    assert calls == 2


def test_openai_compatible_adapter_maps_timeout_and_validation_error():
    def timeout(request):
        raise httpx.ReadTimeout("timeout", request=request)

    engine = OpenAICompatibleEngine(_remote_settings(), transport=httpx.MockTransport(timeout))
    with pytest.raises(AIEngineError) as exc:
        engine.analyze(message="CAM-A1 离线", context={}, recent_messages=[])
    assert exc.value.code == "MODEL_TIMEOUT"

    def bad_schema(request):
        return httpx.Response(200, json={"choices": [{"message": {"content": '{"intent":"invented"}'}}]})

    engine2 = OpenAICompatibleEngine(_remote_settings(), transport=httpx.MockTransport(bad_schema))
    with pytest.raises(AIEngineError) as exc2:
        engine2.analyze(message="CAM-A1 离线", context={}, recent_messages=[])
    assert exc2.value.code == "MODEL_INVALID_OUTPUT"
