"""Signing in for tests that call the API."""

from fastapi.testclient import TestClient

EMAIL = "tester@example.com"
PASSWORD = "correct horse battery"


def sign_in(client: TestClient, email: str = EMAIL) -> TestClient:
    """Create the account (or log in to it); the client then holds the session cookie."""
    body = {"email": email, "password": PASSWORD}
    response = client.post("/api/auth/signup", json=body | {"consent": True})
    if response.status_code == 409:
        response = client.post("/api/auth/login", json=body)
    assert response.status_code in (200, 201), response.text
    return client
