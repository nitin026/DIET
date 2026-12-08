"""Warnings, CKD ranges and the magnesium limit.

Warnings are found by a distinctive phrase. A warning must never change a number, so each group
also checks the figure it talks about. Height 200 cm is used where BMI matters: BMI = kg / 4.
"""

import pytest

from tests.targets_helpers import payload, targets, woman

CKD = "please follow your nephrologist's or renal dietitian's advice."
CKD_IN_PREGNANCY = (
    "kidney disease in pregnancy or breastfeeding needs specialist care. "
    "please follow your nephrologist's and obstetrician's advice."
)
MINIMUM_AGE = "at least 21"
UNDERWEIGHT_PREGNANCY = "100 kcal"
OVERWEIGHT_PREGNANCY = "5-9 kg"
BREASTFEEDING = "breastfeeding"
MENOPAUSE = "menopause"
LOSE_NOT_NEEDED = "weight loss may not be needed"
GAIN_NOT_ADVISED = "weight gain is not advisable"
FIBRE = "fibre target"

PREGNANT = [{"pregnancy_trimester": t} for t in (1, 2, 3)]
LACTATING = [{"lactation_months": m} for m in (0, 6, 7, 12)]


def close(expected):
    return pytest.approx(expected, abs=0.1)


def has(result, phrase):
    return any(phrase.lower() in warning.lower() for warning in result.warnings)


def female_energy(weight, age=25):
    """Sedentary woman under 30: BMR x PAL, before any addition."""
    assert age < 30
    return (14.8 * weight + 486.6) * 0.91 * 1.4


# --- CKD -----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "body",
    [
        pytest.param(payload(conditions=["ckd"]), id="alone"),
        pytest.param(
            woman(conditions=["t2dm", "hypertension", "pcos", "anaemia", "ckd"]),
            id="listed-last",
        ),
        pytest.param(payload(age=18, conditions=["ckd"]), id="age-18"),
        pytest.param(woman(conditions=["ckd"], pregnancy_trimester=2), id="pregnant"),
        pytest.param(woman(conditions=["ckd"], lactation_months=3), id="lactating"),
        # The next ones also raise a warning from the energy calculation.
        pytest.param(woman(conditions=["ckd"], weight_kg=30, height_cm=125), id="energy-floor"),
        pytest.param(
            payload(conditions=["ckd"], height_cm=200, weight_kg=60, goal="lose"),
            id="underweight-lose",
        ),
        pytest.param(
            woman(conditions=["ckd"], pregnancy_trimester=2, goal="lose"), id="pregnant-lose"
        ),
    ],
)
def test_ckd_warning_comes_first(body):
    result = targets(body)
    staged = "pregnancy_trimester" in body or "lactation_months" in body
    advice = CKD_IN_PREGNANCY if staged else CKD
    assert advice in result.warnings[0].lower(), result.warnings
    assert sum(advice in w.lower() for w in result.warnings) == 1


def test_no_ckd_warning_without_ckd():
    result = targets(woman(conditions=["t2dm", "hypertension", "pcos", "anaemia"]))
    assert not has(result, CKD)


@pytest.mark.parametrize(
    "conditions",
    [["ckd", "t2dm"], ["t2dm", "ckd"], ["hypertension", "ckd", "anaemia", "t2dm"]],
    ids="+".join,
)
def test_ckd_with_diabetes_returns_only_the_diabetes_ranges(conditions):
    # KDOQI 2020 statements 3.0.2 and 3.0.4, page S43, via icmr_constants.yaml
    ranges = targets(payload(conditions=conditions)).ckd_protein_information
    assert [(r.minimum.value, r.maximum.value) for r in ranges] == [(0.6, 0.8), (1.0, 1.2)]
    assert all("with diabetes" in r.group for r in ranges)


def test_ckd_without_diabetes_returns_only_the_non_diabetes_ranges():
    ranges = targets(payload(conditions=["ckd", "hypertension"])).ckd_protein_information
    assert [(r.minimum.value, r.maximum.value) for r in ranges] == [(0.55, 0.6), (1.0, 1.2)]
    assert all("without diabetes" in r.group for r in ranges)


# --- Pregnancy -----------------------------------------------------------------------------


@pytest.mark.parametrize("stage", PREGNANT)
@pytest.mark.parametrize(("age", "warned"), [(18, True), (20, True), (21, False), (25, False)])
def test_pregnancy_under_21(stage, age, warned):
    assert has(targets(woman(age=age, **stage)), MINIMUM_AGE) is warned


def test_age_20_and_21_pregnancies_get_the_same_numbers():
    young = targets(woman(age=20, pregnancy_trimester=2))
    older = targets(woman(age=21, pregnancy_trimester=2))
    assert young.energy.value == older.energy.value
    assert young.protein.value == older.protein.value


@pytest.mark.parametrize(
    ("weight", "underweight", "overweight"),
    [
        (73.7, True, False),  # BMI 18.425
        (73.9, True, False),  # 18.475, shown as 18.5
        (74.0, False, False),  # 18.5
        (91.7, False, False),  # 22.925
        (91.9, False, False),  # 22.975, shown as 23.0
        (92.0, False, True),  # 23.0
        (110.0, False, True),  # 27.5
    ],
)
def test_pregnancy_bmi_warnings_leave_the_energy_alone(weight, underweight, overweight):
    result = targets(woman(height_cm=200, weight_kg=weight, pregnancy_trimester=2))
    assert has(result, UNDERWEIGHT_PREGNANCY) is underweight
    assert has(result, "not included") is underweight
    assert has(result, OVERWEIGHT_PREGNANCY) is overweight
    # + 350 only: no extra 100 kcal when underweight, no reduction when overweight
    assert result.energy.value == close(female_energy(weight) + 350)


