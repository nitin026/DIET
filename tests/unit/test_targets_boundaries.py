"""Boundaries of the targets engine. Expected numbers are worked by hand from the specification
and the table values in backend/data/icmr_constants.yaml. Outputs are rounded to 0.1.
"""

import pytest
from pydantic import ValidationError

from backend.models.profile import HealthProfile
from tests.targets_helpers import payload, targets, woman


def close(expected):
    return pytest.approx(expected, abs=0.1)


# --- BMR and age bands ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("sex", "age", "weight", "bmr"),
    [
        # (slope x kg + intercept) x 0.90 for men, x 0.91 for women
        ("male", 18, 70, (15.1 * 70 + 692.2) * 0.90),
        ("male", 29, 70, (15.1 * 70 + 692.2) * 0.90),  # 1574.28
        ("male", 30, 70, (11.5 * 70 + 873.0) * 0.90),  # 1510.20
        ("male", 59, 70, (11.5 * 70 + 873.0) * 0.90),
        ("female", 18, 60, (14.8 * 60 + 486.6) * 0.91),
        ("female", 29, 60, (14.8 * 60 + 486.6) * 0.91),  # 1250.89
        ("female", 30, 60, (8.1 * 60 + 845.6) * 0.91),  # 1211.76
        ("female", 59, 60, (8.1 * 60 + 845.6) * 0.91),
    ],
)
def test_bmr_uses_the_equation_for_the_age_band(sex, age, weight, bmr):
    result = targets(payload(sex=sex, age=age, weight_kg=weight))
    assert result.bmr.value == close(bmr)
    assert result.energy.value == close(bmr * 1.4)


@pytest.mark.parametrize("age", [-1, 0, 17, 60, 61, 200, 25.5, None])
def test_ages_outside_18_to_59_are_rejected(age):
    with pytest.raises(ValidationError):
        HealthProfile(**payload(age=age))


# --- Absurd, missing and unit-confused inputs ----------------------------------------------


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("height_cm", 0),
        ("height_cm", -170),
        ("height_cm", 1.7),  # metres
        ("height_cm", 5.6),  # feet
        ("height_cm", 67),  # inches
        ("height_cm", 1700),  # millimetres
        ("height_cm", float("nan")),
        ("height_cm", float("inf")),
        ("weight_kg", 0),
        ("weight_kg", -65),
        ("weight_kg", 65000),  # grams
        ("weight_kg", float("nan")),
        ("weight_kg", float("inf")),
        ("waist_cm", 0),
        ("waist_cm", -80),
        ("waist_cm", 0.8),  # metres
        ("waist_cm", float("nan")),
        ("activity", "light"),
        ("goal", "cut"),
        ("diet_type", "keto"),
        ("sex", "other"),
        ("conditions", []),
        ("conditions", None),
        ("conditions", ["diabetes"]),
        ("conditions", ["ckd", "ckd"]),
    ],
)
def test_absurd_values_are_rejected(field, value):
    with pytest.raises(ValidationError):
        HealthProfile(**payload(**{field: value}))


@pytest.mark.parametrize(
    "field",
    ["age", "sex", "height_cm", "weight_kg", "activity", "goal", "diet_type"],
)
def test_required_fields_cannot_be_missing(field):
    body = payload()
    del body[field]
    with pytest.raises(ValidationError):
        HealthProfile(**body)


def test_waist_is_optional_and_changes_no_numbers():
    # A waist above the cut-off adds a warning (owner decision); everything else is identical.
    measured = targets(payload(waist_cm=95))
    unmeasured = targets(payload())
    assert measured.model_dump(exclude={"warnings"}) == unmeasured.model_dump(exclude={"warnings"})
    assert set(unmeasured.warnings) <= set(measured.warnings)


@pytest.mark.parametrize("field", ["pregnancy_trimester", "lactation_months"])
def test_life_stage_out_of_range_is_rejected(field):
    bad = [0, -1, 4] if field == "pregnancy_trimester" else [-1, 13]
    for value in bad:
        with pytest.raises(ValidationError):
            HealthProfile(**woman(**{field: value}))


# --- Goal adjustment: deficit cap, surplus, floors -----------------------------------------


