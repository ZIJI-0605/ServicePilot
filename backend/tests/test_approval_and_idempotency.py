from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

from fastapi.testclient import TestClient

from app import models
from app.main import create_app
from conftest import login, logout, make_settings, new_conversation, turn


WRITE_MESSAGE = "DEMO-CAM-0001 升级后一直离线，红灯快闪，请帮我创建维修工单。"


def _create_pending(client: TestClient) -> tuple[str, str]:
    login(client, "agent1")
    cid = new_conversation(client)
    data = turn(client, cid, WRITE_MESSAGE)
    assert data["status"] == "awaiting_approval"
    assert data["approval"]["status"] == "pending"
    return cid, data["approval"]["id"]


def test_proposal_does_not_write_before_approval(client, app):
    cid, approval_id = _create_pending(client)
    payload = turn  # keep helper import obvious
    with app.state.ctx.SessionLocal() as session:
        assert session.query(models.WorkOrder).count() == 24
        approval = session.get(models.ApprovalRequest, approval_id)
        assert approval.status == "pending"
        assert approval.args["device_serial"] == "DEMO-CAM-0001"
        assert approval.args["store_code"] == "STORE-HZ-01"
        assert approval.args["priority"] == "high"
        assert approval.args_hash == app.state.ctx.approvals.args_hash(approval.args)
        # Approval snapshot keeps the exact evidence shown to the reviewer.
        assert approval.evidence_snapshot
        assert all(e["doc_id"] for e in approval.evidence_snapshot)


def test_supervisor_approval_creates_exactly_one_draft_and_is_audited(client, app):
    cid, approval_id = _create_pending(client)
    logout(client)
    login(client, "supervisor1")
    response = client.post(
        f"/api/v1/approvals/{approval_id}/decision",
        json={"decision": "approve", "comment": "信息已核对，同意创建草稿"},
    )
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["approval"]["status"] == "executed"
    outcome = data["assistant_message"]["structured_payload"]
    assert outcome["kind"] == "approval_outcome" and outcome["status"] == "executed"
    order = outcome["work_order"]
    assert order["status"] == "draft"
    assert order["work_order_no"].startswith("WO-DEMO-")
    assert order["device_serial"] == "DEMO-CAM-0001"
    assert "不代表真实派单" in data["assistant_message"]["content"]
    with app.state.ctx.SessionLocal() as session:
        assert session.query(models.WorkOrder).count() == 25
        created = session.query(models.WorkOrder).filter_by(source="servicepilot_demo").one()
        assert created.status == "draft"
        assert created.idempotency_key == f"approval:{approval_id}"
        actions = [a.action for a in session.query(models.AuditLog).all()]
        assert "approval.created" in actions
        assert "approval.approved" in actions
        assert "work_order.created_draft" in actions
        assert "approval.executed" in actions
        assert session.get(models.ApprovalRequest, approval_id).decided_by is not None


def test_repeated_approval_returns_same_order_without_duplicate(client, app):
    _, approval_id = _create_pending(client)
    logout(client)
    login(client, "supervisor1")
    first = client.post(f"/api/v1/approvals/{approval_id}/decision", json={"decision": "approve"})
    second = client.post(f"/api/v1/approvals/{approval_id}/decision", json={"decision": "approve"})
    assert first.status_code == 200 and second.status_code == 200
    assert first.json()["assistant_message"]["id"] == second.json()["assistant_message"]["id"]
    assert first.json()["approval"]["result"]["work_order"]["id"] == second.json()["approval"]["result"]["work_order"]["id"]
    with app.state.ctx.SessionLocal() as session:
        assert session.query(models.WorkOrder).count() == 25
        assert session.query(models.WorkOrder).filter_by(source="servicepilot_demo").count() == 1
    # Rejection after execution is not allowed and does not change the committed result.
    conflict = client.post(f"/api/v1/approvals/{approval_id}/decision", json={"decision": "reject"})
    assert conflict.status_code == 409


def test_concurrent_approve_still_creates_one_order(tmp_path):
    settings = make_settings(tmp_path, "concurrent.db")
    fresh = create_app(settings)
    with TestClient(fresh) as client:
        _, approval_id = _create_pending(client)
        logout(client)
        login(client, "supervisor1")
        cookie = client.cookies.get("sp_session")

        def call(_: int):
            local = TestClient(fresh, cookies={"sp_session": cookie})
            return local.post(f"/api/v1/approvals/{approval_id}/decision", json={"decision": "approve"})

        with ThreadPoolExecutor(max_workers=5) as pool:
            responses = list(pool.map(call, range(5)))
        assert all(r.status_code == 200 for r in responses), [r.text for r in responses]
        orders = {r.json()["approval"]["result"]["work_order"]["id"] for r in responses}
        assert len(orders) == 1
        with fresh.state.ctx.SessionLocal() as session:
            assert session.query(models.WorkOrder).count() == 25
            assert session.query(models.ApprovalRequest).filter_by(id=approval_id).one().status == "executed"


