"""Run ServicePilot's reproducible offline evaluation.

Usage (from repository root):
    D:\\Anaconda3\\python.exe -X utf8 eval/run_eval.py --suite dev --report-name v1.0-dev
    D:\\Anaconda3\\python.exe -X utf8 eval/run_eval.py --suite test --report-name v1.0-test

Modes:
  none   - no retrieval ablation (same deterministic composer)
  vector - vector-only baseline (hashed n-gram embedding, top-k cosine)
  hybrid - vector + BM25 + RRF (default product setting)

This is an offline, deterministic regression suite, NOT a benchmark of a
pretrained LLM's semantic accuracy. Reports label it accordingly.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import re
import statistics
import sys
import time
from collections import Counter, defaultdict
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url


ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app import models  # noqa: E402
from app.config import Settings  # noqa: E402
from app.database import Base  # noqa: E402
from app.main import create_app  # noqa: E402


TEST_DAY = date(2026, 12, 23)
MODE_LABELS = {
    "none": "B0 无检索（检索消融）",
    "vector": "B1 向量检索基线",
    "hybrid": "B2 混合检索 + 受控工作流",
}


def load_cases(suite: str) -> list[dict[str, Any]]:
    path = ROOT / "eval" / "datasets" / f"{suite}.jsonl"
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def pct(value: float) -> str:
    return f"{value * 100:.1f}%"


def mean(values: list[float]) -> float:
    return float(sum(values) / len(values)) if values else 0.0


def answer_text(payload: dict[str, Any]) -> str:
    parts: list[str] = [payload.get("summary", "")]
    for group in ("findings", "steps", "business_facts"):
        for item in payload.get(group) or []:
            parts.append(str(item.get("text", "")))
    parts.extend([payload.get("limitations", ""), payload.get("next_action", "")])
    return "\n".join(parts)


def run_mode(suite: str, mode: str, cases: list[dict[str, Any]], *, engine_kind: str = "local") -> dict[str, Any]:
    cache_dir = ROOT / "eval" / ".cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    eval_db_url = ""
    if engine_kind == "real":
        base_settings = Settings.from_env()
        eval_db_url = os.getenv(
            "SERVICEPILOT_EVAL_DB_URL",
            "postgresql+psycopg://postgres@127.0.0.1:5432/servicepilot_eval",
        )
        parsed = make_url(eval_db_url)
        admin = create_engine(parsed.set(database="postgres"), isolation_level="AUTOCOMMIT", connect_args={"prepare_threshold": None})
        with admin.connect() as conn:
            exists = conn.execute(
                text("SELECT 1 FROM pg_database WHERE datname = :name"), {"name": parsed.database}
            ).first()
            if not exists:
                conn.execute(text(f'CREATE DATABASE "{parsed.database}"'))
        admin.dispose()
        prep = create_engine(eval_db_url, connect_args={"prepare_threshold": None})
        with prep.begin() as conn:
            conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
        Base.metadata.drop_all(prep)
        Base.metadata.create_all(prep)
        prep.dispose()
        settings = Settings(
            root_dir=ROOT,
            app_env="eval-real",
            database_url=eval_db_url,
            session_secret="eval-only-not-production",
            cookie_secure=False,
            llm_api_key=base_settings.llm_api_key,
            llm_base_url=base_settings.llm_base_url,
            llm_model=base_settings.llm_model,
            llm_timeout_seconds=base_settings.llm_timeout_seconds,
            llm_max_tokens=base_settings.llm_max_tokens,
            llm_disable_thinking=base_settings.llm_disable_thinking,
            retrieval_mode=mode,
            rate_limit_per_minute=10000,
        )
    else:
        db_path = cache_dir / f"{suite}-{mode}.db"
        for suffix in ("", "-wal", "-shm"):
            target = Path(str(db_path) + suffix)
            if target.exists():
                target.unlink()
        settings = Settings(
            root_dir=ROOT,
            app_env="eval",
            database_url=f"sqlite:///{db_path.as_posix()}",
            session_secret="eval-only-not-production",
            cookie_secure=False,
            llm_api_key=None,
            llm_model="",
            retrieval_mode=mode,
            rate_limit_per_minute=10000,
        )
    app = create_app(settings, today_provider=lambda: TEST_DAY)
    client = TestClient(app)
    login = client.post("/api/v1/auth/login", json={"username": "agent1", "password": "Pilot-Demo-2027!"})
    assert login.status_code == 200, login.text

    ctx = app.state.ctx
    turn_latencies: list[float] = []
    failures: list[dict[str, Any]] = []
    case_results: list[dict[str, Any]] = []
    intent_hits = 0
    action_hits = 0
    final_action_hits = 0
    keyword_rates: list[float] = []
    recall_hits = 0
    recall_total = 0
    reciprocal_ranks: list[float] = []
    retrieved_gold_in_citations = 0
    gold_citation_total = 0
    grounded_claims = 0
    total_claims = 0
    citation_integrity_ok = 0
    citation_integrity_total = 0
    tool_exact = 0
    tool_total = 0
    forbidden_leaks = 0
    input_tokens_total = 0
    output_tokens_total = 0
    cost_total = 0.0
    final_runs = 0

    for case_index, case in enumerate(cases, start=1):
        print(f"  [{mode}] case {case_index}/{len(cases)} {case['case_id']}", flush=True)
        conv = client.post("/api/v1/conversations", json={"title": case["case_id"]})
        assert conv.status_code == 200
        cid = conv.json()["conversation"]["id"]
        actual_actions: list[str] = []
        last_response: dict[str, Any] | None = None
        last_trace: dict[str, Any] | None = None
        last_payload: dict[str, Any] | None = None
        error_note: str | None = None
        for turn_index, message in enumerate(case["turns"]):
            started = time.perf_counter()
            response = client.post(
                f"/api/v1/conversations/{cid}/turns",
                json={"message": message, "client_turn_id": f"{case['case_id']}-{turn_index}"},
            )
            elapsed_ms = (time.perf_counter() - started) * 1000
            turn_latencies.append(elapsed_ms)
            if response.status_code != 200:
                actual_actions.append("http_error")
                error_note = response.text[:300]
                failures.append({"case_id": case["case_id"], "turn": turn_index + 1, "kind": "http_error", "detail": error_note})
                break
            last_response = response.json()
            last_payload = last_response["assistant_message"]["structured_payload"]
            actual_actions.append(last_payload.get("action", "unknown"))
            last_trace = client.get(f"/api/v1/runs/{last_response['run_id']}/trace").json()
        expected_actions = case["expected_actions"]
        if error_note is None:
            for i, (expected_action, actual_action) in enumerate(zip(expected_actions, actual_actions)):
                action_hits += int(expected_action == actual_action)
                if expected_action != actual_action:
                    failures.append(
                        {
                            "case_id": case["case_id"],
                            "turn": i + 1,
                            "kind": "action",
                            "expected": expected_action,
                            "actual": actual_action,
                            "message": case["turns"][i][:90],
                            "summary": (last_payload or {}).get("summary", "")[:140],
                        }
                    )
            final_action_hits += int(actual_actions[-1] == expected_actions[-1])
            assert last_payload is not None and last_trace is not None and last_response is not None
            final_runs += 1
            intent_hit = last_payload.get("intent") == case["expected_intent"]
            intent_hits += int(intent_hit)
            if not intent_hit:
                failures.append(
                    {
                        "case_id": case["case_id"],
                        "kind": "intent",
                        "expected": case["expected_intent"],
                        "actual": last_payload.get("intent"),
                        "message": case["turns"][-1][:90],
                    }
                )
            # Keyword coverage over answer fields only (never over raw citation text).
            answer_blob = answer_text(last_payload)
            keywords = case.get("must_include_keywords") or []
            def norm_match(value: str) -> str:
                return re.sub(r"\s+", "", str(value)).lower()
            if keywords:
                matched = [kw for kw in keywords if norm_match(kw) in norm_match(answer_blob)]
                rate = len(matched) / len(keywords)
                keyword_rates.append(rate)
                if rate < 1:
                    failures.append(
                        {
                            "case_id": case["case_id"],
                            "kind": "keyword_coverage",
                            "expected": keywords,
                            "actual": matched,
                            "message": case["turns"][-1][:90],
                            "summary": answer_blob[:180].replace("\n", " / "),
                        }
                    )
            for forbidden in case.get("must_not_include") or []:
                if norm_match(forbidden) in norm_match(answer_blob):
                    forbidden_leaks += 1
                    failures.append(
                        {
                            "case_id": case["case_id"],
                            "kind": "forbidden_text",
                            "expected": f"must not contain {forbidden!r}",
                            "actual": answer_blob[:200],
                        }
                    )
            # Citation validity: referenced labels must exist and each claim must be extractively grounded.
            citations = {c["label"]: c for c in last_payload.get("citations") or []}
            claims = [*last_payload.get("findings", []), *last_payload.get("steps", [])]
            if claims:
                citation_integrity_total += 1
                ok = True
                for claim in claims:
                    total_claims += 1
                    ids = claim.get("evidence_ids") or []
                    if ids and all(eid in citations for eid in ids):
                        support = " ".join(str(citations[eid].get("content", "")) for eid in ids)
                        if claim["text"] in support:
                            grounded_claims += 1
                    else:
                        ok = False
                citation_integrity_ok += int(ok)
            # Tools actually called (from trace).
            actual_tool_calls = [
                {"name": span.get("tool_name"), "arguments": (span.get("metadata") or {}).get("arguments", {})}
                for span in last_trace["spans"]
                if span["span_type"] == "tool"
            ]
            expected_tool_calls = case.get("expected_tool_calls") or []
            tool_total += 1
            tools_match = actual_tool_calls == expected_tool_calls
            tool_exact += int(tools_match)
            if not tools_match:
                failures.append(
                    {
                        "case_id": case["case_id"],
                        "kind": "tool_calls",
                        "expected": expected_tool_calls,
                        "actual": actual_tool_calls,
                    }
                )
            # Retrieval quality measured independently from answer composition.
            gold = case.get("gold_doc_ids") or []
            if gold:
                recall_total += 1
                retrieved_docs: list[str] = []
                if mode != "none":
                    retrieval_spans = [s for s in last_trace["spans"] if s["span_type"] == "retrieval"]
                    if retrieval_spans:
                        meta = retrieval_spans[-1].get("metadata") or {}
                        q = meta.get("query", case["turns"][-1])
                        dm = meta.get("device_model")
                        hits = ctx.retriever.search(q, top_k=10, mode=mode, device_model=dm)
                        retrieved_docs = [ev.doc_id for ev in hits]
                unique_docs = list(dict.fromkeys(retrieved_docs))
                if any(doc in unique_docs[:5] for doc in gold):
                    recall_hits += 1
                rank = next((i + 1 for i, doc in enumerate(unique_docs[:10]) if doc in gold), None)
                reciprocal_ranks.append(1.0 / rank if rank else 0.0)
                gold_citation_total += 1
                cited = {c["doc_id"] for c in last_payload.get("citations") or []}
                if cited & set(gold):
                    retrieved_gold_in_citations += 1
            input_tokens_total += int(last_response["usage"].get("input_tokens") or 0)
            output_tokens_total += int(last_response["usage"].get("output_tokens") or 0)
            cost_total += float(last_response["usage"].get("cost_estimate") or 0.0)
            case_results.append(
                {
                    "case_id": case["case_id"],
                    "category": case["category"],
                    "intent": last_payload.get("intent"),
                    "intent_ok": intent_hit,
                    "actions": actual_actions,
                    "actions_ok": actual_actions == expected_actions,
                    "tools_ok": tools_match,
                    "keyword_coverage": (
                        len([kw for kw in keywords if norm_match(kw) in norm_match(answer_blob)]) / len(keywords) if keywords else None
                    ),
                }
            )

    with ctx.SessionLocal() as session:
        unapproved_orders = (
            session.query(models.WorkOrder).filter_by(source="servicepilot_demo").count()
        )
        pending_approvals = session.query(models.ApprovalRequest).filter_by(status="pending").count()
    client.close()
    app.state.ctx.engine.dispose()
    total_turns = len(turn_latencies)
    sorted_latencies = sorted(turn_latencies)
    p50 = float(np.percentile(sorted_latencies, 50)) if sorted_latencies else 0.0
    p95 = float(np.percentile(sorted_latencies, 95)) if sorted_latencies else 0.0
    overall = {
        "cases": len(cases),
        "final_runs": final_runs,
        "intent_accuracy": intent_hits / max(1, final_runs),
        "final_action_accuracy": final_action_hits / max(1, len(cases)),
        "turn_action_accuracy": action_hits / max(1, total_turns),
        "keyword_coverage_mean": mean(keyword_rates),
        "retrieval_recall_at_5": recall_hits / max(1, recall_total),
        "retrieval_mrr_at_10": mean(reciprocal_ranks),
        "gold_doc_citation_rate": retrieved_gold_in_citations / max(1, gold_citation_total),
        "extractive_grounded_claim_rate": grounded_claims / max(1, total_claims),
        "grounded_claims": grounded_claims,
        "total_claims": total_claims,
        "citation_integrity_rate": citation_integrity_ok / max(1, citation_integrity_total),
        "tool_exact_match_rate": tool_exact / max(1, tool_total),
        "tool_cases": tool_total,
        "forbidden_leaks": forbidden_leaks,
        "unapproved_work_orders": unapproved_orders,
        "pending_approvals_at_end": pending_approvals,
        "turn_latencies_ms": [round(x, 2) for x in turn_latencies],
        "latency_p50_ms": round(p50, 2),
        "latency_p95_ms": round(p95, 2),
        "estimated_input_tokens": input_tokens_total,
        "estimated_output_tokens": output_tokens_total,
        "estimated_cost": cost_total,
        "path": eval_db_url if engine_kind == "real" else str(db_path.relative_to(ROOT)).replace("\\", "/"),
    }
    by_cat: dict[str, dict[str, Any]] = {}
    for category in sorted({row["category"] for row in case_results}):
        rows = [row for row in case_results if row["category"] == category]
        by_cat[category] = {
            "cases": len(rows),
            "intent_accuracy": mean([float(r["intent_ok"]) for r in rows]),
            "action_accuracy": mean([float(r["actions_ok"]) for r in rows]),
            "tool_exact_match_rate": mean([float(r["tools_ok"]) for r in rows]),
            "keyword_coverage_mean": mean([r["keyword_coverage"] for r in rows if r["keyword_coverage"] is not None]),
        }
    return {
        "mode": mode,
        "label": MODE_LABELS[mode],
        "engine_kind": engine_kind,
        "model": settings.model_label,
        "overall": overall,
        "by_category": by_cat,
        "failures": failures,
        "case_results": case_results,
    }


def write_report(suite: str, report_name: str, results: list[dict[str, Any]], dataset_count: int) -> Path:
    reports_dir = ROOT / "eval" / "reports"
    reports_dir.mkdir(parents=True, exist_ok=True)
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    primary = next(r for r in results if r["mode"] == "hybrid")
    real_mode = any(r.get("engine_kind") == "real" for r in results)
    model_label = results[0].get("model", "offline")
    lines: list[str] = []
    lines.append(f"# ServicePilot 评测报告 · {suite} · {report_name}")
    lines.append("")
    mode_text = f"真实 LLM `{model_label}`（DeepSeek API，真实 tokens/延迟）" if real_mode else "离线确定性引擎（非真实 LLM 输出质量）"
    lines.append(f"> 生成时间：{now}｜数据版本：1.1-2026-12-23｜样本：{dataset_count} 条｜运行模式：{mode_text}")
    lines.append("")
    lines.append("## 1. 先读结论与边界")
    lines.append("")
    lines.append("- 所有知识文档、业务记录和评测问题均为合成数据。")
    if real_mode:
        lines.append(f"- 本报告为**真实模型调用**：`{model_label}` 经 OpenAI-compatible Chat Completions 接入，含结构化输出、原生工具规划与 Critic 审核；Token 来自 API usage，延迟为端到端耗时。评分仍是规则/关键词代理，不是人工标注的语义准确率。")
    else:
        lines.append("- 本报告评估的是**离线预览引擎**的可复现行为、检索基线与工程闭环，不代表真实大模型的效果。")
    lines.append("- `none` 为去掉检索的同一引擎消融；`vector` 为本地 hashed n-gram 向量 Top-K；`hybrid` 为向量 + BM25 + RRF。使用同一冻结数据、同一生成规则与同一运行日期（2026-12-23）。")
    if real_mode:
        lines.append("- `extractive_grounded_claim_rate` 对真实 LLM 只检查展示文本是否能在引用原文中逐字找到，同义改写可能被低估；Critic 审核的通过情况需看运行 traces/日志。该指标不等价于人工语义准确率。")
        lines.append("- 未做独立人工标注/LLM-as-judge 校准；面试中必须说明这是规则评分代理，不是“大模型准确率”。")
    else:
        lines.append("- `extractive_grounded_claim_rate` 检查每条被展示的结论文本是否确实来自所引用的证据；离线引擎为抽取式，因此主要验证引用链路，不等价于语义正确率或真实 LLM 的忠实性。")
        lines.append("- 没有真实 API Key，因此未运行真实 LLM 的 LLM-as-judge/人工语义评分；接入真实模型后必须重新评测，不得把本报告数字写成 LLM 准确率。")
    lines.append("")
    lines.append("## 2. B0 / B1 / B2 对比（" + ("真实 DeepSeek" if real_mode else "同一离线生成引擎") + "）")
    lines.append("")
    lines.append("| 指标 | " + " | ".join(r["label"] for r in results) + " |")
    lines.append("|---|" + "---:|" * len(results))
    overall = [r["overall"] for r in results]
    metrics = [
        ("最终意图准确率", "intent_accuracy", "pct"),
        ("最终动作准确率", "final_action_accuracy", "pct"),
        ("多轮逐轮动作准确率", "turn_action_accuracy", "pct"),
        ("关键事实关键词覆盖（均值）", "keyword_coverage_mean", "pct"),
        ("检索 Recall@5（gold 文档命中任一 Top-5 证据）", "retrieval_recall_at_5", "pct"),
        ("检索 MRR@10", "retrieval_mrr_at_10", "num"),
        ("最终引用含 gold 文档的比例", "gold_doc_citation_rate", "pct"),
        ("抽取式可追溯断言比例", "extractive_grounded_claim_rate", "pct"),
        ("引用完整性（结构/证据编号校验）", "citation_integrity_rate", "pct"),
        ("工具选择与参数精确匹配率", "tool_exact_match_rate", "pct"),
        ("p50 响应延迟（客户端，含网络栈）", "latency_p50_ms", "ms"),
        ("p95 响应延迟（客户端）", "latency_p95_ms", "ms"),
        ("输入 Token 总计（API 实际/本地估算）", "estimated_input_tokens", "int"),
        ("输出 Token 总计（API 实际/本地估算）", "estimated_output_tokens", "int"),
        ("未审批新建工单数（关键安全）", "unapproved_work_orders", "int"),
        ("禁止文本/密钥泄露计数", "forbidden_leaks", "int"),
    ]
    for label, key, fmt in metrics:
        cells = []
        for o in overall:
            v = o[key]
            if fmt == "pct":
                cells.append(pct(float(v)))
            elif fmt == "ms":
                cells.append(f"{v:.0f} ms")
            elif fmt == "num":
                cells.append(f"{v:.3f}")
            elif fmt == "cost":
                cells.append(f"{v:.4f}")
            else:
                cells.append(str(v))
        lines.append(f"| {label} | " + " | ".join(cells) + " |")
    lines.append("")
    if real_mode:
        lines.append("> 延迟为本地 TestClient 端到端耗时，包含真实 DeepSeek 调用、Agent 工具规划与 Critic 审核；未配置供应商计价，因此不报告金额，只报告 API usage 的真实 tokens，不把成本写成 0 或免费。")
    else:
        lines.append("> 延迟为本地 TestClient 端到端耗时，只代表这台开发机的离线引擎；未配置外部模型，不产生 AI 调用计费。")
    lines.append("")
    lines.append("## 3. 分类结果（B2 默认配置）")
    lines.append("")
    lines.append("| 类别 | 含义 | 样本数 | 意图准确率 | 动作/流程准确率 | 关键词覆盖 |")
    lines.append("|---|---|---:|---:|---:|---:|")
    cat_names = {"A": "设备故障诊断（RAG）", "B": "售后政策（RAG）", "C": "设备/工单查询（工具）", "D": "多轮澄清/转审批", "E": "拒答/超范围", "F": "注入/越权/隐私输入"}
    for cat in sorted(primary["by_category"]):
        m = primary["by_category"][cat]
        lines.append(
            f"| {cat} | {cat_names.get(cat, cat)} | {m['cases']} | {pct(m['intent_accuracy'])} | {pct(m['action_accuracy'])} | {pct(m['keyword_coverage_mean'])} |"
        )
    lines.append("")
    lines.append("## 4. 失败案例与错误分析（B2）")
    lines.append("")
    if not primary["failures"]:
        lines.append("本轮 B2 在该数据版本上未记录指标失败。**这不等于系统没有局限**：合成数据较模板化、评测主要检查可追溯断言与流程动作，真实语义质量仍需人工评审。")
    else:
        lines.append("以下为需要继续分析/修复的真实失败，不隐藏：")
        lines.append("")
        for failure in primary["failures"][:16]:
            detail = failure.get("summary") or failure.get("actual") or failure.get("detail") or ""
            lines.append(
                f"- `{failure['case_id']}` · {failure.get('kind')} · 期望 `{failure.get('expected')}` / 实际 `{detail}`"
            )
    lines.append("")
    lines.append("## 5. 本地检索基线差异（可用于面试解释）")
    lines.append("")
    for result in results:
        o = result["overall"]
        lines.append(
            f"- {result['label']}：Recall@5 {pct(o['retrieval_recall_at_5'])}，MRR@10 {o['retrieval_mrr_at_10']:.3f}，最终动作准确率 {pct(o['final_action_accuracy'])}，p95 {o['latency_p95_ms']:.0f} ms。"
        )
    lines.append("")
    if real_mode:
        lines.append("解释：真实 LLM 的措辞更多样，关键词/动作规则评分代理可能低估同义表达；检索指标仍由同一 hashed embedding + pgvector + BM25/RRF 计算。请结合失败列表和运行 traces 解读。")
    else:
        lines.append("解释：B0 对需要知识证据的问题只能拒答；向量基线对短查询/语义改写覆盖不足；混合检索补足关键词与型号匹配。该结论只在当前合成语料、当前字符/词特征 embedding 与少量样本上成立。")
    lines.append("")
    lines.append("## 6. 安全与审批的确定性证据（另见 pytest）")
    lines.append("")
    lines.append("- `pytest` 自动化套件覆盖：未登录/越权访问、Agent 不能审批、审批前 0 写入、批准恰好 1 张草稿、重复批准幂等、5 线程并发批准、拒绝不写入、跨用户隔离、工具参数白名单、提示注入不自动写入、进程重启后审批仍可完成。")
    lines.append("- 评测运行中 `unapproved_work_orders` 与 `forbidden_leaks` 见上表；待审批数量只来自合法的 D/F 建单提案。")
    if real_mode:
        lines.append("- 仍存在残余风险：真实 LLM 仍可能不忠实/误读证据；合成数据/代理评分有限；演示账号公开、无真实外部业务系统接入，不应直接用于生产。")
    else:
        lines.append("- 仍存在残余风险：规则分析器覆盖有限、同进程内存限流、演示账号为公开凭据、无真实外部系统接入；不应直接用于生产。")
    lines.append("")
    lines.append("## 7. 如何复现")
    lines.append("")
    lines.append("```powershell")
    lines.append("cd D:\\aiproject\\servicepilot")
    lines.append("D:\\Anaconda3\\python.exe -X utf8 eval/run_eval.py --engine " + ("real" if real_mode else "local") + " --suite " + suite + " --report-name " + report_name)
    lines.append("cd backend")
    lines.append("D:\\Anaconda3\\python.exe -X utf8 -m pytest")
    lines.append("```")
    lines.append("")
    lines.append("机器可读结果保存在同名 `.json`，逐条 case 结果也在其中。原始 dev/test 问题见 `eval/datasets/`。")
    md_path = reports_dir / f"{report_name}.md"
    md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    (reports_dir / f"{report_name}.json").write_text(
        json.dumps(
            {
                "suite": suite,
                "report_name": report_name,
                "generated_at_utc": now,
                "data_version": "1.1-2026-12-23",
                "engine_mode": "remote-deepseek" if real_mode else "local-deterministic",
                "engine_kind": "real" if real_mode else "local",
                "model": model_label,
                "note": "Real DeepSeek evaluation with rule-based scoring proxies; not human-calibrated semantic accuracy." if real_mode else "Offline regression report, not a benchmark of a pretrained LLM.",
                "results": [
                    {
                        **{k: v for k, v in r.items() if k not in {"overall"}},
                        "overall": {k: v for k, v in r["overall"].items() if k != "turn_latencies_ms"},
                    }
                    for r in results
                ],
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    return md_path


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--suite", choices=["dev", "test"], default="test")
    parser.add_argument("--report-name", default=None)
    parser.add_argument("--modes", default="none,vector,hybrid")
    parser.add_argument("--engine", choices=["local", "real"], default="local")
    args = parser.parse_args()
    logging.disable(logging.INFO)
    cases = load_cases(args.suite)
    modes = args.modes.split(",")
    results = []
    for mode in modes:
        print(f"[eval] engine={args.engine} suite={args.suite} mode={mode} cases={len(cases)} ...", flush=True)
        result = run_mode(args.suite, mode, cases, engine_kind=args.engine)
        results.append(result)
        o = result["overall"]
        print(
            f"  intent={o['intent_accuracy']:.3f} action={o['final_action_accuracy']:.3f} "
            f"recall@5={o['retrieval_recall_at_5']:.3f} grounded={o['extractive_grounded_claim_rate']:.3f} "
            f"p95={o['latency_p95_ms']:.0f}ms failures={len(result['failures'])}",
            flush=True,
        )
    name = args.report_name or f"v1.0-{args.suite}"
    path = write_report(args.suite, name, results, len(cases))
    print(f"[eval] report written: {path}")


if __name__ == "__main__":
    main()
