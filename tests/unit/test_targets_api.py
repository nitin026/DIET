"""POST /api/targets."""

import json

import pytest
from fastapi.testclient import TestClient

from backend.main import create_app
from tests.auth_helpers import sign_in
from tests.targets_helpers import payload, woman


@pytest.fixture
def client():
    app = create_app(startup_check=lambda: None)
    # Server errors come back as 500 responses so the status code can be asserted.
    with TestClient(app, raise_server_exceptions=False) as test_client:
        yield sign_in(test_client)


def test_post_targets_returns_200(client):
    response = client.post("/api/targets", json=payload())
    assert response.status_code == 200
    data = response.json()
    # RDA 2020, Table 4.23, page 68: sedentary 65 kg man
    assert data["energy"]["value"] == pytest.approx(2110, rel=0.01)
    assert set(data["energy"]) == {"value", "unit", "formula", "inputs", "source", "page"}
    assert data["plan_allowed"] is True
    assert data["upper_limits"]["vitamin_b12"]["value"] is None
    assert "not medical advice" in data["disclaimer"].lower()


def test_post_targets_with_ckd_returns_200_without_a_plan(client):
    response = client.post("/api/targets", json=woman(conditions=["ckd", "hypertension"]))
    assert response.status_code == 200
    data = response.json()
    assert data["plan_allowed"] is False
    assert data["plan_blocked_reason"]
    assert data["energy"]["value"] > 0


@pytest.mark.parametrize(
    "body",
    [
        {},
        payload(age=17),
        payload(age=60),
        payload(weight_kg=-1),
        payload(height_cm=1.7),
        payload(conditions=["none", "ckd"]),
        payload(pregnancy_trimester=2),  # male
        woman(pregnancy_trimester=2, lactation_months=3),
        woman(pregnant=True),
    ],
)
def test_post_targets_returns_422_for_invalid_input(client, body):
    response = client.post("/api/targets", json=body)
    assert response.status_code == 422
    assert response.json()["detail"]


@pytest.mark.parametrize("literal", ["NaN", "Infinity", "-Infinity", "1e999"])
def test_post_targets_returns_422_for_non_finite_numbers(client, literal):
    # The server's JSON parser accepts these, so they must be refused cleanly, not crash it.
    body = json.dumps(payload(weight_kg="PLACEHOLDER")).replace('"PLACEHOLDER"', literal)
    response = client.post(
        "/api/targets", content=body, headers={"content-type": "application/json"}
    )
    assert response.status_code == 422
