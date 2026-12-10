"""Carbohydrate aim and gram minimums, CKD goals and pregnancy, adjusted protein weight,
protein-quality warning, one rounding of BMI, output wording, and configured limits.
"""

import copy

import annotated_types
import pytest
import yaml
from fastapi.testclient import TestClient
from pydantic import ValidationError

from backend.main import create_app
from backend.models.profile import HealthProfile
from backend.services.constants_loader import CONSTANTS_PATH, load_constants
from backend.services.nutrition import ConstantError, Constants, compute_targets
from backend.services.nutrition.macros import fat_and_carbohydrate
from tests.auth_helpers import sign_in
from tests.targets_helpers import expected_shown_bmi, payload, targets, woman

DATA = yaml.safe_load(CONSTANTS_PATH.read_text(encoding="utf-8"))
RENAL_DIETITIAN = "renal dietitian"
PREGNANCY_ADVICE = (
    "Kidney disease in pregnancy or breastfeeding needs specialist care. "
    "Please follow your nephrologist's and obstetrician's advice."
)
STAGES = [{"pregnancy_trimester": t} for t in (1, 2, 3)] + [
    {"lactation_months": m} for m in (0, 6, 7, 12)
]
QUALITY = "good-quality protein"
DIETITIAN = "BMI is 35 or more"


def close(expected):
    return pytest.approx(expected, abs=0.1)


def has(result, phrase):
    return any(phrase.lower() in warning.lower() for warning in result.warnings)


# --- Carbohydrate aim and gram minimums ----------------------------------------------------


@pytest.mark.parametrize("body", [payload(), woman(), *(woman(**s) for s in STAGES)])
def test_carbohydrate_aim_is_given_as_information(body):
    aim = targets(body).carbohydrate_aim
    for part in ("50-55%", "DGI 2024", "page 5", "Information only"):
        assert part in aim.text
    assert [(v.value, v.source, v.page) for v in aim.values] == [
        (50, "DGI 2024", "5"),
        (55, "DGI 2024", "5"),
    ]


@pytest.mark.parametrize("body", [payload(), woman(pregnancy_trimester=2)])
def test_no_carbohydrate_aim_with_ckd(body):
    assert targets(body | {"conditions": ["ckd"]}).carbohydrate_aim is None


def split(energy, protein_g, *state):
    return fat_and_carbohydrate(energy, protein_g, load_constants(), *state)


@pytest.mark.parametrize(
    ("protein_g", "warned"),
    [
        # 1000 kcal, fat 30%: carbohydrate g = (700 - 4 x protein) / 4
        (44.9, False),  # 130.1 g
        (45.1, True),  # 129.9 g
    ],
)
def test_carbohydrate_below_130_g_warns_and_is_not_raised(protein_g, warned):
    _, carbohydrate, warnings = split(1000.0, protein_g)
    assert carbohydrate.value == pytest.approx((700 - 4 * protein_g) / 4)
    found = [w for w in warnings if w.startswith("Carbohydrate target is below")]
    assert len(found) == (1 if warned else 0)
    if warned:
        assert "100-130 g" in found[0]
        assert "page 27" in found[0]


@pytest.mark.parametrize(("energy", "warned"), [(610.0, False), (590.0, True)])
def test_fat_below_20_g_warns_and_is_not_raised(energy, warned):
    fat, _, warnings = split(energy, 20.0)
    assert fat.value == pytest.approx(0.30 * energy / 9)  # 20.3 g and 19.7 g
    found = [w for w in warnings if w.startswith("Fat target is below")]
    assert len(found) == (1 if warned else 0)
    if warned:
        assert "20 g/day" in found[0]
        assert "page 27" in found[0]


@pytest.mark.parametrize("state", ["none", "pregnant", "lactating"])
def test_split_takes_an_optional_state(state):
    assert split(2000.0, 200.0, state) == split(2000.0, 200.0)


# --- CKD -----------------------------------------------------------------------------------


@pytest.mark.parametrize("goal", ["lose", "gain"])
@pytest.mark.parametrize(
    "body",
    [payload(), woman(), woman(weight_kg=90), woman(weight_kg=30, height_cm=125)],
)
def test_ckd_takes_no_goal_adjustment(body, goal):
    kept = targets(body | {"conditions": ["ckd"], "goal": "maintain"})
    asked = targets(body | {"conditions": ["ckd"], "goal": goal})
    assert asked.energy == kept.energy
    assert has(asked, "not applied with kidney disease")
    assert not has(asked, "deficit was not applied")


@pytest.mark.parametrize("conditions", [["ckd"], ["ckd", "t2dm"]], ids="+".join)
@pytest.mark.parametrize("stage", STAGES)
def test_ckd_in_pregnancy_or_lactation(stage, conditions):
    result = targets(woman(conditions=conditions, **stage))
    assert result.ckd_protein_information == []
    assert result.ckd_information_note is None
    assert result.plan_allowed is False
    assert PREGNANCY_ADVICE in result.plan_blocked_reason
    assert PREGNANCY_ADVICE in result.warnings[0]
    assert RENAL_DIETITIAN not in result.model_dump_json()


