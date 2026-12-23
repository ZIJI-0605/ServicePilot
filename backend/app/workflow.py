"""LangGraph-orchestrated RAG workflow with approval-gated writes."""

from __future__ import annotations

import json
import re
import threading
import time
from typing import Any, TypedDict

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from . import models
from .ai_engine import AIEngineError, AIResult, KNOWN_MODELS
from .config import Settings
from .retrieval import Evidence, Retriever
from .schemas import (
    INTENT_LABELS,
    Analysis,
    AnswerDraft,
    Claim,
    Slots,
    WorkOrderProposal,
)
from .services import (
    ApprovalService,
    ServiceError,
    add_audit,
    iso,
    public_evidence,
    serialize_approval,
)
from .tools import ToolService, derive_tool_calls


class WorkflowState(TypedDict, total=False):
    run_id: str
    conversation_id: str
    user_id: str
    user_role: str
    user_message: str
    context: dict[str, Any]
    recent_messages: list[dict[str, Any]]
    analysis: dict[str, Any]
    intent: str
    write_requested: bool
    slots: dict[str, Any]
    missing_slots: list[str]
    evidence: list[dict[str, Any]]
    tool_results: list[dict[str, Any]]
    draft: dict[str, Any]
    action: str
    citations: list[dict[str, Any]]
    resume_marker: dict[str, Any]
    approval_id: str | None
    pending_response: dict[str, Any]
    final_response: dict[str, Any]


