"""Safety rules: conditions, CKD blocking and impossible combinations."""

from itertools import combinations

import pytest
from pydantic import ValidationError

from backend.models.profile import HealthProfile
from tests.targets_helpers import payload, targets, woman

CONDITIONS = ("t2dm", "hypertension", "pcos", "ckd", "anaemia")
COMBINATIONS = [list(c) for n in range(1, 6) for c in combinations(CONDITIONS, n)]
# Everything that holds a number the user could act on, apart from the CKD information.
NUMERIC_FIELDS = {
    "bmr",
    "energy",
    "protein",
    "protein_percent_energy",
    "fat",
    "carbohydrate",
    "fibre",
    "micronutrients",
    "upper_limits",
    "bmi",
}


@pytest.mark.parametrize("conditions", COMBINATIONS, ids="+".join)
def test_every_condition_combination(conditions):
    # Female so that PCOS is a plausible member of every combination.
    body = woman(goal="lose", diet_type="vegetarian")
    baseline = targets(body | {"conditions": ["none"]})
    result = targets(body | {"conditions": conditions})

    # CKD gives energy and BMI only, with no goal adjustment; other conditions change no numbers.
    kept = NUMERIC_FIELDS
    if "ckd" in conditions:
        kept = {"bmr", "energy", "bmi"}
        baseline = targets(body | {"conditions": ["none"], "goal": "maintain"})
    assert result.model_dump(include=kept) == baseline.model_dump(include=kept)
    if "ckd" in conditions:
        assert result.carbohydrate_aim is None
        for field in ("protein", "protein_percent_energy", "fat", "carbohydrate", "fibre"):
            assert getattr(result, field) is None, field
        assert result.micronutrients == {}
        assert result.upper_limits == {}
        assert result.plan_allowed is False
        assert result.plan_blocked_reason
        assert result.ckd_protein_information
    else:
        assert result.plan_allowed is True
        assert result.plan_blocked_reason is None
        assert result.ckd_protein_information == []


def test_no_condition_is_the_default_and_allows_a_plan():
    result = targets(payload())
    assert result == targets(payload(conditions=["none"]))
    assert result.plan_allowed is True
    assert result.plan_blocked_reason is None
    assert result.ckd_protein_information == []


@pytest.mark.parametrize(
    "stage",
    [{}, {"pregnancy_trimester": 1}, {"pregnancy_trimester": 3}, {"lactation_months": 8}],
)
def test_ckd_blocks_the_plan_at_every_life_stage(stage):
    result = targets(woman(conditions=["ckd"], **stage))
    assert result.plan_allowed is False
    assert result.plan_blocked_reason
    assert result.energy.value > 0


def test_ckd_protein_ranges_are_kdoqi_information():
    # KDOQI 2020 statements 3.0.1-3.0.4, page S43, via icmr_constants.yaml external_references
    ranges = targets(payload(conditions=["ckd"])).ckd_protein_information
    assert [(r.minimum.value, r.maximum.value) for r in ranges] == [
        (0.55, 0.6),
        (0.6, 0.8),
        (1.0, 1.2),
        (1.0, 1.2),
    ]
    for item in ranges:
        for bound in (item.minimum, item.maximum):
            assert bound.source == "KDOQI 2020"
            assert bound.page == "S43"
            assert bound.unit == "g/kg body weight/day"
            assert "information" in bound.formula.lower()


@pytest.mark.parametrize("condition", CONDITIONS)
def test_none_cannot_be_combined_with_a_condition(condition):
    for conditions in (["none", condition], [condition, "none"]):
        with pytest.raises(ValidationError):
            HealthProfile(**payload(conditions=conditions))


@pytest.mark.parametrize(
    "stage",
    [{"pregnancy_trimester": 2}, {"lactation_months": 3}, {"lactation_months": 0}],
)
def test_male_pregnancy_and_lactation_are_rejected(stage):
    with pytest.raises(ValidationError):
        HealthProfile(**payload(**stage))


@pytest.mark.parametrize("months", [0, 3, 12])
def test_pregnancy_and_lactation_together_are_rejected(months):
    with pytest.raises(ValidationError):
        HealthProfile(**woman(pregnancy_trimester=2, lactation_months=months))


@pytest.mark.parametrize(
    "field",
    ["pregnant", "pregnancy_trimster", "trimester", "weight_lb", "allergies", "medications"],
)
def test_unknown_fields_are_rejected_not_silently_dropped(field):
    with pytest.raises(ValidationError):
        HealthProfile(**woman(**{field: 2}))
