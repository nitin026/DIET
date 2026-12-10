"""Referrals and plan blocks, CKD ranges, the protein cap, information lines and wording."""

from itertools import pairwise

import pytest
import yaml
from fastapi.testclient import TestClient

from backend.data.limits import input_range
from backend.main import create_app
from backend.models.targets import TargetValue
from backend.services.constants_loader import CONSTANTS_PATH, load_constants
from backend.services.nutrition.macros import protein_information
from tests.auth_helpers import sign_in
from tests.targets_helpers import (
    MICRONUTRIENTS,
    expected_shown_bmi,
    payload,
    targets,
    woman,
)

SEE_SOMEONE = "see a doctor or dietitian"
SEE_DIETITIAN = "see a registered dietitian"
CKD_START = "Chronic kidney disease"
CKD_STAGE_START = "Kidney disease in pregnancy or breastfeeding"
HIGH_ENERGY = "Very high energy target. Check your activity level, or see a dietitian."


def has(result, phrase):
    return any(phrase.lower() in warning.lower() for warning in result.warnings)


def assert_targets_returned(result):
    for field in ("protein", "fat", "carbohydrate", "fibre"):
        assert getattr(result, field).value > 0, field
    assert result.micronutrients and result.upper_limits


# --- Underweight referral and block --------------------------------------------------------


@pytest.mark.parametrize(
    "extra", [{}, {"pregnancy_trimester": 2}, {"lactation_months": 3}], ids=str
)
@pytest.mark.parametrize(
    ("weight", "referred", "blocked"),
    [
        # 200 cm: BMI = weight / 4
        (63.9, True, True),  # 15.975
        (64.0, True, False),  # 16.0
        (73.9, True, False),  # 18.475
        (74.0, False, False),  # 18.5
    ],
)
def test_underweight_referral_and_block(weight, referred, blocked, extra):
    result = targets(woman(height_cm=200, weight_kg=weight, **extra))
    assert has(result, SEE_SOMEONE) is referred
    assert result.plan_allowed is not blocked
    if blocked:
        assert SEE_SOMEONE in result.plan_blocked_reason
    else:
        assert result.plan_blocked_reason is None
    assert_targets_returned(result)


# --- High BMI and high energy --------------------------------------------------------------


@pytest.mark.parametrize(("weight", "blocked"), [(139.9, False), (140.0, True)])
def test_bmi_35_blocks_the_plan(weight, blocked):
    result = targets(woman(age=45, height_cm=200, weight_kg=weight))
    assert result.plan_allowed is not blocked
    assert has(result, SEE_DIETITIAN) is blocked
    if blocked:
        assert SEE_DIETITIAN in result.plan_blocked_reason
    assert_targets_returned(result)


@pytest.mark.parametrize(
    ("weight", "goal", "warned"),
    [
        # man 25 y heavy: (15.1 x kg + 692.2) x 0.9 x 2.3
        (82.1, "maintain", False),  # 3999.1 kcal
        (82.2, "maintain", True),  # 4002.2 kcal
        (82.2, "lose", False),  # 3502.2 after the deficit
        (82.1, "gain", True),  # 4299.1 after the surplus
    ],
)
def test_energy_above_4000_warns_but_does_not_block(weight, goal, warned):
    result = targets(payload(activity="heavy", height_cm=200, weight_kg=weight, goal=goal))
    assert (HIGH_ENERGY in result.warnings) is warned
    assert result.plan_allowed is True
    assert result.plan_blocked_reason is None
    assert_targets_returned(result)


def test_high_energy_adds_no_blocking_reason():
    result = targets(payload(weight_kg=200, activity="heavy"))
    assert HIGH_ENERGY in result.warnings
    assert result.plan_allowed is False
    assert "BMI is 35 or more" in result.plan_blocked_reason
    assert "energy" not in result.plan_blocked_reason.lower()


