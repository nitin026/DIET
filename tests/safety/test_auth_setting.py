"""Production must not run with a weak session key, and the app always requires signing in."""

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from backend.main import UnsafeConfigError, create_app
from tests.auth_helpers import sign_in

LONG_SECRET = "s" * 32


def client(base_url: str = "http://testserver") -> TestClient:
    return TestClient(create_app(startup_check=lambda: None), base_url=base_url)


@pytest.mark.parametrize("secret", [None, "", "short", "s" * 31])
def test_production_without_a_long_session_secret_refuses_to_start(monkeypatch, secret):
    monkeypatch.setenv("APP_ENV", "production")
    if secret is not None:
        monkeypatch.setenv("JWT_SECRET_KEY", secret)
    with pytest.raises(UnsafeConfigError, match="JWT_SECRET_KEY"), client():
        pass


@pytest.mark.parametrize("app_env", ["prod", "Production", "staging"])
def test_unknown_app_env_refuses_to_start(monkeypatch, app_env):
    monkeypatch.setenv("APP_ENV", app_env)
    with pytest.raises(ValidationError, match="app_env"), client():
        pass


def test_production_with_a_secret_starts_and_sends_a_secure_cookie(monkeypatch):
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("JWT_SECRET_KEY", LONG_SECRET)
    with client("https://testserver") as running:
        response = running.post(
            "/api/auth/signup",
            json={"email": "a@example.com", "password": "a long password", "consent": True},
        )
        assert running.get("/api/auth/me").status_code == 200
    cookie = response.headers["set-cookie"].lower()
    assert "secure" in cookie and "httponly" in cookie and "samesite=lax" in cookie


def test_there_is_no_setting_that_turns_sign_in_off(monkeypatch):
    monkeypatch.setenv("AUTH_ENABLED", "false")
    with client() as running:
        assert running.get("/api/profile").status_code == 401
        assert sign_in(running).get("/api/auth/me").status_code == 200


def test_the_app_page_is_served():
    with client() as running:
        page = running.get("/")
        script = running.get("/js/main.js")
    assert page.status_code == 200 and "not medical advice" in page.text
    assert script.status_code == 200
    assert script.headers["content-type"].startswith("text/javascript")
    assert "default-src 'self'" in page.headers["content-security-policy"]