@pytest.mark.parametrize("stage", [{}, *LACTATING])
def test_pregnancy_warnings_only_in_pregnancy(stage):
    for weight in (60, 100):  # underweight and overweight at 200 cm
        result = targets(woman(age=19, height_cm=200, weight_kg=weight, **stage))
        for phrase in (MINIMUM_AGE, UNDERWEIGHT_PREGNANCY, OVERWEIGHT_PREGNANCY):
            assert not has(result, phrase), phrase


# --- Lactation and menopause ---------------------------------------------------------------


@pytest.mark.parametrize("stage", LACTATING)
def test_lactation_states_the_breastfeeding_assumption(stage):
    assert has(targets(woman(**stage)), BREASTFEEDING)


@pytest.mark.parametrize("stage", [{}, *PREGNANT])
def test_no_breastfeeding_warning_otherwise(stage):
    assert not has(targets(woman(**stage)), BREASTFEEDING)


@pytest.mark.parametrize("age", [18, 29, 45, 59])
def test_menopause_assumption_is_stated_and_changes_no_number(age):
    result = targets(woman(age=age))
    assert has(result, MENOPAUSE)
    # premenopausal table values are kept (RDA 2020 summary, via icmr_constants.yaml)
    assert result.micronutrients["calcium"].rda.value == 1000
    assert result.micronutrients["iron"].rda.value == 29


@pytest.mark.parametrize(
    "body",
    [payload(), payload(age=59), *(woman(**stage) for stage in [*PREGNANT, *LACTATING])],
)
def test_no_menopause_warning_for_men_or_in_pregnancy_and_lactation(body):
    assert not has(targets(body), MENOPAUSE)


# --- Goal against BMI ----------------------------------------------------------------------


@pytest.mark.parametrize("sex", ["male", "female"])
@pytest.mark.parametrize(
    ("weight", "lose_warned", "gain_warned"),
    [
        (73.7, False, False),  # BMI 18.425
        (73.9, False, False),  # 18.475, shown as 18.5
        (74.0, True, False),  # 18.5
        (91.7, True, False),  # 22.925
        (91.9, True, False),  # 22.975, shown as 23.0
        (92.0, False, True),  # 23.0
        (120.0, False, True),  # 30
    ],
)
def test_goal_warnings_by_bmi(sex, weight, lose_warned, gain_warned):
    body = payload(sex=sex, height_cm=200, weight_kg=weight)
    keep = targets(body)
    lose = targets(body | {"goal": "lose"})
    gain = targets(body | {"goal": "gain"})

    assert has(lose, LOSE_NOT_NEEDED) is lose_warned
    assert has(gain, GAIN_NOT_ADVISED) is gain_warned
    for result in (keep, gain):
        assert not has(result, LOSE_NOT_NEEDED)
    for result in (keep, lose):
        assert not has(result, GAIN_NOT_ADVISED)

    # The warnings do not cancel the requested adjustment.
    assert gain.energy.value == close(keep.energy.value + 300)
    if weight >= 74.0:
        assert lose.energy.value == close(keep.energy.value - min(500, 0.2 * keep.energy.value))


# --- Fibre ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("body", "energy", "warned"),
    [
        # Adequate Intake, RDA 2020 Table 7.4, page 125: men 30/40/50, women 25/30/40 g/day.
        # Target is 15 g per 1000 kcal.
        pytest.param(payload(), 2108.86, False, id="man-31.6-vs-30"),
        pytest.param(payload(goal="lose"), 1687.09, True, id="man-25.3-vs-30"),
        pytest.param(payload(activity="moderate"), 2711.39, False, id="man-40.7-vs-40"),
        pytest.param(payload(activity="heavy"), 3464.56, False, id="man-52.0-vs-50"),
        pytest.param(payload(activity="heavy", goal="lose"), 2964.56, True, id="man-44.5-vs-50"),
        pytest.param(woman(), 1656.96, True, id="woman-24.9-vs-25"),
        pytest.param(woman(weight_kg=60), 1751.24, False, id="woman-26.3-vs-25"),
        pytest.param(woman(activity="moderate"), 2130.38, False, id="woman-32.0-vs-30"),
        pytest.param(woman(activity="heavy"), 2722.15, False, id="woman-40.8-vs-40"),
        pytest.param(woman(activity="heavy", goal="lose"), 2222.15, True, id="woman-33.3-vs-40"),
    ],
)
def test_fibre_below_the_adequate_intake(body, energy, warned):
    result = targets(body)
    assert has(result, FIBRE) is warned
    assert result.fibre.value == close(15 * energy / 1000)


# --- Magnesium upper limit -----------------------------------------------------------------


@pytest.mark.parametrize(
    "body",
    [payload(), woman(), woman(pregnancy_trimester=2), woman(lactation_months=3)],
)
def test_magnesium_limit_is_for_supplements_or_medicines_only(body):
    limit = targets(body).upper_limits["magnesium"]
    assert limit.value == 350  # RDA 2020 upper limit table, page 28
    assert "supplements or medicines only" in limit.unit.lower()
    assert "only" in limit.formula.lower()
    assert "supplements or medicines" in limit.formula.lower()
    assert "not from food" in limit.formula.lower()