@pytest.mark.parametrize(
    ("body", "start", "others"),
    [
        (
            payload(weight_kg=200, activity="heavy"),
            CKD_START,
            ["BMI is 35 or more"],
        ),
        (woman(height_cm=200, weight_kg=60), CKD_START, ["BMI is below 16"]),
        (
            woman(weight_kg=100, pregnancy_trimester=2),
            CKD_STAGE_START,
            ["BMI is 35 or more"],
        ),
        (
            woman(height_cm=200, weight_kg=60, lactation_months=3),
            CKD_STAGE_START,
            ["BMI is below 16"],
        ),
    ],
)
def test_the_ckd_reason_comes_first(body, start, others):
    result = targets(body | {"conditions": ["ckd"]})
    reason = result.plan_blocked_reason
    assert result.plan_allowed is False
    assert reason.startswith(start)
    for other in others:
        assert other in reason
    assert result.protein is None
    assert result.micronutrients == {}


def test_blocked_plan_over_the_api():
    with TestClient(create_app(startup_check=lambda: None)) as client:
        sign_in(client)
        response = client.post("/api/targets", json=payload(weight_kg=110))
    assert response.status_code == 200
    data = response.json()
    assert data["plan_allowed"] is False
    assert SEE_DIETITIAN in data["plan_blocked_reason"]
    assert data["protein"]["value"] > 0


# --- The shown BMI agrees with the category and the blocks ---------------------------------


def assert_shown_bmi_agrees(height, weight):
    """Classifying the number on screen must give the category and block actually applied."""
    result = targets(woman(height_cm=height, weight_kg=weight))
    shown = result.bmi.bmi.value
    category = (
        "underweight"
        if shown < 18.5
        else "normal"
        if shown < 23
        else "overweight"
        if shown <= 27.5
        else "obese"
    )
    assert shown == expected_shown_bmi(height, weight), (height, weight)
    assert result.bmi.category == category, (height, weight, shown)
    assert result.plan_allowed is (16 <= shown < 35), (height, weight, shown)
    assert has(result, "BMI is below 16") is (shown < 16), (height, weight, shown)
    assert has(result, "BMI is below 18.5") is (16 <= shown < 18.5), (height, weight, shown)
    assert has(result, "BMI is 35 or more") is (shown >= 35), (height, weight, shown)


@pytest.mark.parametrize("height", [150, 163, 170, 187, 200, 230])
@pytest.mark.parametrize("cutoff", [16.0, 18.5, 23.0, 27.5, 35.0])
def test_shown_bmi_agrees_around_each_boundary(height, cutoff):
    exact = cutoff * (height / 100) ** 2
    # a gram either side (finer than a user would type), then 0.1 kg steps
    for offset in (-0.1, -0.001, 0.0, 0.001, 0.1, 0.2):
        weight = round(round(exact, 3) + offset, 3)
        if 30 <= weight <= 250:
            assert_shown_bmi_agrees(height, weight)


@pytest.mark.parametrize(
    ("weight", "shown"),
    [
        # 200 cm: BMI = weight / 4
        (63.999, 15.9),  # 15.99975
        (64.0, 16.0),
        (73.999, 18.4),  # 18.49975
        (74.0, 18.5),
        (91.999, 22.9),  # 22.99975
        (92.0, 23.0),
        (110.0, 27.5),
        (110.001, 27.51),  # 27.50025: never reads 27.5 while obese
        (110.04, 27.51),  # 27.51
        (110.399, 27.59),  # 27.59975
        (110.4, 27.6),
        (139.999, 34.9),  # 34.99975
        (140.0, 35.0),
    ],
)
def test_shown_bmi_at_each_boundary(weight, shown):
    assert targets(woman(height_cm=200, weight_kg=weight)).bmi.bmi.value == shown
    assert_shown_bmi_agrees(200, weight)


# --- Protein basis weight ------------------------------------------------------------------