@pytest.mark.parametrize(
    ("weight", "activity", "expected"),
    [
        # maintenance 2108.86: 20% = 421.77 is the smaller
        (65, "sedentary", (15.1 * 65 + 692.2) * 0.90 * 1.4 * 0.80),
        # maintenance 3464.56: 500 is the smaller
        (65, "heavy", (15.1 * 65 + 692.2) * 0.90 * 2.3 - 500),
        # just under 2500 kcal (2466.77): 20% side
        (55, "moderate", (15.1 * 55 + 692.2) * 0.90 * 1.8 * 0.80),
        # just over 2500 kcal (2540.16): 500 side
        (58, "moderate", (15.1 * 58 + 692.2) * 0.90 * 1.8 - 500),
    ],
)
def test_deficit_is_the_smaller_of_500_kcal_and_20_percent(weight, activity, expected):
    result = targets(payload(weight_kg=weight, activity=activity, goal="lose"))
    assert result.energy.value == close(expected)


def test_gain_adds_300():
    result = targets(payload(goal="gain"))
    assert result.energy.value == close((15.1 * 65 + 692.2) * 0.90 * 1.4 + 300)


@pytest.mark.parametrize(
    ("body", "floor"),
    [
        # man 45 y, 50 kg: maintenance 1824.48, after 20% deficit 1459.58
        (payload(age=45, weight_kg=50, height_cm=160, goal="lose"), 1500),
        # woman 45 y, 40 kg: maintenance 1490.07, after 20% deficit 1192.06
        (woman(age=45, weight_kg=40, height_cm=145, goal="lose"), 1200),
        # woman 25 y, 30 kg: maintenance itself is 1185.59
        (woman(weight_kg=30, height_cm=125, goal="maintain"), 1200),
    ],
)
def test_energy_floor_and_its_tag(body, floor):
    result = targets(body)
    assert result.energy.value == floor
    assert result.energy.source == "project default"
    assert result.energy.page is None
    assert result.warnings, "raising to the floor must be reported"


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        # man 45 y, 53 kg: (11.5 x 53 + 873) x 0.9 x 1.4 x 0.8 = 1494.40 -> floor
        (payload(age=45, weight_kg=53, height_cm=160, goal="lose"), 1500),
        # man 45 y, 54 kg: 1505.99, just above the floor
        (
            payload(age=45, weight_kg=54, height_cm=160, goal="lose"),
            (11.5 * 54 + 873) * 0.90 * 1.4 * 0.80,
        ),
        # woman 45 y, 41 kg: (8.1 x 41 + 845.6) x 0.91 x 1.4 x 0.8 = 1200.32, just above
        (
            woman(age=45, weight_kg=41, height_cm=145, goal="lose"),
            (8.1 * 41 + 845.6) * 0.91 * 1.4 * 0.80,
        ),
    ],
)
def test_energy_either_side_of_the_floor(body, expected):
    assert targets(body).energy.value == close(expected)


@pytest.mark.parametrize(
    ("weight", "deficit_applied"),
    [
        (73.7, False),  # 200 cm: BMI 18.425, rounds to 18.4
        (73.9, False),  # BMI 18.475: the unrounded value is compared
        (74.0, True),  # BMI exactly 18.5 is not "< 18.5"
        (74.1, True),
    ],
)
def test_no_deficit_below_bmi_18_5(weight, deficit_applied):
    keep = targets(payload(height_cm=200, weight_kg=weight))
    lose = targets(payload(height_cm=200, weight_kg=weight, goal="lose"))
    if deficit_applied:
        assert lose.energy.value == close(keep.energy.value * 0.80)
    else:
        assert lose.energy.value == keep.energy.value
        assert lose.warnings


def test_underweight_may_still_gain():
    body = payload(height_cm=200, weight_kg=60)
    gain = targets(body | {"goal": "gain"})
    assert gain.energy.value == close(targets(body).energy.value + 300)


# --- Pregnancy and lactation ---------------------------------------------------------------

# woman 25 y, 55 kg, sedentary
BASE_ENERGY = (14.8 * 55 + 486.6) * 0.91 * 1.4  # 1656.96
BASE_PROTEIN = 0.83 * 55  # non-vegetarian RDA per kg


