"""Properties that must hold for every valid profile."""

from itertools import product

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from tests.targets_helpers import payload, targets

VEGETARIAN_TYPES = ["vegetarian", "vegan", "jain", "eggetarian"]
DIETS = [*VEGETARIAN_TYPES, "non_vegetarian"]
CONDITIONS = ["t2dm", "hypertension", "pcos", "ckd", "anaemia"]
FLOOR = {"male": 1500, "female": 1200}
HIGH_ENERGY = "Very high energy target. Check your activity level, or see a dietitian."


def numbers(low: float, high: float) -> st.SearchStrategy[float]:
    return st.floats(min_value=low, max_value=high, allow_nan=False, allow_infinity=False)


@st.composite
def profiles(draw):
    sex = draw(st.sampled_from(["male", "female"]))
    body = payload(
        sex=sex,
        age=draw(st.integers(18, 59)),
        height_cm=draw(numbers(120, 230)),
        weight_kg=draw(numbers(30, 250)),
        waist_cm=draw(st.none() | numbers(40, 200)),
        activity=draw(st.sampled_from(["sedentary", "moderate", "heavy"])),
        goal=draw(st.sampled_from(["lose", "maintain", "gain"])),
        diet_type=draw(st.sampled_from(DIETS)),
        conditions=draw(
            st.just(["none"])
            | st.lists(st.sampled_from(CONDITIONS), min_size=1, max_size=5, unique=True)
        ),
    )
    if sex == "female":
        stage = draw(st.sampled_from(["none", "pregnant", "lactating"]))
        if stage == "pregnant":
            body["pregnancy_trimester"] = draw(st.integers(1, 3))
        elif stage == "lactating":
            body["lactation_months"] = draw(st.integers(0, 12))
    return body


def protein_addition(body):
    """Extra grams per day, from protein_extra_rda in icmr_constants.yaml (10 kg gain column)."""
    if "pregnancy_trimester" in body:
        return {1: 0.5, 2: 9.5, 3: 22.0}[body["pregnancy_trimester"]]
    if "lactation_months" in body:
        return 16.9 if body["lactation_months"] <= 6 else 13.2
    return 0.0


def exact_bmi(body):
    # 9 decimals removes floating-point noise only, so an exact cut-off stays exact
    return round(body["weight_kg"] / (body["height_cm"] / 100) ** 2, 9)


def protein_weight(body):
    """Actual weight, capped at the weight for BMI 27.5."""
    return min(body["weight_kg"], 27.5 * (body["height_cm"] / 100) ** 2)


def check_invariants(body):
    result = targets(body)
    energy = result.energy.value
    has_ckd = "ckd" in body.get("conditions", [])

    assert energy > 0
    assert result.bmr.value > 0
    assert energy >= FLOOR[body["sex"]]
    blocked_by_bmi = exact_bmi(body) < 16 or exact_bmi(body) >= 35
    # high energy never blocks; only CKD and the BMI limits do
    if has_ckd or blocked_by_bmi:
        assert result.plan_allowed is False
        assert result.plan_blocked_reason
    else:
        assert result.plan_allowed is True
        assert result.plan_blocked_reason is None
    # energy is reported to 0.1, so skip the sliver around 4000 where rounding hides the side
    energy_warned = HIGH_ENERGY in result.warnings
    if energy > 4000.05:
        assert energy_warned
    elif energy < 3999.95:
        assert not energy_warned
    hypertension = "hypertension" in body.get("conditions", [])
    assert (result.sodium_information is not None) is (hypertension and not has_ckd)
    assert not any(w.startswith("Protein provides") for w in result.warnings)
    macro_warned = any(w.startswith("Macronutrient check") for w in result.warnings)
    if has_ckd:
        assert result.protein is None
        assert result.protein_percent_energy is None
        assert result.fat is None
        assert result.carbohydrate is None
        assert result.fibre is None
        assert result.carbohydrate_aim is None
        assert result.protein_information is None
        assert result.micronutrients == {}
        assert result.upper_limits == {}
        assert not macro_warned
        return

    protein = result.protein.value
    fat = result.fat.value
    carbohydrate = result.carbohydrate.value
    assert protein > 0
    assert fat > 0
    assert carbohydrate >= 0
    assert protein * 4 + carbohydrate * 4 + fat * 9 == pytest.approx(energy, rel=0.01)
    # 0.1 g rounding of fat moves its share by less than 0.1 percentage points
    assert 19.9 <= fat * 9 / energy * 100 <= 30.1

    # protein is the per-kg figure plus any pregnancy or lactation addition, never energy-based
    per_kg = 1.0 if body["diet_type"] in VEGETARIAN_TYPES else 0.83
    exact = per_kg * protein_weight(body) + protein_addition(body)
    assert protein == pytest.approx(exact, abs=0.051)
    share = exact * 4 / energy * 100
    assert result.protein_percent_energy.value == pytest.approx(share, abs=0.06)
    # protein stays below the tolerable share of energy for this group
    assert protein * 4 / energy * 100 < result.upper_limits["protein"].value

    # Fat aims at 30% and drops toward 20% only to keep carbohydrate at 50%.
    fat_share = min(30.0, max(20.0, 50.0 - share))
    assert fat * 9 / energy * 100 == pytest.approx(fat_share, abs=0.1)
    # Carbohydrate is then 70 - protein %, 50%, or 80 - protein %; outside 45-65% is warned.
    if share < 4.99 or share > 35.01:
        assert macro_warned
    elif 5.01 < share < 34.99:
        assert not macro_warned
        assert 44.9 <= carbohydrate * 4 / energy * 100 <= 65.1
    assert result.carbohydrate_aim
    # protein_information appears only when protein is above 15% of energy
    if share > 15.01:
        assert result.protein_information
    elif share < 14.99:
        assert result.protein_information is None


@settings(max_examples=100, derandomize=True, database=None, deadline=None)
@given(profiles())
def test_invariants_for_any_valid_profile(body):
    check_invariants(body)


@settings(max_examples=50, derandomize=True, database=None, deadline=None)
@given(profiles())
def test_goal_changes_energy_only_within_the_limits(body):
    kept = targets(body | {"goal": "maintain"}).energy.value
    lost = targets(body | {"goal": "lose"}).energy.value
    gained = targets(body | {"goal": "gain"}).energy.value
    staged = "pregnancy_trimester" in body or "lactation_months" in body
    if staged or "ckd" in body.get("conditions", []):
        assert lost == kept == gained
        return
    assert lost <= kept <= gained
    assert kept - lost <= min(500, 0.20 * kept) + 0.2
    assert gained - kept <= 300 + 0.2
    if exact_bmi(body) < 18.5:
        assert lost == kept


STAGES = [
    {},
    {"pregnancy_trimester": 1},
    {"pregnancy_trimester": 3},
    {"lactation_months": 0},
    {"lactation_months": 12},
]
CORNERS = [
    payload(sex=sex, age=age, weight_kg=weight, activity=activity, goal=goal, diet_type=diet)
    | stage
    for sex, age, weight, activity, goal, diet, stage in product(
        ["male", "female"],
        [18, 59],
        [30, 250],
        ["sedentary", "heavy"],
        ["lose", "gain"],
        ["vegan", "non_vegetarian"],
        STAGES,
    )
    if sex == "female" or not stage
]


def test_invariants_at_the_corners_of_the_input_ranges():
    for body in CORNERS:
        check_invariants(body)
