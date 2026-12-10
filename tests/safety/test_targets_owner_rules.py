"""CKD output, per-kg protein, the macronutrient split, waist warnings and project defaults."""

import pytest
import yaml
from fastapi.testclient import TestClient

from backend.main import create_app
from backend.services.constants_loader import CONSTANTS_PATH, load_constants
from backend.services.nutrition.macros import fat_and_carbohydrate
from tests.auth_helpers import sign_in
from tests.targets_helpers import payload, targets, woman

ADVICE = "Please follow your nephrologist's or renal dietitian's advice."
PREGNANCY_ADVICE = (
    "Kidney disease in pregnancy or breastfeeding needs specialist care. "
    "Please follow your nephrologist's and obstetrician's advice."
)
WITHHELD = ("protein", "protein_percent_energy", "fat", "carbohydrate", "fibre")
VEGETARIAN_TYPES = ["vegetarian", "vegan", "jain", "eggetarian"]
MACRO = "Macronutrient check"
WAIST = "Waist above"
DATA = yaml.safe_load(CONSTANTS_PATH.read_text(encoding="utf-8"))


def close(expected):
    return pytest.approx(expected, abs=0.1)


def macro_warnings(warnings):
    return [w for w in warnings if w.startswith(MACRO)]


# --- CKD: energy and BMI only --------------------------------------------------------------

CKD_BODIES = {
    "man": payload(),
    "woman_lose_vegan": woman(goal="lose", diet_type="vegan"),
    "floored": woman(weight_kg=30, height_cm=125),
    "heavy_vegetarian": woman(age=45, weight_kg=250, diet_type="vegetarian"),
    "pregnant": woman(pregnancy_trimester=3),
    "lactating": woman(lactation_months=3),
}


@pytest.mark.parametrize("name", CKD_BODIES)
def test_ckd_gives_energy_and_bmi_only(name):
    body = CKD_BODIES[name]
    usual = targets(body | {"goal": "maintain"})  # CKD takes no goal adjustment
    result = targets(body | {"conditions": ["ckd"]})
    staged = "pregnancy_trimester" in body or "lactation_months" in body
    advice = PREGNANCY_ADVICE if staged else ADVICE

    assert (result.bmr, result.energy, result.bmi) == (usual.bmr, usual.energy, usual.bmi)
    for field in WITHHELD:
        assert getattr(result, field) is None, field
    assert result.micronutrients == {}
    assert result.upper_limits == {}
    assert result.plan_allowed is False
    assert advice in result.plan_blocked_reason
    assert advice in result.warnings[0]
    assert bool(result.ckd_protein_information) is not staged
    # no warning may talk about a target that is not shown
    assert not macro_warnings(result.warnings)
    assert not any("fibre target" in w.lower() for w in result.warnings)


def test_ckd_response_over_the_api():
    with TestClient(create_app(startup_check=lambda: None)) as client:
        sign_in(client)
        data = client.post("/api/targets", json=payload(conditions=["ckd"])).json()
    for field in WITHHELD:
        assert data[field] is None, field
    assert data["micronutrients"] == {}
    assert data["upper_limits"] == {}
    assert data["energy"]["value"] > 0
    assert data["bmi"]["bmi"]["value"] > 0
    assert data["plan_allowed"] is False
    assert any(ADVICE in w for w in data["warnings"])


# --- Protein -------------------------------------------------------------------------------


@pytest.mark.parametrize("sex", ["male", "female"])
@pytest.mark.parametrize("activity", ["sedentary", "heavy"])
@pytest.mark.parametrize("goal", ["lose", "maintain", "gain"])
def test_protein_does_not_depend_on_energy(sex, activity, goal):
    body = payload(sex=sex, activity=activity, goal=goal, weight_kg=65)
    assert targets(body).protein.value == close(0.83 * 65)
    assert targets(body | {"diet_type": "jain"}).protein.value == close(65.0)


@pytest.mark.parametrize("diet", VEGETARIAN_TYPES)
@pytest.mark.parametrize(
    ("stage", "extra"),
    [
        ({}, 0.0),
        ({"pregnancy_trimester": 1}, 0.5),
        ({"pregnancy_trimester": 2}, 9.5),
        ({"pregnancy_trimester": 3}, 22.0),
        ({"lactation_months": 6}, 16.9),
        ({"lactation_months": 7}, 13.2),
    ],
)
def test_vegetarian_protein_with_life_stage_additions(diet, stage, extra):
    protein = targets(woman(diet_type=diet, **stage)).protein
    assert protein.value == close(55 * 1.0 + extra)
    assert protein.source.startswith("project default")


def test_protein_share_is_reported_for_information():
    # 53.95 g x 4 / 2108.86 kcal = 10.23%
    result = targets(payload())
    share = result.protein_percent_energy
    assert share.value == close(0.83 * 65 * 4 / ((15.1 * 65 + 692.2) * 0.90 * 1.4) * 100)
    assert share.unit == "percent of energy"
    assert "information only" in share.formula
    assert share.source and share.page