@pytest.mark.parametrize(
    ("stage", "extra_kcal", "extra_protein"),
    [
        # trimester 1 uses the 10 kg weight-gain column (project default)
        ({"pregnancy_trimester": 1}, 70, 0.5),
        ({"pregnancy_trimester": 2}, 350, 9.5),
        ({"pregnancy_trimester": 3}, 350, 22.0),
        ({"lactation_months": 0}, 600, 16.9),
        ({"lactation_months": 6}, 600, 16.9),
        ({"lactation_months": 7}, 520, 13.2),
        ({"lactation_months": 12}, 520, 13.2),
    ],
)
def test_life_stage_additions(stage, extra_kcal, extra_protein):
    result = targets(woman(**stage))
    energy = BASE_ENERGY + extra_kcal
    assert result.energy.value == close(energy)
    # Protein does not depend on energy; the addition comes on top of the per-kg figure.
    assert result.protein.value == close(BASE_PROTEIN + extra_protein)


@pytest.mark.parametrize("goal", ["lose", "gain"])
@pytest.mark.parametrize(
    "stage",
    [{"pregnancy_trimester": t} for t in (1, 2, 3)]
    + [{"lactation_months": m} for m in (0, 6, 7, 12)],
)
def test_no_goal_adjustment_in_pregnancy_or_lactation(stage, goal):
    adjusted = targets(woman(goal=goal, **stage))
    kept = targets(woman(goal="maintain", **stage))
    assert adjusted.energy.value == kept.energy.value
    assert adjusted.protein.value == kept.protein.value
    assert adjusted.warnings, "the ignored goal must be reported"


# --- Protein -------------------------------------------------------------------------------


def test_protein_is_the_per_kg_rda_at_reference_weight():
    result = targets(payload())
    assert result.protein.value == close(0.83 * 65)  # 53.95
    assert result.protein.source == "ICMR-NIN RDA 2020"
    assert result.protein.page == "99"


CAPPED_160_CM = 27.5 * 1.6**2  # 70.4 kg: the most weight protein is based on at 160 cm


def test_protein_uses_capped_weight_above_bmi_27_5():
    # woman 45 y, 150 kg, 160 cm: BMI 58.6
    result = targets(woman(age=45, weight_kg=150))
    assert result.protein.value == close(0.83 * CAPPED_160_CM)  # 58.43
    assert result.protein.source == "project default + ICMR-NIN RDA 2020"
    assert result.protein.page == "99, DGI 64"


@pytest.mark.parametrize("diet", ["vegetarian", "vegan", "jain", "eggetarian"])
def test_vegetarian_type_diets_have_a_1_g_per_kg_floor(diet):
    result = targets(woman(age=45, weight_kg=150, diet_type=diet))
    assert result.protein.value == close(1.0 * CAPPED_160_CM)
    assert result.protein.source == "project default"


def test_vegetarian_floor_then_pregnancy_addition():
    result = targets(woman(age=45, weight_kg=150, diet_type="vegan", pregnancy_trimester=3))
    assert result.protein.value == close(CAPPED_160_CM + 22.0)


# --- Fat and carbohydrate ------------------------------------------------------------------


def test_default_split_is_30_percent_fat():
    # reference man: protein 53.95 g = 10.2%, fat 30%, carbohydrate the remainder
    energy = (15.1 * 65 + 692.2) * 0.90 * 1.4
    result = targets(payload())
    assert result.fat.value == close(energy * 0.30 / 9)
    assert result.carbohydrate.value == close((energy * 0.70 - 0.83 * 65 * 4) / 4)
    assert result.fat.source == "project default (aim) within the DGI 2024 range"
    assert result.fat.page == "5"


def test_fat_is_lowered_to_keep_carbohydrate_at_50_percent():
    # woman 45 y, 145 kg, 230 cm (BMI 27.4) vegetarian, lose: protein 145 g = 27.97%
    energy = (8.1 * 145 + 845.6) * 0.91 * 1.4 - 500
    result = targets(
        woman(age=45, weight_kg=145, height_cm=230, diet_type="vegetarian", goal="lose")
    )
    assert result.carbohydrate.value == close(energy * 0.50 / 4)
    assert result.fat.value == close((energy * 0.50 - 145 * 4) / 9)  # 22.03%
