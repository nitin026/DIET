"""Production must never run without accounts."""

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from backend.main import UnsafeConfigError, create_app


def client() -> TestClient:
    return TestClient(create_app(startup_check=lambda: None))


@pytest.mark.parametrize("auth_enabled", [None, "false", "0", ""])
def test_production_without_auth_refuses_to_start(monkeypatch, auth_enabled):
    monkeypatch.setenv("APP_ENV", "production")
    if auth_enabled is not None:
        monkeypatch.setenv("AUTH_ENABLED", auth_enabled)
    with pytest.raises(UnsafeConfigError, match="AUTH_ENABLED"), client():
        pass


@pytest.mark.parametrize("app_env", ["prod", "Production", "staging"])
def test_unknown_app_env_refuses_to_start(monkeypatch, app_env):
    monkeypatch.setenv("APP_ENV", app_env)
    with pytest.raises(ValidationError, match="app_env"), client():
        pass


def test_production_with_auth_starts(monkeypatch):
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("AUTH_ENABLED", "true")
    with client() as running:
        assert running.get("/api/config").json() == {"auth_enabled": True}


def test_development_defaults_to_auth_off_and_serves_the_form():
    with client() as running:
        assert running.get("/api/config").json() == {"auth_enabled": False}
        page = running.get("/")
    assert page.status_code == 200
    assert 'id="profile-form"' in page.text
