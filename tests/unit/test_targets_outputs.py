"""Output shape and provenance, BMI, and micronutrients."""

from typing import Any

import pytest
import yaml

from backend.services.constants_loader import CONSTANTS_PATH
from tests.targets_helpers import MICRONUTRIENTS, payload, targets, woman

DATA = yaml.safe_load(CONSTANTS_PATH.read_text(encoding="utf-8"))
NUMBER_KEYS = {"value", "unit", "formula", "inputs", "source", "page"}

PROFILES = {
    "man": payload(),
    "woman_lose": woman(goal="lose"),
    "floored": woman(weight_kg=30, height_cm=125, goal="lose", diet_type="jain"),
    "pregnant": woman(pregnancy_trimester=3, diet_type="vegan"),
    "lactating": woman(lactation_months=7),
    "ckd": payload(conditions=["ckd", "t2dm"]),
}


def numbers_in(node: Any, path: str = "") -> list[tuple[str, dict[str, Any]]]:
    """Every TargetValue in a dumped result. Fails on a number that is not wrapped in one."""
    if isinstance(node, dict):
        if "value" in node:
            assert set(node) == NUMBER_KEYS, path
            return [(path, node)]
        return [f for k, v in node.items() for f in numbers_in(v, f"{path}.{k}")]
    if isinstance(node, list):
        return [f for i, v in enumerate(node) for f in numbers_in(v, f"{path}[{i}]")]
    assert isinstance(node, bool | str) or node is None, f"bare number at {path}: {node!r}"
    return []


@pytest.mark.parametrize("name", PROFILES)
def test_every_number_carries_its_provenance(name):
    found = numbers_in(targets(PROFILES[name]).model_dump(mode="json"))
    assert found
    for path, number in found:
        assert number["unit"], path
        assert number["formula"], path
        assert isinstance(number["inputs"], dict), path
        assert number["source"], path
        if number["source"] == "NOT FOUND":
            assert number["value"] is None, path
        elif number["source"] != "project default":
            assert number["page"], f"{path} cites {number['source']} without a page"


def test_result_carries_the_not_medical_advice_disclaimer():
    assert "not medical advice" in targets(payload()).disclaimer.lower()


# --- BMI -----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("weight", "category", "shown"),
    [
        # height 200 cm, so BMI = weight / 4
        # the category uses the unrounded BMI; the shown value is cut off, not rounded
        (73.7, "underweight", 18.4),  # 18.425
        (73.9, "underweight", 18.4),  # 18.475
        (74.0, "normal", 18.5),  # 18.5
        (91.7, "normal", 22.9),  # 22.925
        (91.9, "normal", 22.9),  # 22.975
        (92.0, "overweight", 23.0),  # 23.0
        (99.9, "overweight", 24.9),  # 24.975
        (100.0, "overweight", 25.0),  # 25.0
        (110.0, "overweight", 27.5),  # 27.5 is still overweight
        (110.1, "obese", 27.52),  # 27.525, two decimals just above 27.5
        (110.3, "obese", 27.57),  # 27.575
    ],
)
def test_bmi_categories(weight, category, shown):
    result = targets(payload(height_cm=200, weight_kg=weight))
    assert result.bmi.category == category
    assert result.bmi.bmi.value == shown


def test_bmi_cutoffs_are_each_sourced():
    cutoffs = targets(payload()).bmi.cutoffs
    assert set(cutoffs) == {"underweight_below", "overweight_from", "obese_above"}
    under = cutoffs["underweight_below"]
    over = cutoffs["overweight_from"]
    obese = cutoffs["obese_above"]
    # Dietary Guidelines for Indians 2024, pages 14, 63 and 64
    assert (under.value, under.source, under.page) == (18.5, "DGI 2024", "14")
    assert (over.value, over.source, over.page) == (23, "DGI 2024", "63")
    assert (obese.value, obese.source, obese.page) == (27.5, "DGI 2024", "64")


# --- Micronutrients ------------------------------------------------------------------------


def table_value(key: str, sex: str, state: str) -> float | None:
    matches = [
        e["value"]
        for e in DATA["constants"]
        if e["key"] == key
        and e["applies_to"] == {"sex": sex, "age_band": "adult", "physiological_state": state}
    ]
    assert len(matches) == 1, (key, sex, state)
    return matches[0]


GROUPS = [
    (payload(), "male", "none"),
    (woman(), "female", "none"),
    (woman(pregnancy_trimester=2), "female", "pregnant"),
    (woman(lactation_months=3), "female", "lactating"),
    (woman(lactation_months=9), "female", "lactating"),
]


@pytest.mark.parametrize(("body", "sex", "state"), GROUPS)
def test_nine_micronutrients_match_the_tables(body, sex, state):
    result = targets(body)
    assert set(result.micronutrients) == set(MICRONUTRIENTS)
    for nutrient, pair in result.micronutrients.items():
        for kind, target in (("ear", pair.ear), ("rda", pair.rda)):
            if state != "none" and nutrient in ("vitamin_b12", "vitamin_c"):
                # printed as an addition to the non-pregnant, non-lactating woman
                expected = table_value(f"{nutrient}_{kind}", sex, "none") + table_value(
                    f"{nutrient}_extra_{kind}", sex, state
                )
            else:
                expected = table_value(f"{nutrient}_{kind}", sex, state)
            assert target.value == pytest.approx(expected), (nutrient, kind)
        assert pair.ear.value <= pair.rda.value, nutrient


@pytest.mark.parametrize(("body", "sex", "state"), GROUPS)
def test_upper_limits_match_the_tables_and_missing_ones_are_null(body, sex, state):
    limits = targets(body).upper_limits
    assert set(MICRONUTRIENTS) <= set(limits)
    for nutrient in MICRONUTRIENTS:
        assert limits[nutrient].value == table_value(f"{nutrient}_tul", sex, state), nutrient
    assert limits["vitamin_b12"].value is None
    assert limits["fibre"].value is None


def test_magnesium_limit_says_it_is_for_supplements_only():
    # The limit (350) is below the RDA (440 for men), so the restriction must travel with it.
    assert "supplement" in targets(payload()).upper_limits["magnesium"].formula.lower()
