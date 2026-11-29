from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.config import Settings, settings
from app.main import create_app
from tests.helpers import make_student


def test_healthz(client):
    response = client.get("/healthz")
    assert response.status_code == 200
    assert response.json() == {
        "status": "ok", "db": "ok", "interview_worker": "disabled"
    }


@pytest.mark.parametrize(("worker", "expected_status", "expected_worker"), [
    (None, 503, "unavailable"),
    (SimpleNamespace(is_running=lambda: False), 503, "unavailable"),
    (SimpleNamespace(is_running=lambda: True), 200, "running"),
])
def test_healthz_reports_required_worker(client, monkeypatch, worker, expected_status, expected_worker):
    monkeypatch.setattr(settings, "interview_worker_enabled", True)
    monkeypatch.setattr(client.app.state, "interview_worker", worker)
    response = client.get("/healthz")
    assert response.status_code == expected_status
    assert response.json() == {
        "status": "ok" if expected_status == 200 else "degraded",
        "db": "ok",
        "interview_worker": expected_worker,
    }


@pytest.mark.parametrize(("environment", "expected_status"), [("local", 200), ("production", 404)])
def test_docs_follow_application_environment(monkeypatch, environment, expected_status):
    monkeypatch.setattr(settings, "app_env", environment)
    with TestClient(create_app()) as client:
        for path in ("/docs", "/redoc", "/openapi.json"):
            assert client.get(path).status_code == expected_status


@pytest.mark.parametrize(("configured", "provided", "expected_status"), [
    (None, "presented", 404),
    ("", "presented", 404),
    (" ", " ", 404),
    ("fixture-health-token", None, 404),
    ("fixture-health-token", "wrong", 404),
    ("fixture-health-token", "fixture-health-token", 200),
])
@pytest.mark.parametrize("client_address", ["127.0.0.1", "192.0.2.10"])
def test_local_ai_health_requires_token(monkeypatch, configured, provided, expected_status, client_address):
    monkeypatch.setattr(settings, "local_ai_health_token", configured)
    monkeypatch.setattr(settings, "deepseek_base_url", "http://127.0.0.1:11434/v1")
    monkeypatch.setattr(settings, "speech_base_url", "http://127.0.0.1:8766/v1")
    monkeypatch.setattr(settings, "siliconflow_api_key", "fixture")
    monkeypatch.setattr("app.routers.health.getproxies", lambda: {})
    app = create_app()
    app.state.interview_worker = SimpleNamespace(is_running=lambda: True)
    app.state.resume_export_worker = object()

    async def client_app(scope, receive, send):
        await app(dict(scope, client=(client_address, 10000)), receive, send)

    headers = {"X-Forwarded-For": "127.0.0.1"}
    if provided is not None:
        headers["X-Local-AI-Health-Token"] = provided
    response = TestClient(client_app).get("/healthz/local-ai", headers=headers)
    assert response.status_code == expected_status
    if expected_status == 200:
        assert response.json()["service"] == "task1-local-ai"
    else:
        assert "llm_model" not in response.json()


def test_interview_maintenance_defaults(monkeypatch):
    for setting in ("APP_ENV", "LOCAL_AI_HEALTH_TOKEN", "INTERVIEW_RETENTION_DAYS", "INTERVIEW_MEDIA_MIN_FREE_MIB"):
        monkeypatch.delenv(setting, raising=False)
    default_settings = Settings(_env_file=None)
    assert default_settings.app_env == "local"
    assert default_settings.local_ai_health_token is None
    assert default_settings.interview_retention_days == 30
    assert default_settings.interview_media_min_free_mib == 512


def test_home_page(client):
    response = client.get("/")
    assert response.status_code == 200
    assert "AI 职业发展平台" in response.text
    assert 'href="/login">登录平台</a>' in response.text
    assert "语音面试" in response.text


def test_home_page_returns_signed_in_user_to_dashboard(client):
    make_student(client)

    response = client.get("/")
    assert 'href="/dashboard">进入我的工作台</a>' in response.text
    assert 'href="/register">注册账号</a>' not in response.text