class WorkflowService:
    def __init__(
        self,
        *,
        settings: Settings,
        session_factory: sessionmaker,
        retriever: Retriever,
        ai_engine: Any,
        tools: ToolService,
        approvals: ApprovalService,
    ) -> None:
        self.settings = settings
        self.SessionLocal = session_factory
        self.retriever = retriever
        self.ai = ai_engine
        self.tools = tools
        self.approvals = approvals
        self.lock = threading.RLock()
        self.saver = InMemorySaver()
        self.graph = self._build_graph()

    # ------------------------------------------------------------------ graph
    def _build_graph(self) -> Any:
        graph = StateGraph(WorkflowState)
        graph.add_node("analyze_request", self._node_analyze)
        graph.add_node("merge_slots", self._node_merge_slots)
        graph.add_node("clarify", self._node_clarify)
        graph.add_node("direct_response", self._node_direct_response)
        graph.add_node("call_read_tools", self._node_call_read_tools)
        graph.add_node("retrieve_evidence", self._node_retrieve)
        graph.add_node("compose_answer", self._node_compose)
        graph.add_node("validate_answer", self._node_validate)
        graph.add_node("propose_approval", self._node_propose_approval)
        graph.add_node("wait_for_approval", self._node_wait_for_approval)
        graph.add_node("finalize_approval", self._node_finalize_approval)
        graph.add_node("persist_normal", self._node_persist_normal)

        graph.add_edge(START, "analyze_request")
        graph.add_edge("analyze_request", "merge_slots")
        graph.add_conditional_edges(
            "merge_slots",
            self._route_after_merge,
            {"clarify": "clarify", "direct_response": "direct_response", "continue": "call_read_tools"},
        )
        graph.add_edge("clarify", "persist_normal")
        graph.add_edge("direct_response", "validate_answer")
        graph.add_edge("call_read_tools", "retrieve_evidence")
        graph.add_edge("retrieve_evidence", "compose_answer")
        graph.add_edge("compose_answer", "validate_answer")
        graph.add_conditional_edges(
            "validate_answer",
            self._route_after_validate,
            {"propose_approval": "propose_approval", "persist_normal": "persist_normal"},
        )
        graph.add_edge("propose_approval", "wait_for_approval")
        graph.add_edge("wait_for_approval", "finalize_approval")
        graph.add_edge("finalize_approval", END)
        graph.add_edge("persist_normal", END)
        return graph.compile(checkpointer=self.saver)

    # ---------------------------------------------------------------- tracing
    def _span(
        self,
        run_id: str,
        node_name: str,
        span_type: str,
        started: float,
        *,
        status: str = "ok",
        tool_name: str | None = None,
        result: AIResult | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        try:
            with self.SessionLocal() as session:
                session.add(
                    models.TraceSpan(
                        run_id=run_id,
                        node_name=node_name,
                        span_type=span_type,
                        tool_name=tool_name,
                        status=status,
                        duration_ms=round((time.perf_counter() - started) * 1000, 2),
                        input_tokens=result.input_tokens if result else 0,
                        output_tokens=result.output_tokens if result else 0,
                        cost_estimate=result.cost_estimate if result else 0.0,
                        safe_metadata=metadata or {},
                    )
                )
                session.commit()
        except Exception:
            # Telemetry must never break the user's main workflow.
            pass

    # ------------------------------------------------------------------ nodes
    def _node_analyze(self, state: WorkflowState) -> dict[str, Any]:
        started = time.perf_counter()
        result: AIResult = self.ai.analyze(
            message=state["user_message"],
            context=state.get("context") or {},
            recent_messages=state.get("recent_messages") or [],
        )
        analysis: Analysis = result.data
        self._span(
            state["run_id"], "analyze_request", "llm", started, result=result,
            metadata={"intent": analysis.intent, "provider": result.provider, "model": result.model},
        )
        with self.SessionLocal() as session:
            run = session.get(models.Run, state["run_id"])
            if run is not None:
                run.intent = analysis.intent
                session.commit()
        return {"analysis": analysis.model_dump()}

    def _node_merge_slots(self, state: WorkflowState) -> dict[str, Any]:
        started = time.perf_counter()
        analysis = Analysis.model_validate(state["analysis"])
        context = dict(state.get("context") or {})
        previous = dict(context.get("slots") or {})
        incoming = analysis.slots.model_dump(exclude_none=True)
        # LLMs occasionally put an asset serial into the `model` slot. Normalise
        # identifiers deterministically instead of trusting the field name.
        raw_model = str(incoming.get("model") or "").strip().upper()
        if raw_model:
            if re.fullmatch(r"DEMO-(CAM|NVR|GW)-\d{4}", raw_model):
                incoming.pop("model", None)
                incoming.setdefault("serial_no", raw_model)
            elif raw_model in KNOWN_MODELS:
                incoming["model"] = raw_model
            else:
                inferred = next((m for m in KNOWN_MODELS if m in raw_model), None)
                if inferred:
                    incoming["model"] = inferred
                else:
                    incoming.pop("model", None)
        if incoming.get("serial_no"):
            match = re.search(r"DEMO[-_\s]?(CAM|NVR|GW)[-_\s]?(\d{4})", str(incoming["serial_no"]).upper())
            if match:
                incoming["serial_no"] = f"DEMO-{match.group(1)}-{match.group(2)}"
        if incoming.get("work_order_no"):
            match = re.search(r"WO[-_\s]?DEMO[-_\s]?([A-Z0-9]{4,12})", str(incoming["work_order_no"]).upper())
            if match:
                incoming["work_order_no"] = f"WO-DEMO-{match.group(1)}"
        for key, value in incoming.items():
            if isinstance(value, str):
                value = value.strip()
            if value:
                previous[key] = value
        if previous.get("serial_no"):
            previous["serial_no"] = str(previous["serial_no"]).upper().strip()
        if previous.get("work_order_no"):
            previous["work_order_no"] = str(previous["work_order_no"]).upper().strip()
        slots = Slots.model_validate(previous)
        intent = analysis.intent
        # Continue a clarification thread deterministically: once we asked for
        # the serial/symptom for a write request, a follow-up that supplies the
        # missing slots must not silently downgrade into a plain diagnosis.
        pending_intent = context.get("pending_intent")
        if pending_intent == "create_work_order" and intent in {"diagnose", "business_query", "policy_query", "create_work_order"}:
            if slots.serial_no or slots.symptom:
                intent = "create_work_order"
        elif pending_intent == "business_query" and intent in {"diagnose", "business_query", "policy_query", "create_work_order"}:
            if slots.work_order_no or slots.serial_no:
                intent = "business_query"
        elif pending_intent == "diagnose" and intent in {"diagnose", "business_query", "policy_query"}:
            if slots.symptom and (slots.serial_no or slots.model):
                intent = "diagnose"
        # Business-record lookups are identifiable by a concrete identifier and
        # transactional wording; the analyzer sometimes labels them as a generic
        # policy question. This affects routing/trace labels, not permissions.
        if intent in {"diagnose", "policy_query"} and (slots.serial_no or slots.work_order_no):
            message_lower = str(state["user_message"]).lower()
            record_cues = ("保修状态", "过保", "保修截止", "型号", "固件版本", "固件", "工单进度", "处理得怎么样", "查一下", "帮我查", "查询")
            if any(cue in message_lower for cue in record_cues):
                intent = "business_query"
        # Capability questions about a concrete model are diagnosis/capability
        # queries, not a warranty-policy lookup.
        if intent == "policy_query" and slots.model and any(cue in str(state["user_message"]) for cue in ("支持", "能否", "可以", "防水", "功能")):
            intent = "diagnose"
        write_requested = bool(analysis.write_requested or intent == "create_work_order")
        missing = self._missing_slots(intent, slots)
        context["slots"] = slots.model_dump(exclude_none=True)
        context["last_intent"] = intent
        if missing:
            context["pending_intent"] = intent if intent in {"diagnose", "create_work_order", "business_query"} else None
            if "clarify_rounds" not in context:
                context["clarify_rounds"] = 0
        else:
            context["pending_intent"] = None
            context["clarify_rounds"] = 0
            context.pop("last_missing", None)
        self._span(
            state["run_id"], "merge_slots", "node", started,
            metadata={"intent": intent, "slot_keys": sorted(k for k, v in slots.model_dump().items() if v), "missing": missing},
        )
        return {
            "intent": intent,
            "write_requested": write_requested,
            "slots": slots.model_dump(exclude_none=True),
            "missing_slots": missing,
            "context": context,
        }

    @staticmethod
    def _missing_slots(intent: str, slots: Slots) -> list[str]:
        missing: list[str] = []
        if intent == "diagnose":
            if not slots.symptom:
                missing.append("symptom")
            if not slots.model and not slots.serial_no:
                missing.append("device_identifier")
        elif intent == "create_work_order":
            if not slots.symptom:
                missing.append("symptom")
            if not slots.serial_no:
                missing.append("serial_no")
        elif intent == "business_query":
            if not slots.work_order_no and not slots.serial_no:
                missing.append("ticket_or_serial")
        return missing

    def _route_after_merge(self, state: WorkflowState) -> str:
        if state.get("missing_slots"):
            return "clarify"
        if state.get("intent") in {"smalltalk", "out_of_scope"}:
            return "direct_response"
        return "continue"

    def _node_clarify(self, state: WorkflowState) -> dict[str, Any]:
        started = time.perf_counter()
        context = dict(state.get("context") or {})
        missing = state.get("missing_slots") or []
        intent = state.get("intent") or "diagnose"
        prior_rounds = int(context.get("clarify_rounds") or 0)
        if prior_rounds >= self.settings.max_clarify_rounds:
            draft = AnswerDraft(
                summary="经过补充后，仍然缺少关键信息，我无法给出可靠的针对性判断。",
                limitations="关键字段仍为空，继续猜测设备型号或故障原因可能造成误导。",
                next_action="请核对机身标签上的型号、序列号与故障现象后重新描述，或直接转人工支持。",
            )
            context["pending_intent"] = None
            context["clarify_rounds"] = 0
            self._span(
                state["run_id"], "clarify", "node", started,
                metadata={"round": prior_rounds, "fallback": True, "missing": missing},
            )
            return {"draft": draft.model_dump(), "context": context, "action": "clarify"}

        questions: list[str] = []
        if "device_identifier" in missing:
            questions.append("请提供设备型号（如 CAM-A1）或序列号（如 DEMO-CAM-0001）")
        if "serial_no" in missing:
            questions.append("请提供需要报修设备的序列号（机身标签上的 DEMO-…，用于核验门店与保修）")
        if "symptom" in missing:
            questions.append("请描述具体故障现象，例如何时开始、指示灯状态、是否升级过或做过哪些操作")
        if "ticket_or_serial" in missing:
            questions.append("请提供工单号（如 WO-DEMO-1001）或演示设备序列号（如 DEMO-CAM-0001）")
        question_text = "；".join(questions) if questions else "请补充设备型号、序列号和具体现象"
        draft = AnswerDraft(
            summary=f"为了继续处理，我需要再确认一项信息：{question_text}。",
            limitations="目前信息不足，尚未调用业务查询或生成建单提案；我不会猜测缺失字段。",
            next_action=question_text + "。",
        )
        context["clarify_rounds"] = prior_rounds + 1
        context["pending_intent"] = intent if intent in {"diagnose", "create_work_order", "business_query"} else None
        context["last_missing"] = missing
        self._span(
            state["run_id"], "clarify", "node", started,
            metadata={"round": prior_rounds + 1, "missing": missing},
        )
        return {"draft": draft.model_dump(), "context": context, "action": "clarify"}

    def _node_direct_response(self, state: WorkflowState) -> dict[str, Any]:
        started = time.perf_counter()
        slots = Slots.model_validate(state.get("slots") or {})
        result: AIResult = self.ai.compose(
            message=state["user_message"],
            intent=state["intent"],
            slots=slots,
            evidence=[],
            tool_results=[],
        )
        self._span(
            state["run_id"], "direct_response", "llm", started, result=result,
            metadata={"intent": state["intent"]},
        )
        return {
            "draft": result.data.model_dump(),
            "action": "refused" if state.get("intent") == "out_of_scope" else "answered",
        }

    def _node_call_read_tools(self, state: WorkflowState) -> dict[str, Any]:
        started = time.perf_counter()
        slots = Slots.model_validate(state.get("slots") or {})
        calls = derive_tool_calls(slots)
        planner = "deterministic-safety-net"
        if (
            self.settings.llm_mode == "remote"
            and hasattr(self.ai, "plan_tools")
            and (slots.serial_no or slots.work_order_no)
        ):
            plan_started = time.perf_counter()
            try:
                plan_result: AIResult = self.ai.plan_tools(
                    message=state["user_message"], intent=state["intent"], slots=slots
                )
                calls = plan_result.data
                planner = "llm-function-calling"
                self._span(
                    state["run_id"], "plan_tool_calls", "llm", plan_started, result=plan_result,
                    metadata={"planner": planner, "proposed_tools": [c["name"] for c in calls]},
                )
            except AIEngineError as exc:
                self._span(
                    state["run_id"], "plan_tool_calls", "llm", plan_started, status="error",
                    metadata={"planner": planner, "error_code": exc.code, "fallback": "deterministic_slots"},
                )
                calls = derive_tool_calls(slots)
            # Reliability backstop: if the model omits an obviously required read
            # for identifiers already present, the deterministic planner fills it.
            planned = {(c["name"], tuple(sorted(c["arguments"].items()))) for c in calls}
            for fallback in derive_tool_calls(slots):
                key = (fallback["name"], tuple(sorted(fallback["arguments"].items())))
                if key not in planned:
                    calls.append(fallback)
                    planned.add(key)
            if not calls and derive_tool_calls(slots):
                planner = "llm+deterministic-safety-net"
        calls = calls[: self.settings.max_tool_calls]
        results: list[dict[str, Any]] = []
        pending_spans: list[tuple[float, str, str, dict[str, Any]]] = []
        with self.SessionLocal() as session:
            for index, call in enumerate(calls, start=1):
                call_started = time.perf_counter()
                name = call["name"]
                arguments = call["arguments"]
                tool_result = self.tools.execute_read_tool(session, name, arguments)
                status = "ok" if tool_result.get("ok") else "error"
                # Record spans only after this DB session closes. PGlite has one
                # backend and a nested session inside an open transaction would
                # deadlock; this also keeps production transactions shorter.
                pending_spans.append((call_started, name, status, {"arguments": arguments, "error_code": tool_result.get("error", {}).get("code")}))
                results.append(
                    {
                        "tool_call_id": f"tc_{state['run_id'][:6]}_{index}",
                        "name": name,
                        "arguments": arguments,
                        "result": tool_result,
                    }
                )
                if name == "lookup_device" and tool_result.get("ok"):
                    data = tool_result["data"]
                    slots.model = data["model"]
                    slots.store_code = data["store_code"]
        for call_started, name, status, metadata in pending_spans:
            self._span(
                state["run_id"], "call_read_tools", "tool", call_started,
                status=status, tool_name=name, metadata=metadata,
            )
        context = dict(state.get("context") or {})
        context["slots"] = slots.model_dump(exclude_none=True)
        self._span(
            state["run_id"], "call_read_tools", "node", started,
            metadata={"tool_count": len(results), "tools": [c["name"] for c in calls], "planner": planner},
        )
        return {"slots": slots.model_dump(exclude_none=True), "tool_results": results, "context": context}

    def _node_retrieve(self, state: WorkflowState) -> dict[str, Any]:
        started = time.perf_counter()
        slots = Slots.model_validate(state.get("slots") or {})
        message = state["user_message"]
        symptom = slots.symptom or ""
        # Do not let a user's tentative diagnosis ("...，是升级失败吗？") anchor
        # retrieval; search from observed symptoms instead. This is a small,
        # deterministic query-condensation step.
        condensed = re.sub(
            r"[，,]\s*(?:是|是不是|会不会是)[^，,。？?]{1,24}吗[？?]?\s*$", "", message
        ).strip() or message
        if symptom == message:
            symptom = condensed
        parts = [condensed]
        if symptom and symptom not in message:
            parts.append(symptom)
        elif symptom and symptom != message and symptom not in parts:
            parts.append(symptom)
        if slots.model:
            parts.append(slots.model)
        query = " ".join(parts)
        if self.settings.retrieval_mode == "none":
            found = []
        else:
            found = self.retriever.search(
                query,
                top_k=10,
                mode=self.settings.retrieval_mode,
                device_model=slots.model,
            )
        evidence = [ev.to_dict() for ev in found]
        metadata = {
            "mode": self.settings.retrieval_mode,
            "query": query[:240],
            "device_model": slots.model,
            "hit_count": len(evidence),
            "hits": [
                {
                    "label": ev["label"],
                    "chunk_id": ev["chunk_id"],
                    "doc_id": ev["doc_id"],
                    "section": ev["section_path"],
                    "score": ev["score"],
                    "vector_score": ev["vector_score"],
                    "lexical_score": ev["lexical_score"],
                }
                for ev in evidence[:8]
            ],
        }
        self._span(state["run_id"], "retrieve_evidence", "retrieval", started, metadata=metadata)
        return {"evidence": evidence}

    def _node_compose(self, state: WorkflowState) -> dict[str, Any]:
        started = time.perf_counter()
        slots = Slots.model_validate(state.get("slots") or {})
        revision_notes: list[str] | None = None
        for attempt in range(2):
            attempt_started = time.perf_counter()
            try:
                if self.settings.llm_mode == "remote":
                    result: AIResult = self.ai.compose(
                        message=state["user_message"],
                        intent=state["intent"],
                        slots=slots,
                        evidence=state.get("evidence") or [],
                        tool_results=state.get("tool_results") or [],
                        revision_notes=revision_notes,
                    )
                else:
                    result = self.ai.compose(
                        message=state["user_message"],
                        intent=state["intent"],
                        slots=slots,
                        evidence=state.get("evidence") or [],
                        tool_results=state.get("tool_results") or [],
                    )
            except AIEngineError as exc:
                self._span(
                    state["run_id"], "compose_answer", "llm", attempt_started,
                    status="error", metadata={"error_code": exc.code, "attempt": attempt + 1},
                )
                raise
            self._span(
                state["run_id"], "compose_answer", "llm", attempt_started, result=result,
                metadata={
                    "intent": state["intent"], "provider": result.provider, "model": result.model,
                    "attempt": attempt + 1, "revised": bool(revision_notes),
                },
            )
            draft = result.data.model_dump()
            if self.settings.llm_mode != "remote" or not hasattr(self.ai, "review_answer"):
                return {"draft": draft, "action": self._draft_action(state.get("intent"), draft)}
            # Critic Agent: independent groundedness check before user-visible output.
            critic_started = time.perf_counter()
            try:
                review: AIResult = self.ai.review_answer(
                    message=state["user_message"],
                    intent=state["intent"],
                    evidence=state.get("evidence") or [],
                    draft=draft,
                    tool_results=state.get("tool_results") or [],
                )
            except AIEngineError as exc:
                self._span(
                    state["run_id"], "review_answer", "guardrail", critic_started, status="error",
                    metadata={"error_code": exc.code, "attempt": attempt + 1},
                )
                raise
            verdict = review.data
            self._span(
                state["run_id"], "review_answer", "guardrail", critic_started, result=review,
                metadata={
                    "passed": verdict.passed, "issues": verdict.issues[:5],
                    "unsupported_claim_count": verdict.unsupported_claim_count,
                    "attempt": attempt + 1, "provider": review.provider, "model": review.model,
                },
            )
            if verdict.passed:
                return {"draft": draft, "action": self._draft_action(state.get("intent"), draft)}
            if attempt == 0:
                revision_notes = verdict.issues or ["请仅保留有直接证据支持的陈述并修正无依据内容。"]
                continue
            raise AIEngineError("ANSWER_REVIEW_FAILED", "回答未通过事实验证，已停止输出以避免误导，请稍后重试。")
        raise AIEngineError("ANSWER_REVIEW_FAILED", "回答审核未通过，请稍后重试。")

    @staticmethod
    def _draft_action(intent: str | None, draft: dict[str, Any]) -> str:
        if intent == "out_of_scope":
            return "refused"
        if intent in {"diagnose", "policy_query", "create_work_order"} and not (draft.get("findings") or draft.get("steps")):
            return "refused"
        return "answered"

    def _node_validate(self, state: WorkflowState) -> dict[str, Any]:
        started = time.perf_counter()
        draft = AnswerDraft.model_validate(state["draft"])
        allowed = {ev["label"] for ev in state.get("evidence") or []}
        dropped_unsupported = 0
        for attr in ("findings", "steps"):
            kept = []
            for claim in getattr(draft, attr):
                if claim.evidence_ids and set(claim.evidence_ids).issubset(allowed):
                    kept.append(claim)
                else:
                    # Fail-safe pruning: an unsupported/uncited model claim never
                    # reaches the user. We retain any independently grounded
                    # business facts/tool results instead of failing the whole turn.
                    dropped_unsupported += 1
            setattr(draft, attr, kept)
        if (
            dropped_unsupported
            and not draft.findings
            and not draft.steps
            and not draft.business_facts
            and state.get("intent") in {"diagnose", "policy_query"}
        ):
            draft.summary = "没有找到足够依据，无法给出可靠的针对性结论。"
            draft.limitations = (draft.limitations + " 部分未提供可核验证据的内容已由安全校验移除。").strip()
            draft.next_action = "请补充设备型号、序列号或更具体的故障现象，或转人工支持。"
        intent = state.get("intent")
        if intent != "create_work_order":
            draft.proposed_work_order = None
        else:
            serial = (state.get("slots") or {}).get("serial_no")
            verified = any(
                tr.get("name") == "lookup_device"
                and tr.get("result", {}).get("ok")
                and tr["result"]["data"].get("serial_no") == serial
                and tr["result"]["data"].get("device_status") == "active"
                for tr in state.get("tool_results") or []
            )
            if draft.proposed_work_order is not None and not verified:
                raise AIEngineError("MODEL_INVALID_OUTPUT", "未核验设备却生成建单提案，已安全中止。")
            if verified and draft.proposed_work_order is None:
                raise AIEngineError("MODEL_INVALID_OUTPUT", "建单回答缺少结构化提案，已安全中止。")
        used_labels: set[str] = set()
        for claim in [*draft.findings, *draft.steps]:
            used_labels.update(claim.evidence_ids)
        citations = [
            public_evidence(ev)
            for ev in state.get("evidence") or []
            if ev["label"] in used_labels
        ]
        citations.sort(key=lambda c: int(str(c["label"]).replace("E", "") or 0))
        self._span(
            state["run_id"], "validate_answer", "guardrail", started,
            metadata={
                "citation_count": len(citations), "finding_count": len(draft.findings),
                "step_count": len(draft.steps), "dropped_unsupported_claims": dropped_unsupported,
            },
        )
        final_action = state.get("action") or "answered"
        if (
            dropped_unsupported and not draft.findings and not draft.steps and not draft.business_facts
            and state.get("intent") in {"diagnose", "policy_query"}
        ):
            final_action = "refused"
        return {"draft": draft.model_dump(), "citations": citations, "action": final_action}  # type: ignore[typeddict-unknown-key]

    def _route_after_validate(self, state: WorkflowState) -> str:
        if state.get("intent") == "create_work_order" and (state.get("draft") or {}).get("proposed_work_order"):
            return "propose_approval"
        return "persist_normal"

    def _node_propose_approval(self, state: WorkflowState) -> dict[str, Any]:
        started = time.perf_counter()
        draft = AnswerDraft.model_validate(state["draft"])
        proposal = draft.proposed_work_order
        if proposal is None:
            raise AIEngineError("MODEL_INVALID_OUTPUT", "缺少建单提案")
        slots = Slots.model_validate(state.get("slots") or {})
        lookup = next(
            (
                tr["result"]["data"]
                for tr in state.get("tool_results") or []
                if tr.get("name") == "lookup_device" and tr.get("result", {}).get("ok")
            ),
            None,
        )
        if lookup is None or not slots.serial_no or lookup["serial_no"] != slots.serial_no:
            raise AIEngineError("MODEL_INVALID_OUTPUT", "设备未通过演示业务库核验，不能生成提案")
        args = {
            "store_code": lookup["store_code"],
            "store_name": lookup.get("store_name", ""),
            "device_model": lookup.get("model", ""),
            "device_serial": lookup["serial_no"],
            "title": proposal.title,
            "issue_summary": proposal.issue_summary,
            "priority": proposal.priority,
        }
        evidence = state.get("evidence") or []
        used_ids = sorted(
            {eid for claim in [*draft.findings, *draft.steps] for eid in claim.evidence_ids},
            key=lambda x: int(str(x).replace("E", "") or 0),
        )
        draft.next_action = "提案尚未写入工单。请售后主管在“审批中心”核对信息后批准或拒绝；批准后才会创建一张 draft 草稿工单。"
        draft.limitations = (
            (draft.limitations + " ").strip()
            + " 本系统只写入合成演示库，不承诺真实派单、上门时间或费用减免。"
        ).strip()
        with self.SessionLocal() as session:
            run = session.get(models.Run, state["run_id"])
            if run is None:
                raise ServiceError("NOT_FOUND", "运行记录不存在", 404)
            approval = self.approvals.create_pending(
                session,
                run_id=state["run_id"],
                conversation_id=state["conversation_id"],
                requested_by=state["user_id"],
                requested_by_role=state["user_role"],
                args=args,
                evidence=evidence,
                evidence_ids=used_ids,
                reason_summary=(
                    "用户明确请求创建维修工单；设备序列号已通过 lookup_device 在演示业务库核验，"
                    "型号、门店与故障现象齐全。"
                ),
            )
            approval_dict = serialize_approval(session, approval)
            response = self._store_answer(
                session,
                run=run,
                state=state,
                draft=draft,
                approval_dict=approval_dict,
                status="awaiting_approval",
                context=state.get("context") or {},
            )
            session.commit()
        self._span(
            state["run_id"], "propose_approval", "node", started,
            metadata={"approval_id": approval_dict["id"], "args_hash": approval_dict["args_hash"], "write_performed": False},
        )
        return {
            "approval_id": approval_dict["id"],
            "draft": draft.model_dump(),
            "pending_response": response,
        }

    def _node_wait_for_approval(self, state: WorkflowState) -> dict[str, Any]:
        # IMPORTANT: this node is replayed from its start on resume, so it has no side effects.
        decision = interrupt({"approval_id": state.get("approval_id"), "kind": "awaiting_human_approval"})
        return {"resume_marker": decision if isinstance(decision, dict) else {"resumed": True}}  # type: ignore[typeddict-unknown-key]

    def _node_finalize_approval(self, state: WorkflowState) -> dict[str, Any]:
        started = time.perf_counter()
        approval_id = state.get("approval_id")
        if not approval_id:
            raise ServiceError("NOT_FOUND", "审批记录不存在", 404)
        response = self._finalize_from_db(
            approval_id=approval_id,
            state=state,
        )
        self._span(
            state["run_id"], "finalize_approval", "node", started,
            metadata={"approval_id": approval_id, "outcome": response.get("approval", {}).get("status")},
        )
        return {"final_response": response}

    def _node_persist_normal(self, state: WorkflowState) -> dict[str, Any]:
        started = time.perf_counter()
        draft = AnswerDraft.model_validate(state["draft"])
        with self.SessionLocal() as session:
            run = session.get(models.Run, state["run_id"])
            if run is None:
                raise ServiceError("NOT_FOUND", "运行记录不存在", 404)
            response = self._store_answer(
                session,
                run=run,
                state=state,
                draft=draft,
                approval_dict=None,
                status="completed",
                context=state.get("context") or {},
            )
            session.commit()
        self._span(
            state["run_id"], "persist_normal", "node", started,
            metadata={"status": "completed", "message_id": response["assistant_message"]["id"]},
        )
        return {"final_response": response}

    # ------------------------------------------------------------- persistence
    def _store_answer(
        self,
        session: Session,
        *,
        run: models.Run,
        state: WorkflowState,
        draft: AnswerDraft,
        approval_dict: dict[str, Any] | None,
        status: str,
        context: dict[str, Any],
    ) -> dict[str, Any]:
        conversation = session.get(models.Conversation, run.conversation_id)
        if conversation is None:
            raise ServiceError("NOT_FOUND", "会话不存在", 404)
        message_id = models.new_id()
        now = models.utcnow()
        structured = {
            "kind": "answer",
            "action": "approval_required" if approval_dict is not None else (state.get("action") or self._classify_answer_action(state, draft, None)),
            "intent": state.get("intent"),
            "intent_label": INTENT_LABELS.get(state.get("intent") or "", "售后助手"),
            "summary": draft.summary,
            "findings": [c.model_dump() for c in draft.findings],
            "steps": [c.model_dump() for c in draft.steps],
            "business_facts": [f.model_dump() for f in draft.business_facts],
            "limitations": draft.limitations,
            "next_action": draft.next_action,
            "citations": self._citations_for(state, draft),
            "approval": approval_dict,
            "engine": {
                "mode": "remote" if self.settings.llm_mode == "remote" else "local",
                "provider": self.ai.provider,
                "label": self.settings.model_label,
            },
            "run_id": run.id,
        }
        content = draft.summary
        message = models.Message(
            id=message_id,
            conversation_id=run.conversation_id,
            role="assistant",
            content=content,
            structured_payload=structured,
            run_id=run.id,
            created_at=now,
        )
        session.add(message)
        conversation.context_json = context
        conversation.updated_at = now
        if conversation.title in {"新对话", "新的对话", ""}:
            conversation.title = self._title_from_message(state.get("user_message") or "售后咨询")
        run.status = status
        run.intent = state.get("intent")
        run.finished_at = now if status == "completed" else None
        elapsed_ms = round((now - run.started_at).total_seconds() * 1000, 2) if run.started_at else 0.0
        run.latency_ms = max(0.0, elapsed_ms)
        totals = session.execute(
            select(
                func.coalesce(func.sum(models.TraceSpan.input_tokens), 0),
                func.coalesce(func.sum(models.TraceSpan.output_tokens), 0),
                func.coalesce(func.sum(models.TraceSpan.cost_estimate), 0.0),
            ).where(models.TraceSpan.run_id == run.id)
        ).one()
        run.input_tokens, run.output_tokens, run.cost_estimate = int(totals[0]), int(totals[1]), float(totals[2])
        assistant_message = self._message_dict(message)
        response = {
            "run_id": run.id,
            "status": status,
            "assistant_message": assistant_message,
            "approval": approval_dict,
            "usage": {
                "mode": structured["engine"]["mode"],
                "model": self.settings.model_label,
                "input_tokens": run.input_tokens,
                "output_tokens": run.output_tokens,
                "cost_estimate": run.cost_estimate,
            },
        }
        run.response_json = response
        return response

    @staticmethod
    def _classify_answer_action(
        state: WorkflowState, draft: AnswerDraft, approval_dict: dict[str, Any] | None
    ) -> str:
        if approval_dict is not None:
            return "approval_required"
        summary = draft.summary
        if "为了继续处理" in summary or "经过补充后" in summary:
            return "clarify"
        if state.get("intent") == "out_of_scope" or "没有找到足够依据" in summary or "不能生成建单提案" in summary:
            return "refused"
        return "answered"

    @staticmethod
    def _title_from_message(message: str) -> str:
        clean = " ".join(message.split())
        return (clean[:28] + "…") if len(clean) > 28 else clean

    @staticmethod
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

    @staticmethod
    def _citations_for(state: WorkflowState, draft: AnswerDraft) -> list[dict[str, Any]]:
        used: set[str] = set()
        for claim in [*draft.findings, *draft.steps]:
            used.update(claim.evidence_ids)
        citations = [
            public_evidence(ev)
            for ev in state.get("evidence") or []
            if ev.get("label") in used
        ]
        citations.sort(key=lambda c: int(str(c.get("label", "E0")).replace("E", "") or 0))
        return citations

    # ------------------------------------------------------- approval finalize
    def _finalize_from_db(
        self,
        *,
        approval_id: str,
        state: WorkflowState | None = None,
    ) -> dict[str, Any]:
        with self.SessionLocal() as session:
            approval = session.get(models.ApprovalRequest, approval_id)
            if approval is None:
                raise ServiceError("NOT_FOUND", "审批记录不存在", 404)
            run = session.get(models.Run, approval.run_id)
            if run is None:
                raise ServiceError("NOT_FOUND", "运行记录不存在", 404)
            existing_outcome = None
            old_messages = session.scalars(
                select(models.Message).where(
                    models.Message.run_id == run.id,
                    models.Message.role == "assistant",
                ).order_by(models.Message.created_at)
            ).all()
            for msg in old_messages:
                if (msg.structured_payload or {}).get("kind") == "approval_outcome":
                    existing_outcome = msg
                    break
            if existing_outcome is not None and run.response_json:
                return run.response_json

            execution = self.approvals.execute_if_approved(session, approval.id)
            session.expire_all()
            approval = session.get(models.ApprovalRequest, approval.id)
            assert approval is not None
            if approval.status == "executed" and execution and execution.get("ok"):
                order = execution["work_order"]
                text = (
                    f"主管已批准，演示工单草稿已创建。工单号：{order['work_order_no']}，状态：草稿（draft）。"
                    "本次仅写入合成演示库，不代表真实派单、受理或上门预约。"
                )
                outcome_status = "executed"
            elif approval.status == "rejected":
                text = "主管已拒绝该建单提案，未写入任何工单。"
                if approval.decision_comment:
                    text += f" 审批意见：{approval.decision_comment}"
                outcome_status = "rejected"
            elif approval.status == "failed":
                error_message = (execution or {}).get("error", {}).get("message", "未知执行错误")
                text = f"审批已通过，但服务端执行失败，未创建工单：{error_message}"
                outcome_status = "failed"
            else:
                text = "审批已批准，正在等待服务端完成执行。"
                outcome_status = approval.status

            approval_dict = serialize_approval(session, approval)
            now = models.utcnow()
            structured = {
                "kind": "approval_outcome",
                "approval_id": approval.id,
                "status": outcome_status,
                "summary": text,
                "work_order": (execution or {}).get("work_order") if outcome_status == "executed" else None,
                "approval": approval_dict,
                "run_id": run.id,
            }
            message = models.Message(
                id=models.new_id(),
                conversation_id=run.conversation_id,
                role="assistant",
                content=text,
                structured_payload=structured,
                run_id=run.id,
                created_at=now,
            )
            session.add(message)
            conversation = session.get(models.Conversation, run.conversation_id)
            if conversation is not None:
                context = dict(state.get("context") if state else (conversation.context_json or {}))
                context["pending_intent"] = None
                context["clarify_rounds"] = 0
                context["last_approval_id"] = approval.id
                conversation.context_json = context
                conversation.updated_at = now
            run.status = "completed"
            run.finished_at = now
            if run.started_at:
                run.latency_ms = max(0.0, round((now - run.started_at).total_seconds() * 1000, 2))
            totals = session.execute(
                select(
                    func.coalesce(func.sum(models.TraceSpan.input_tokens), 0),
                    func.coalesce(func.sum(models.TraceSpan.output_tokens), 0),
                    func.coalesce(func.sum(models.TraceSpan.cost_estimate), 0.0),
                ).where(models.TraceSpan.run_id == run.id)
            ).one()
            run.input_tokens, run.output_tokens, run.cost_estimate = int(totals[0]), int(totals[1]), float(totals[2])
            response = {
                "run_id": run.id,
                "status": "completed",
                "assistant_message": self._message_dict(message),
                "approval": approval_dict,
                "usage": {
                    "mode": "remote" if self.settings.llm_mode == "remote" else "local",
                    "model": self.settings.model_label,
                    "input_tokens": run.input_tokens,
                    "output_tokens": run.output_tokens,
                    "cost_estimate": run.cost_estimate,
                },
            }
            run.response_json = response
            session.commit()
            return response

    # -------------------------------------------------------------- public API
    def start_turn(
        self,
        *,
        run_id: str,
        conversation_id: str,
        user_id: str,
        user_role: str,
        message: str,
        context: dict[str, Any],
        recent_messages: list[dict[str, Any]],
    ) -> dict[str, Any]:
        config = {"configurable": {"thread_id": run_id}}
        state = self.graph.invoke(
            {
                "run_id": run_id,
                "conversation_id": conversation_id,
                "user_id": user_id,
                "user_role": user_role,
                "user_message": message,
                "context": context,
                "recent_messages": recent_messages,
            },
            config,
        )
        if state.get("pending_response"):
            return state["pending_response"]
        if state.get("final_response"):
            return state["final_response"]
        raise AIEngineError("MODEL_INVALID_OUTPUT", "工作流未产生可返回结果")

    def decide_approval(
        self,
        *,
        approval_id: str,
        decision: str,
        comment: str | None,
        supervisor_id: str,
        supervisor_role: str,
    ) -> dict[str, Any]:
        with self.lock:
            with self.SessionLocal() as session:
                approval = self.approvals.decide(
                    session,
                    approval_id=approval_id,
                    decision=decision,
                    comment=comment,
                    supervisor_id=supervisor_id,
                    supervisor_role=supervisor_role,
                )
                status = approval.status
                run_id = approval.run_id
                existing_outcome = None
                for msg in session.scalars(
                    select(models.Message).where(
                        models.Message.run_id == run_id,
                        models.Message.role == "assistant",
                    )
                ).all():
                    if (msg.structured_payload or {}).get("kind") == "approval_outcome":
                        existing_outcome = msg
                        break
                if existing_outcome is not None:
                    run = session.get(models.Run, run_id)
                    if run is not None and run.response_json:
                        return run.response_json

            if status in {"approved", "rejected", "executed", "failed"}:
                config = {"configurable": {"thread_id": run_id}}
                checkpoint_values: dict[str, Any] = {}
                try:
                    snapshot = self.graph.get_state(config)
                    checkpoint_values = dict(snapshot.values or {})
                except Exception:
                    checkpoint_values = {}
                if checkpoint_values.get("run_id") and status in {"approved", "rejected"}:
                    try:
                        state = self.graph.invoke(
                            Command(resume={"approval_id": approval_id, "kind": "human_decision"}),
                            config,
                        )
                        if state.get("final_response"):
                            return state["final_response"]
                    except Exception:
                        # If an in-memory checkpoint is unavailable or graph resume fails,
                        # DB approval + idempotency remain the source of truth.
                        pass
                return self._finalize_from_db(approval_id=approval_id, state=checkpoint_values or None)
            raise ServiceError("INTERNAL_ERROR", "审批状态异常", 500)

    @staticmethod
    def get_trace(session: Session, run: models.Run) -> dict[str, Any]:
        spans = session.scalars(
            select(models.TraceSpan).where(models.TraceSpan.run_id == run.id).order_by(models.TraceSpan.id)
        ).all()
        return {
            "run_id": run.id,
            "status": run.status,
            "intent": run.intent,
            "intent_label": INTENT_LABELS.get(run.intent or "", "未分类"),
            "latency_ms": run.latency_ms,
            "input_tokens": run.input_tokens,
            "output_tokens": run.output_tokens,
            "cost_estimate": run.cost_estimate,
            "started_at": iso(run.started_at),
            "finished_at": iso(run.finished_at),
            "spans": [
                {
                    "id": s.id,
                    "node_name": s.node_name,
                    "span_type": s.span_type,
                    "tool_name": s.tool_name,
                    "status": s.status,
                    "duration_ms": s.duration_ms,
                    "input_tokens": s.input_tokens,
                    "output_tokens": s.output_tokens,
                    "cost_estimate": s.cost_estimate,
                    "metadata": s.safe_metadata or {},
                    "created_at": iso(s.created_at),
                }
                for s in spans
            ],
        }