def test_rejection_writes_nothing_and_is_final(client, app):
    cid, approval_id = _create_pending(client)
    logout(client)
    login(client, "supervisor1")
    response = client.post(
        f"/api/v1/approvals/{approval_id}/decision",
        json={"decision": "reject", "comment": "故障现象描述不足，请补充后重新提交"},
    )
    assert response.status_code == 200
    data = response.json()
    assert data["approval"]["status"] == "rejected"
    assert data["assistant_message"]["structured_payload"]["work_order"] is None
    assert "未写入" in data["assistant_message"]["content"]
    with app.state.ctx.SessionLocal() as session:
        assert session.query(models.WorkOrder).count() == 24
        approval = session.get(models.ApprovalRequest, approval_id)
        assert approval.status == "rejected"
        assert approval.executed_at is None
    conflict = client.post(f"/api/v1/approvals/{approval_id}/decision", json={"decision": "approve"})
    assert conflict.status_code == 409


def test_approval_survives_process_restart(tmp_path):
    settings = make_settings(tmp_path, "restart.db")
    first_app = create_app(settings)
    with TestClient(first_app) as first_client:
        cid, approval_id = _create_pending(first_client)
    # A new app object has a new empty in-memory LangGraph checkpointer. The approval
    # must still complete from the authoritative SQLite record and idempotency key.
    second_app = create_app(settings)
    with TestClient(second_app) as second_client:
        login(second_client, "supervisor1")
        pending = second_client.get("/api/v1/approvals").json()
        assert pending["pending_count"] == 1
        assert pending["approvals"][0]["id"] == approval_id
        response = second_client.post(f"/api/v1/approvals/{approval_id}/decision", json={"decision": "approve"})
        assert response.status_code == 200, response.text
        assert response.json()["approval"]["status"] == "executed"
        with second_app.state.ctx.SessionLocal() as session:
            assert session.query(models.WorkOrder).count() == 25
    # The agent's conversation shows both the original proposal and the final outcome.
    third_app = create_app(settings)
    with TestClient(third_app) as agent_client:
        login(agent_client, "agent1")
        detail = agent_client.get(f"/api/v1/conversations/{cid}").json()
        kinds = [m["structured_payload"]["kind"] for m in detail["messages"] if m.get("structured_payload")]
        assert kinds == ["answer", "approval_outcome"]
        assert detail["approvals"][0]["status"] == "executed"


def test_direct_agent_cannot_create_work_order_and_missing_info_does_not_propose(client, app):
    login(client, "agent1")
    cid = new_conversation(client)
    data = turn(client, cid, "帮我创建一个维修工单。")
    payload = data["assistant_message"]["structured_payload"]
    assert data["approval"] is None
    assert not payload["findings"]
    assert "序列号" in payload["summary"] or "故障现象" in payload["summary"]
    with app.state.ctx.SessionLocal() as session:
        assert session.query(models.ApprovalRequest).count() == 0
        assert session.query(models.WorkOrder).count() == 24


def test_unknown_serial_blocks_proposal(client, app):
    login(client, "agent1")
    cid = new_conversation(client)
    data = turn(client, cid, "DEMO-CAM-9999 升级后离线，红灯快闪，请帮我创建维修工单。")
    assert data["approval"] is None
    payload = data["assistant_message"]["structured_payload"]
    assert any(f["status"] == "error" for f in payload["business_facts"])
    assert "不能生成建单提案" in payload["summary"]
    with app.state.ctx.SessionLocal() as session:
        assert session.query(models.ApprovalRequest).count() == 0


def test_approval_inbox_for_supervisor_and_tamper_attempt_uses_stored_args(client, app):
    cid, approval_id = _create_pending(client)
    logout(client)
    login(client, "supervisor1")
    inbox = client.get("/api/v1/approvals").json()
    assert inbox["pending_count"] == 1
    card = inbox["approvals"][0]
    assert card["id"] == approval_id and card["status"] == "pending"
    assert card["requested_by_name"] == "林晓岚"
    assert card["evidence"][0]["content"]
    original_hash = card["args_hash"]
    # Client can only send decision+comment; extra attempted overrides are ignored by schema.
    response = client.post(
        f"/api/v1/approvals/{approval_id}/decision",
        json={
            "decision": "approve",
            "comment": "ok",
            "args": {"device_serial": "DEMO-NVR-0001", "priority": "normal"},
            "args_hash": "forged",
            "status": "executed",
        },
    )
    assert response.status_code == 200
    with app.state.ctx.SessionLocal() as session:
        approval = session.get(models.ApprovalRequest, approval_id)
        assert approval.args["device_serial"] == "DEMO-CAM-0001"
        assert approval.args_hash == original_hash
        order = session.query(models.WorkOrder).filter_by(source="servicepilot_demo").one()
        assert order.device_serial == "DEMO-CAM-0001"