@pytest.mark.parametrize("diet", ["non_vegetarian", "vegetarian"])
def test_protein_is_continuous_and_never_falls_as_weight_rises(diet):
    # 170 cm: the cap is 27.5 x 1.7^2 = 79.475 kg
    weights = [79.2 + step / 10 for step in range(8)]
    grams = [
        targets(payload(weight_kg=w, diet_type=diet)).protein.inputs["protein_weight_kg"]
        for w in weights
    ]
    assert grams == pytest.approx([min(w, 79.475) for w in weights])
    assert grams == sorted(grams)
    assert max(b - a for a, b in pairwise(grams)) <= 0.1 + 1e-9


# --- Information lines ---------------------------------------------------------------------


def share_of(percent):
    return TargetValue(
        value=percent,
        unit="percent of energy",
        formula="test",
        inputs={},
        source="calculated",
        page=None,
    )


@pytest.mark.parametrize("state", ["none", "pregnant", "lactating"])
def test_protein_information_only_above_15_percent(state):
    constants = load_constants()
    assert protein_information(share_of(15.0), constants, state) is None
    line = protein_information(share_of(15.1), constants, state)
    assert "15.1% of energy" in line.text
    assert "Information only" in line.text
    assert [v.value for v in line.values] == [15.1, 15]
    assert (line.values[1].source, line.values[1].page) == ("ICMR-NIN RDA 2020", "27")


def test_protein_information_in_a_full_result_is_not_a_warning():
    # woman 45 y, 145 kg, 230 cm vegetarian, lose: 28% of energy from protein
    body = woman(age=45, weight_kg=145, height_cm=230, diet_type="vegetarian", goal="lose")
    result = targets(body)
    assert result.protein_information.values[0].value == pytest.approx(28.0, abs=0.1)
    assert not has(result, "Protein provides")
    assert targets(body | {"conditions": ["ckd"]}).protein_information is None
    assert targets(payload()).protein_information is None


@pytest.mark.parametrize(
    "body", [payload(), woman(pregnancy_trimester=2), woman(lactation_months=3)]
)
def test_sodium_information_with_hypertension(body):
    plain = targets(body)
    result = targets(body | {"conditions": ["hypertension"]})
    line = result.sodium_information
    assert "Information only" in line.text
    assert "1500" in line.text
    assert [(v.value, v.unit, v.source, v.page) for v in line.values] == [
        (1500, "mg/day, no more than", "ICMR-NIN RDA 2020", "166"),
        (2000, "mg/day", "ICMR-NIN RDA 2020", "27"),
        (5, "g/day", "DGI 2024", "73"),
    ]
    # it changes no other number
    ignore = {"sodium_information", "warnings"}
    assert result.model_dump(exclude=ignore) == plain.model_dump(exclude=ignore)
    assert plain.sodium_information is None


@pytest.mark.parametrize("conditions", [["ckd"], ["t2dm"], ["ckd", "hypertension"]], ids="+".join)
def test_no_sodium_information_otherwise(conditions):
    assert targets(payload(conditions=conditions)).sodium_information is None


# --- Wording, sources and limits -----------------------------------------------------------


def test_overweight_pregnancy_gain_is_worded_as_a_ceiling():
    result = targets(woman(weight_kg=70, pregnancy_trimester=2))
    assert has(result, "not more than 5-9 kg")


@pytest.mark.parametrize("body", [payload(), woman(pregnancy_trimester=2)])
def test_only_the_rda_is_called_the_individual_target(body):
    result = targets(body)
    for nutrient in MICRONUTRIENTS:
        pair = result.micronutrients[nutrient]
        assert "individual target" in pair.rda.formula, nutrient
        assert "individual target" not in pair.ear.formula, nutrient


def test_input_limits_come_from_the_constants_file():
    data = yaml.safe_load(CONSTANTS_PATH.read_text(encoding="utf-8"))
    defaults = {e["key"]: e["value"] for e in data["project_defaults"] if "sex" not in e}
    assert input_range("age") == (defaults["minimum_age"], defaults["maximum_age"])
    for key, value in defaults.items():
        if key.startswith("input_range_"):
            field = key.removeprefix("input_range_")
            assert input_range(field) == (value["minimum"], value["maximum"]), field
