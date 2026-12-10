"""POST /api/plan, with the model replaced."""

import pytest
from fastapi.testclient import TestClient

from backend.main import create_app
from backend.routers.plan import get_llm_client
from tests.auth_helpers import sign_in
from tests.plan_helpers import Down, FakeModel
from tests.targets_helpers import payload


def body(**changes):
    profile = changes.pop("profile", {})
    return {"profile": payload(**profile)} | changes


@pytest.fixture
def make_client():
    clients = []

    def build(model=None):
        app = create_app(startup_check=lambda: None)
        if model is not None:
            app.dependency_overrides[get_llm_client] = lambda: model
        client = sign_in(TestClient(app, raise_server_exceptions=False))
        clients.append(client)
        return client

    yield build
    for client in clients:
        client.close()


def test_returns_a_seven_day_plan(make_client):
    response = make_client(FakeModel()).post("/api/plan", json=body())
    assert response.status_code == 200
    data = response.json()
    assert data["source"] == "llm" and len(data["days"]) == 7
    assert all(len(d["meals"]) == 5 for d in data["days"])
    assert "not medical advice" in data["disclaimer"].lower()
    assert data["energy_target_kcal"] == pytest.approx(2110, rel=0.01)
    assert "energy_kcal" in data["days"][0]["nutrition"]


def test_groq_down_returns_a_template_week_with_source_template(make_client):
    response = make_client(Down()).post("/api/plan", json=body())
    assert response.status_code == 200
    assert response.json()["source"] == "template"


def test_without_a_groq_key_the_real_client_falls_back_to_the_template(make_client):
    response = make_client().post("/api/plan", json=body())  # settings are isolated: no key
    assert response.status_code == 200 and response.json()["source"] == "template"


def test_kidney_disease_is_refused_with_a_reason(make_client):
    response = make_client(FakeModel()).post(
        "/api/plan", json=body(profile={"conditions": ["ckd"]})
    )
    assert response.status_code == 422 and response.json()["detail"]


def test_no_safe_dish_is_a_422_that_names_the_meal(make_client):
    response = make_client(Down()).post(
        "/api/plan",
        json=body(profile={"diet_type": "vegetarian"}, fasting=["navratri"]),
    )
    assert response.status_code == 422
    assert "lunch" in response.json()["detail"]


@pytest.mark.parametrize(
    "bad",
    [
        {"allergens": ["peanuts"]},
        {"fasting": ["ramadan"]},
        {"cuisine": "martian"},
        {"diet": "keto"},
        {"surprise": 1},
        {"profile": None},
    ],
    ids=["allergen", "fast", "cuisine", "diet", "extra-field", "no-profile"],
)
def test_bad_requests_are_422_and_do_not_echo_input(make_client, bad):
    response = make_client(FakeModel()).post("/api/plan", json=body() | bad)
    assert response.status_code == 422
    assert "peanuts" not in response.text and "martian" not in response.text


@pytest.mark.parametrize(
    ("diet_type", "diet"),
    [
        ("vegan", "non_vegetarian"),
        ("vegetarian", "halal"),
        ("jain", "sattvic"),
        ("non_vegetarian", "vegan"),
    ],
)
def test_a_diet_may_not_loosen_the_profiles_diet_type(make_client, diet_type, diet):
    response = make_client(FakeModel()).post(
        "/api/plan", json=body(profile={"diet_type": diet_type}, diet=diet)
    )
    assert response.status_code == 422


def test_a_diet_may_refine_the_profiles_diet_type(make_client):
    response = make_client(Down()).post(
        "/api/plan", json=body(profile={"diet_type": "non_vegetarian"}, diet="pescatarian")
    )
    assert response.status_code == 200


def test_the_cuisine_is_used(make_client):
    response = make_client(Down()).post("/api/plan", json=body(cuisine="south"))
    assert response.status_code == 200
