"""Life-stage fields are strict, and a 422 never repeats what was submitted."""

import json

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from backend.main import create_app
from backend.models.profile import HealthProfile
from tests.auth_helpers import sign_in
from tests.targets_helpers import payload, woman


@pytest.fixture
def client():
    with TestClient(create_app(startup_check=lambda: None)) as test_client:
        yield sign_in(test_client)


NOT_INTEGERS = [True, False, "0", "1", "2", "", "false", "none"]


@pytest.mark.parametrize("field", ["pregnancy_trimester", "lactation_months"])
@pytest.mark.parametrize("value", NOT_INTEGERS, ids=repr)
def test_life_stage_fields_reject_booleans_and_strings(client, field, value):
    with pytest.raises(ValidationError):
        HealthProfile(**woman(**{field: value}))
    response = client.post("/api/targets", json=woman(**{field: value}))
    assert response.status_code == 422
    assert ["body", field] in [error["loc"] for error in response.json()["detail"]]


@pytest.mark.parametrize(
    "stage",
    [{"pregnancy_trimester": 1}, {"lactation_months": 0}, {"pregnancy_trimester": None}],
)
def test_life_stage_fields_still_accept_integers_and_null(client, stage):
    assert client.post("/api/targets", json=woman(**stage)).status_code == 200


SECRET = "zzsecretzz"
NUMBER = 987654321


def assert_clean_422(response, *forbidden):
    assert response.status_code == 422
    data = response.json()
    assert set(data) == {"detail"}
    assert data["detail"]
    for error in data["detail"]:
        assert set(error) == {"type", "loc", "msg"}
    for text in forbidden:
        assert text not in response.text


@pytest.mark.parametrize(
    "field",
    [
        "age",
        "sex",
        "height_cm",
        "weight_kg",
        "waist_cm",
        "activity",
        "goal",
        "diet_type",
        "conditions",
        "pregnancy_trimester",
        "lactation_months",
        "unknown_field",
    ],
)
def test_422_does_not_echo_a_submitted_string(client, field):
    value = [SECRET] if field == "conditions" else SECRET
    response = client.post("/api/targets", json=woman(**{field: value}))
    assert_clean_422(response, SECRET)


@pytest.mark.parametrize(
    "field",
    ["age", "height_cm", "weight_kg", "waist_cm", "pregnancy_trimester", "lactation_months"],
)
def test_422_does_not_echo_a_submitted_number(client, field):
    response = client.post("/api/targets", json=woman(**{field: NUMBER}))
    assert_clean_422(response, str(NUMBER))


@pytest.mark.parametrize(
    "body",
    [
        # whole-profile rules, where the default handler would repeat the entire request
        payload(pregnancy_trimester=2, weight_kg=71.3125),
        woman(pregnancy_trimester=2, lactation_months=3, weight_kg=71.3125),
        woman(conditions=["none", "ckd"], weight_kg=71.3125),
        woman(conditions=["ckd", "ckd"], weight_kg=71.3125),
    ],
)
def test_422_for_a_bad_combination_does_not_echo_the_profile(client, body):
    response = client.post("/api/targets", json=body)
    assert_clean_422(response, "71.3125")


@pytest.mark.parametrize(
    "content",
    [
        f'{{"sex": "{SECRET}",',  # truncated JSON
        json.dumps(SECRET),  # not an object
        json.dumps([SECRET]),
    ],
)
def test_422_for_a_malformed_body_does_not_echo_it(client, content):
    response = client.post(
        "/api/targets", content=content, headers={"content-type": "application/json"}
    )
    assert_clean_422(response, SECRET)
