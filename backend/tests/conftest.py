from __future__ import annotations

import os
import shutil
import sys
import uuid
from datetime import date
from pathlib import Path

import pytest


os.environ["SERVICEPILOT_SKIP_DEFAULT_APP"] = "1"
BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from fastapi.testclient import TestClient  # noqa: E402

from app.config import ROOT_DIR, Settings  # noqa: E402
from app.main import create_app  # noqa: E402


TEST_DAY = date(2026, 12, 23)


@pytest.fixture
def tmp_path():
    """Workspace-local temp dirs avoid Windows ACL issues with pytest's 0700 mode."""

    runtime = ROOT_DIR / "test-runtime"
    runtime.mkdir(parents=True, exist_ok=True)
    path = runtime / f"case-{uuid.uuid4().hex[:10]}"
    path.mkdir()
    try:
        yield path
    finally:
        shutil.rmtree(path, ignore_errors=True)


def make_settings(tmp_path: Path, name: str = "servicepilot-test.db") -> Settings:
    db_path = (tmp_path / name).as_posix()
    return Settings(
        root_dir=ROOT_DIR,
        app_env="test",
        database_url=f"sqlite:///{db_path}",
        session_secret="test-secret-not-for-production",
        cookie_secure=False,
        llm_api_key=None,
        llm_model="",
        rate_limit_per_minute=1000,
    )


@pytest.fixture
def app(tmp_path: Path):
    settings = make_settings(tmp_path)
    application = create_app(settings, today_provider=lambda: TEST_DAY)
    yield application


@pytest.fixture
def client(app):
    with TestClient(app) as test_client:
        yield test_client


def login(client: TestClient, username: str, password: str = "Pilot-Demo-2027!") -> dict:
    response = client.post("/api/v1/auth/login", json={"username": username, "password": password})
    assert response.status_code == 200, response.text
    return response.json()["user"]


def logout(client: TestClient) -> None:
    response = client.post("/api/v1/auth/logout")
    assert response.status_code == 200


def new_conversation(client: TestClient) -> str:
    response = client.post("/api/v1/conversations", json={})
    assert response.status_code == 200, response.text
    return response.json()["conversation"]["id"]


def turn(client: TestClient, conversation_id: str, message: str, client_turn_id: str | None = None) -> dict:
    body = {"message": message}
    if client_turn_id:
        body["client_turn_id"] = client_turn_id
    response = client.post(f"/api/v1/conversations/{conversation_id}/turns", json=body)
    assert response.status_code == 200, response.text
    return response.json()