@pytest.mark.parametrize("conditions", [["ckd"], ["ckd", "t2dm"]], ids="+".join)
def test_ckd_ranges_carry_their_scope_note(conditions):
    result = targets(payload(conditions=conditions))
    assert result.ckd_protein_information
    note = result.ckd_information_note
    assert "KDOQI" in note
    assert "metabolically stable adults under clinical care" in note
    assert "not one of" in note and "ICMR sources" in note


@pytest.mark.parametrize("body", [payload(), woman(conditions=["t2dm"]), woman()])
def test_no_ckd_note_without_ckd(body):
    assert targets(body).ckd_information_note is None


def test_ckd_in_pregnancy_over_the_api():
    with TestClient(create_app(startup_check=lambda: None)) as client:
        sign_in(client)
        body = woman(conditions=["ckd"], pregnancy_trimester=2)
        data = client.post("/api/targets", json=body).json()
    assert data["ckd_protein_information"] == []
    assert data["ckd_information_note"] is None
    assert data["carbohydrate_aim"] is None
    assert PREGNANCY_ADVICE in data["warnings"][0]


# --- Capped protein weight and the dietitian warning ---------------------------------------


@pytest.mark.parametrize(
    ("weight", "capped"),
    [
        # 160 cm: the cap is 27.5 x 1.6^2 = 70.4 kg
        (70.3, False),
        (70.4, False),
        (70.5, True),
        (150.0, True),
    ],
)
@pytest.mark.parametrize(("diet", "per_kg"), [("non_vegetarian", 0.83), ("vegan", 1.0)])
@pytest.mark.parametrize(
    ("stage", "extra"),
    [({}, 0.0), ({"pregnancy_trimester": 3}, 22.0), ({"lactation_months": 8}, 13.2)],
)
def test_protein_weight_above_bmi_27_5(weight, capped, diet, per_kg, stage, extra):
    result = targets(woman(weight_kg=weight, diet_type=diet, **stage))
    used = 70.4 if capped else weight
    assert result.protein.value == close(per_kg * used + extra)
    assert result.protein.inputs["protein_weight_kg"] == pytest.approx(used)
    if capped:
        assert result.protein.source.startswith("project default")
    # energy stays on actual weight
    assert result.bmr.value == close((14.8 * weight + 486.6) * 0.91)


@pytest.mark.parametrize(
    ("weight", "warned"),
    [
        # 200 cm: BMI = weight / 4
        (139.7, False),  # 34.925
        (139.9, False),  # 34.975, shown as 35.0
        (140.0, True),
        (200.0, True),
    ],
)
@pytest.mark.parametrize(
    "extra",
    [{}, {"conditions": ["ckd"]}, {"pregnancy_trimester": 2}, {"lactation_months": 3}],
)
def test_dietitian_warning_from_bmi_35(weight, warned, extra):
    result = targets(woman(height_cm=200, weight_kg=weight, **extra))
    assert has(result, DIETITIAN) is warned


# --- Protein quality in pregnancy and lactation --------------------------------------------


@pytest.mark.parametrize("stage", STAGES)
@pytest.mark.parametrize(
    ("diet", "warned"),
    [
        ("vegetarian", True),
        ("vegan", True),
        ("jain", True),
        ("eggetarian", False),
        ("non_vegetarian", False),
    ],
)
def test_protein_quality_warning(stage, diet, warned):
    result = targets(woman(diet_type=diet, **stage))
    assert has(result, QUALITY) is warned
    assert has(result, "pulses with cereals at each meal") is warned
    assert not has(targets(woman(diet_type=diet, conditions=["ckd"], **stage)), QUALITY)
    assert not has(targets(woman(diet_type=diet)), QUALITY)


# --- Rules use the unrounded BMI; only the shown value is cut off --------------------------


@pytest.mark.parametrize("height", [150, 163, 170, 187])
@pytest.mark.parametrize("cutoff", [16.0, 18.5, 23.0, 27.5, 35.0])
def test_rules_use_the_unrounded_bmi(height, cutoff):
    centre = round(cutoff * (height / 100) ** 2, 1)
    for step in range(-4, 5):
        weight = round(centre + step / 10, 1)
        body = woman(height_cm=height, weight_kg=weight)
        lose = targets(body | {"goal": "lose"})
        gain = targets(body | {"goal": "gain"})
        bmi = weight / (height / 100) ** 2
        assert lose.bmi.bmi.value == expected_shown_bmi(height, weight)

        expected = (
            "underweight"
            if bmi < 18.5
            else "normal"
            if bmi < 23
            else "overweight"
            if bmi <= 27.5
            else "obese"
        )
        assert lose.bmi.category == expected, (weight, bmi)
        assert has(lose, "weight loss may not be needed") is (18.5 <= bmi < 23), bmi
        assert has(lose, "BMI is in the underweight range") is (bmi < 18.5), bmi
        assert has(gain, "weight gain is not advisable") is (bmi >= 23), bmi
        assert has(lose, "BMI is below 16") is (bmi < 16), bmi
        assert has(lose, DIETITIAN) is (bmi >= 35), bmi
        assert lose.plan_allowed is (16 <= bmi < 35), bmi
        used = lose.protein.inputs["protein_weight_kg"]
        assert (used != weight) is (bmi > 27.5), bmi


