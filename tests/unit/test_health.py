import pytest
from fastapi.testclient import TestClient

from backend.main import create_app
from backend.services.model_check import ModelCheckError


def test_health_returns_ok():
    with TestClient(create_app(startup_check=lambda: None)) as client:
        response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_startup_fails_without_groq_key():
    with pytest.raises(ModelCheckError, match="GROQ_API_KEY"), TestClient(create_app()):
        pass