# --- Fat and carbohydrate ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("protein_g", "fat_percent", "carb_percent", "warned"),
    [
        # 2000 kcal, so protein share = protein_g / 5 percent
        (24.5, 30, 65.1, True),
        (25.0, 30, 65.0, False),  # 5%
        (50.0, 30, 60.0, False),
        (74.5, 30, 55.1, False),
        (75.0, 30, 55.0, False),  # 15%
        (100.0, 30, 50.0, False),  # 20%: fat starts to give way above this
        (125.0, 25, 50.0, False),
        (140.0, 22, 50.0, False),
        (150.0, 20, 50.0, False),  # 30%: fat at its floor
        (150.5, 20, 49.9, False),
        (175.0, 20, 45.0, False),  # 35%
        (175.5, 20, 44.9, True),
        (200.0, 20, 40.0, True),
    ],
)
def test_split_and_macronutrient_check(protein_g, fat_percent, carb_percent, warned):
    fat, carbohydrate, warnings = fat_and_carbohydrate(2000.0, protein_g, load_constants())
    assert fat.value * 9 / 2000 * 100 == pytest.approx(fat_percent)
    assert carbohydrate.value * 4 / 2000 * 100 == pytest.approx(carb_percent)
    assert protein_g * 4 + fat.value * 9 + carbohydrate.value * 4 == pytest.approx(2000)
    assert bool(macro_warnings(warnings)) is warned


def test_low_protein_share_gives_30_percent_fat_without_a_warning():
    # carbohydrate 59.8% is above the DGI aim but inside 45-65%
    energy = (15.1 * 65 + 692.2) * 0.90 * 1.4
    result = targets(payload())
    assert result.fat.value == close(energy * 0.30 / 9)
    assert result.carbohydrate.value == close((energy * 0.70 - 0.83 * 65 * 4) / 4)
    assert not macro_warnings(result.warnings)


def test_very_heavy_vegetarian_gets_adjusted_protein_and_30_percent_fat():
    # woman 45 y, 250 kg, 160 cm vegetarian, lose: protein 27.5 x 1.6^2 = 70.4 g
    energy = (8.1 * 250 + 845.6) * 0.91 * 1.4 - 500
    protein = 27.5 * 1.6**2
    result = targets(woman(age=45, weight_kg=250, diet_type="vegetarian", goal="lose"))
    assert result.protein.value == close(protein)
    assert result.fat.value == close(energy * 0.30 / 9)
    assert result.carbohydrate.value == close((energy * 0.70 - protein * 4) / 4)
    assert not macro_warnings(result.warnings)


def test_no_57_percent_default_remains():
    keys = [entry["key"] for entry in DATA["project_defaults"]]
    assert "carbohydrate_default_percent" not in keys
    assert "protein_min_percent_energy" not in keys


# --- BMI source ----------------------------------------------------------------------------


@pytest.mark.parametrize("weight", [45, 65, 75, 100])
def test_misra_2009_appears_nowhere(weight):
    assert "misra" not in targets(payload(weight_kg=weight)).model_dump_json().lower()
    assert "misra" not in CONSTANTS_PATH.read_text(encoding="utf-8").lower()


# --- Waist ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("body", "warned"),
    [
        # DGI 2024 page 64: above 90 cm for men and 80 cm for women
        (payload(), False),
        (payload(waist_cm=89.9), False),
        (payload(waist_cm=90), False),
        (payload(waist_cm=90.1), True),
        (payload(waist_cm=200), True),
        (woman(), False),
        (woman(waist_cm=80), False),
        (woman(waist_cm=80.1), True),
        (woman(waist_cm=85), True),
        (payload(waist_cm=85), False),
        (woman(waist_cm=81, lactation_months=3), True),
        (woman(waist_cm=80, lactation_months=3), False),
        (woman(waist_cm=120, pregnancy_trimester=1), False),
        (woman(waist_cm=120, pregnancy_trimester=3), False),
    ],
)
def test_waist_warning(body, warned):
    found = [w for w in targets(body).warnings if w.startswith(WAIST)]
    assert len(found) == (1 if warned else 0)
    if warned:
        cutoff = 90 if body["sex"] == "male" else 80
        assert f"{cutoff} cm" in found[0]
        assert "DGI 2024" in found[0]
        assert "page 64" in found[0]


@pytest.mark.parametrize(
    "body",
    [payload(), woman(goal="lose"), woman(lactation_months=3), woman(pregnancy_trimester=2)],
)
def test_waist_changes_no_numbers(body):
    measured = targets(body | {"waist_cm": 150})
    assert measured.model_dump(exclude={"warnings"}) == targets(body).model_dump(
        exclude={"warnings"}
    )


# --- Project defaults ----------------------------------------------------------------------


def test_every_project_default_has_a_one_line_reason():
    assert DATA["project_defaults"]
    for entry in DATA["project_defaults"]:
        reason = entry.get("reason")
        assert isinstance(reason, str) and reason.strip(), entry["key"]
        assert "\n" not in reason.strip(), entry["key"]
