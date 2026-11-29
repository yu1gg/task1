from secrets import token_urlsafe

import pytest
from fastapi.testclient import TestClient

from app.config import Settings, settings
from app.main import create_app
from tests.helpers import make_student


@pytest.mark.parametrize("secret", [None, "", " " * 32, "a" * 31,
                                    "dev-only-change-me", "change-me-to-a-long-random-string"])
def test_app_rejects_missing_or_unsafe_secret(monkeypatch, secret):
    monkeypatch.setattr(settings, "session_secret", secret)
    with pytest.raises(RuntimeError, match="SESSION_SECRET") as error:
        create_app()
    if secret and secret.strip():
        assert secret not in str(error.value)


def test_missing_secret_has_no_effective_default(monkeypatch):
    monkeypatch.delenv("SESSION_SECRET")
    assert Settings(_env_file=None).session_secret is None


@pytest.mark.parametrize("secure", [False, True])
def test_session_cookie_security(monkeypatch, tmp_path, secure):
    monkeypatch.setattr(settings, "session_secret", token_urlsafe(32))
    monkeypatch.setattr(settings, "session_cookie_secure", secure)
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    with TestClient(create_app(), base_url="https://testserver" if secure else "http://testserver") as client:
        response = make_student(client)
        assert response.status_code == 303
        assert ("secure" in response.headers["set-cookie"].lower().split("; ")) is secure
        assert client.get("/dashboard").status_code == 200