# --- Wording and sources -------------------------------------------------------------------

GROUPS = [payload(), woman(), woman(pregnancy_trimester=2), woman(lactation_months=3)]


@pytest.mark.parametrize("body", GROUPS)
def test_vitamin_a_unit_and_vitamin_d_caveat(body):
    micronutrients = targets(body).micronutrients
    for kind in ("ear", "rda"):
        assert getattr(micronutrients["vitamin_a"], kind).unit == "ug RAE/day"
        assert "sun exposure" in getattr(micronutrients["vitamin_d"], kind).formula


@pytest.mark.parametrize("body", GROUPS)
def test_iron_caveat_is_for_pregnancy_only(body):
    iron = targets(body).micronutrients["iron"]
    for target in (iron.ear, iron.rda):
        assert ("12 kg" in target.formula) is ("pregnancy_trimester" in body)


def test_protein_share_source_says_it_is_calculated():
    assert targets(payload()).protein_percent_energy.source.startswith("calculated")


def test_rda_visible_fat_entries_are_renamed_and_flagged_conflict():
    keys = [e["key"] for e in DATA["constants"]]
    assert "visible_fat_limit_rda2020" not in keys
    entries = [e for e in DATA["constants"] if e["key"] == "visible_fat_rda2020"]
    assert entries
    assert all(e.get("status") == "conflict" for e in entries)
    with pytest.raises(ConstantError):
        load_constants().get("visible_fat_rda2020", sex="female", activity="sedentary")


# --- Limits held in project_defaults -------------------------------------------------------

DEFAULTS = {e["key"]: e["value"] for e in DATA["project_defaults"] if "sex" not in e}
RANGE_FIELDS = (
    "height_cm",
    "weight_kg",
    "waist_cm",
    "pregnancy_trimester",
    "lactation_months",
)


def model_limits(field):
    metadata = HealthProfile.model_fields[field].metadata
    low = [m.ge for m in metadata if isinstance(m, annotated_types.Ge)]
    high = [m.le for m in metadata if isinstance(m, annotated_types.Le)]
    assert len(low) == 1 and len(high) == 1, field
    return low[0], high[0]


def test_every_input_range_entry_is_checked():
    listed = {k for k in DEFAULTS if k.startswith("input_range_")}
    assert listed == {f"input_range_{field}" for field in RANGE_FIELDS}


@pytest.mark.parametrize("field", RANGE_FIELDS)
def test_input_range_matches_the_model(field):
    entry = DEFAULTS[f"input_range_{field}"]
    assert model_limits(field) == (entry["minimum"], entry["maximum"])
    for value in (entry["minimum"], entry["maximum"]):
        HealthProfile(**woman(**{field: value}))
    for value in (entry["minimum"] - 1, entry["maximum"] + 1):
        with pytest.raises(ValidationError):
            HealthProfile(**woman(**{field: value}))


def test_age_limits_match_the_model():
    assert model_limits("age") == (DEFAULTS["minimum_age"], DEFAULTS["maximum_age"])


def changed_constants(key, value):
    data = copy.deepcopy(DATA)
    (entry,) = [e for e in data["project_defaults"] if e["key"] == key]
    entry["value"] = value
    return Constants(data)


def test_older_bmr_band_age_is_read_from_project_defaults():
    constants = changed_constants("bmr_older_band_from_age", 35)
    result = compute_targets(HealthProfile(**payload(age=32)), constants)
    assert result.bmr.value == close((15.1 * 65 + 692.2) * 0.90)  # 18-29 equation


@pytest.mark.parametrize(("key", "value"), [("minimum_age", 26), ("maximum_age", 24)])
def test_age_bounds_are_read_from_project_defaults(key, value):
    with pytest.raises(ValueError, match="only ages"):
        compute_targets(HealthProfile(**payload(age=25)), changed_constants(key, value))


def test_lactation_split_month_is_read_from_project_defaults():
    constants = changed_constants("lactation_early_period_last_month", 3)
    result = compute_targets(HealthProfile(**woman(lactation_months=4)), constants)
    assert result.energy.value == close((14.8 * 55 + 486.6) * 0.91 * 1.4 + 520)
