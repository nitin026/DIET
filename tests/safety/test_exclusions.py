"""Dish exclusion safety tests: allergies, diets, fasts, conditions, sodium, rules file."""

import pytest
import yaml
from pydantic import ValidationError

from backend.models.exclusion import DietPattern, ExclusionProfile
from backend.models.food import Allergen, Dish, DishTags, MealSlot, Region
from backend.models.profile import Condition
from backend.services import food_db
from backend.services.exclusions import (
    RULES_PATH,
    RulesError,
    check_dish,
    codes_not_in,
    load_rules,
)
from backend.services.food_db import allergen_risks, derive_tags, load_food_db

DB = load_food_db()
DISH_IDS = [dish.id for dish in DB.dishes()]
L, S, B, D = MealSlot.LUNCH, MealSlot.SNACK, MealSlot.BREAKFAST, MealSlot.DINNER


# --- helpers -----------------------------------------------------------------------------------


def make(ingredients, *, slots=(L,), **tag_overrides) -> Dish:
    """A synthetic dish whose tags honestly follow its ingredients, except where overridden."""
    tags = derive_tags(ingredients) | {"region": Region.PAN_INDIA, "meal_slot": slots}
    return Dish(
        id="synthetic",
        name="Synthetic dish",
        category="rice_dish",
        ingredients=ingredients,
        tags=DishTags(**(tags | tag_overrides)),
    )


def profile(diet="non_vegetarian", allergens=(), fasting=(), conditions=("none",)):
    return ExclusionProfile(
        diet=diet,
        allergens=frozenset(allergens),
        fasting=frozenset(fasting),
        conditions=tuple(conditions),
    )


def rules_of(result) -> set[str]:
    return {reason.rule for reason in result.reasons}


def c(case_id, ingredients, prof, allowed, rules=(), tags=None):
    return pytest.param(ingredients, prof, allowed, frozenset(rules), tags or {}, id=case_id)


def allergy(name, **extra):
    return {"allergens": [name], **extra}


RICE = {"A015": 60}

CASES = [
    # --- allergies, obvious and hidden
    c("peanut-groundnut", {"A015": 60, "H012": 10}, allergy("peanut"), False, {"allergy:peanut"}),
    c(
        "peanut-unspecified-oil",
        {"A015": 60, "X_OIL": 5},
        allergy("peanut"),
        False,
        {"allergy:peanut"},
    ),
    c(
        "sesame-unspecified-oil",
        {"A015": 60, "X_OIL": 5},
        allergy("sesame"),
        False,
        {"allergy:sesame"},
    ),
    c(
        "mustard-unspecified-oil",
        {"A015": 60, "X_OIL": 5},
        allergy("mustard"),
        False,
        {"allergy:mustard"},
    ),
    c("soy-unspecified-oil", {"A015": 60, "X_OIL": 5}, allergy("soy"), False, {"allergy:soy"}),
    c("tree-nuts-oil-is-fine", {"A015": 60, "X_OIL": 5}, allergy("tree_nuts"), True),
    c("peanut-allergy-cashew-is-fine", {"A015": 60, "H005": 10}, allergy("peanut"), True),
    c("milk-hidden-in-ghee", {"A015": 60, "X_GHEE": 5}, allergy("milk"), False, {"allergy:milk"}),
    c("milk-hidden-in-curd", {"X_CURD": 100}, allergy("milk"), False, {"allergy:milk"}),
    c("milk-paneer", {"L003": 50, "D061": 50}, allergy("milk"), False, {"allergy:milk"}),
    c("milk-khoa", {"L004": 30}, allergy("milk"), False, {"allergy:milk"}),
    c("milk-whole", {"L002": 150}, allergy("milk"), False, {"allergy:milk"}),
    c("milk-allergy-plain-rice", RICE, allergy("milk"), True),
    c("milk-allergy-dal-tomato", {"B010": 30, "D076": 20}, allergy("milk"), True),
    c(
        "gluten-hing-compounded-with-wheat",
        {"D007": 100, "G019": 0.3},
        allergy("gluten"),
        False,
        {"allergy:gluten"},
    ),
    c("gluten-atta", {"A019": 60}, allergy("gluten"), False, {"allergy:gluten"}),
    c("gluten-maida", {"A018": 60}, allergy("gluten"), False, {"allergy:gluten"}),
    c("gluten-semolina", {"A022": 50}, allergy("gluten"), False, {"allergy:gluten"}),
    c("gluten-vermicelli", {"A024": 50}, allergy("gluten"), False, {"allergy:gluten"}),
    c("gluten-barley", {"A004": 50}, allergy("gluten"), False, {"allergy:gluten"}),
    c("gluten-allergy-rice", RICE, allergy("gluten"), True),
    c("gluten-allergy-jowar", {"A005": 60}, allergy("gluten"), True),
    c("egg-allergy-egg", {"M001": 100}, allergy("egg"), False, {"allergy:egg"}),
    c("egg-allergy-paneer-is-fine", {"L003": 50}, allergy("egg"), True),
    c("fish-allergy-rohu", {"S006": 120}, allergy("fish"), False, {"allergy:fish"}),
    c("fish-allergy-mackerel", {"P034": 120}, allergy("fish"), False, {"allergy:fish"}),
    c("fish-allergy-prawn-is-fine", {"Q007": 120}, allergy("fish"), True),
    c(
        "crustacean-allergy-prawn",
        {"Q007": 120},
        allergy("crustacean"),
        False,
        {"allergy:crustacean"},
    ),
    c("crustacean-allergy-fish-is-fine", {"P034": 120}, allergy("crustacean"), True),
    c("mollusc-allergy-oyster", {"Q006": 100}, allergy("mollusc"), False, {"allergy:mollusc"}),
    c("mollusc-allergy-clam", {"R001": 100}, allergy("mollusc"), False, {"allergy:mollusc"}),
    c("mollusc-allergy-prawn-is-fine", {"Q007": 120}, allergy("mollusc"), True),
    c("tree-nuts-cashew", {"H005": 10}, allergy("tree_nuts"), False, {"allergy:tree_nuts"}),
    c("tree-nuts-almond", {"H001": 10}, allergy("tree_nuts"), False, {"allergy:tree_nuts"}),
    c("tree-nuts-coconut-is-fine", {"H007": 10, "A015": 60}, allergy("tree_nuts"), True),
    c("mustard-seed", {"H013": 1, "A015": 60}, allergy("mustard"), False, {"allergy:mustard"}),
    c("mustard-leaves", {"C026": 150}, allergy("mustard"), False, {"allergy:mustard"}),
    c("soy-bean", {"B024": 30}, allergy("soy"), False, {"allergy:soy"}),
    c("sesame-seeds", {"H009": 5, "A015": 60}, allergy("sesame"), False, {"allergy:sesame"}),
    c(
        "two-allergies-two-reasons",
        {"A015": 60, "H012": 10, "X_GHEE": 5},
        {"allergens": ["peanut", "milk"]},
        False,
        {"allergy:peanut", "allergy:milk"},
    ),
    c(
        "tag-lists-allergen-ingredients-do-not",
        RICE,
        allergy("gluten"),
        False,
        {"allergy:gluten"},
        {"allergens": (Allergen.GLUTEN,)},
    ),
    c(
        "tag-may-contain-peanut",
        RICE,
        allergy("peanut"),
        False,
        {"allergy:peanut"},
        {"may_contain": (Allergen.PEANUT,)},
    ),
    c(
        "may-contain-other-allergen-is-fine",
        RICE,
        allergy("peanut"),
        True,
        (),
        {"may_contain": (Allergen.GLUTEN,)},
    ),
    # --- diets
    c("vegetarian-chicken", {"N002": 100}, {"diet": "vegetarian"}, False, {"diet:vegetarian"}),
    c("vegetarian-egg", {"M001": 100}, {"diet": "vegetarian"}, False, {"diet:vegetarian"}),
    c("vegetarian-fish", {"S006": 100}, {"diet": "vegetarian"}, False, {"diet:vegetarian"}),
    c("vegetarian-paneer", {"L003": 60, "D061": 50}, {"diet": "vegetarian"}, True),
    c("vegetarian-ghee", {"A015": 60, "X_GHEE": 5}, {"diet": "vegetarian"}, True),
    c("eggetarian-egg", {"M001": 100, "X_SALT": 0.5}, {"diet": "eggetarian"}, True),
    c("eggetarian-chicken", {"N002": 100}, {"diet": "eggetarian"}, False, {"diet:eggetarian"}),
    c("eggetarian-fish", {"S006": 100}, {"diet": "eggetarian"}, False, {"diet:eggetarian"}),
    c("eggetarian-paneer", {"L003": 60}, {"diet": "eggetarian"}, True),
    c("vegan-ghee", {"A015": 60, "X_GHEE": 5}, {"diet": "vegan"}, False, {"diet:vegan"}),
    c("vegan-curd", {"A015": 45, "X_CURD": 100}, {"diet": "vegan"}, False, {"diet:vegan"}),
    c("vegan-milk", {"L002": 150}, {"diet": "vegan"}, False, {"diet:vegan"}),
    c("vegan-paneer", {"L003": 60, "D061": 50}, {"diet": "vegan"}, False, {"diet:vegan"}),
    c("vegan-egg", {"M001": 100}, {"diet": "vegan"}, False, {"diet:vegan"}),
    c("vegan-plant-dish", {"B010": 30, "A015": 40, "X_OIL": 5}, {"diet": "vegan"}, True),
    c("jain-potato", {"F006": 100}, {"diet": "jain"}, False, {"diet:jain"}),
    c("jain-carrot", {"F002": 80}, {"diet": "jain"}, False, {"diet:jain"}),
    c("jain-beetroot", {"F001": 100}, {"diet": "jain"}, False, {"diet:jain"}),
    c("jain-sweet-potato", {"F013": 100}, {"diet": "jain"}, False, {"diet:jain"}),
    c("jain-onion", {"A015": 60, "G017": 20}, {"diet": "jain"}, False, {"diet:jain"}),
    c("jain-garlic", {"A015": 60, "G011": 3}, {"diet": "jain"}, False, {"diet:jain"}),
    c("jain-spring-onion", {"D058": 30}, {"diet": "jain"}, False, {"diet:jain"}),
    c("jain-ginger", {"B010": 30, "G014": 3}, {"diet": "jain"}, False, {"diet:jain"}),
    c("jain-mango-ginger", {"D007": 100, "G015": 3}, {"diet": "jain"}, False, {"diet:jain"}),
    c("jain-mushroom", {"J001": 100}, {"diet": "jain"}, False, {"diet:jain"}),
    c("jain-brinjal", {"D031": 150}, {"diet": "jain"}, False, {"diet:jain"}),
    c("jain-toddy", {"K001": 100}, {"diet": "jain"}, False, {"diet:jain"}),
    c("jain-egg", {"M001": 100}, {"diet": "jain"}, False, {"diet:jain"}),
    c("jain-clean-dish", {"A015": 60, "X_GHEE": 5, "G025": 2, "D007": 100}, {"diet": "jain"}, True),
    c("sattvic-onion", {"A015": 60, "G017": 20}, {"diet": "sattvic"}, False, {"diet:sattvic"}),
    c("sattvic-garlic", {"A015": 60, "G011": 3}, {"diet": "sattvic"}, False, {"diet:sattvic"}),
    c("sattvic-mushroom", {"J001": 100}, {"diet": "sattvic"}, False, {"diet:sattvic"}),
    c("sattvic-egg", {"M001": 100}, {"diet": "sattvic"}, False, {"diet:sattvic"}),
    c("sattvic-chicken", {"N002": 100}, {"diet": "sattvic"}, False, {"diet:sattvic"}),
    c(
        "sattvic-potato-ghee-ginger-milk",
        {"F006": 100, "X_GHEE": 5, "G014": 3, "L002": 100},
        {"diet": "sattvic"},
        True,
    ),
    c("halal-pork", {"O048": 100}, {"diet": "halal"}, False, {"diet:halal"}),
    c(
        "halal-pork-mixed-with-chicken",
        {"N002": 100, "O048": 50},
        {"diet": "halal"},
        False,
        {"diet:halal"},
    ),
    c("halal-toddy", {"K001": 100}, {"diet": "halal"}, False, {"diet:halal"}),
    c("halal-chicken-passes", {"N002": 100}, {"diet": "halal"}, True),
    c("halal-fish-passes", {"S006": 100}, {"diet": "halal"}, True),
    c("halal-vegetable-dish", {"F006": 100}, {"diet": "halal"}, True),
    c("pescatarian-fish", {"S006": 120}, {"diet": "pescatarian"}, True),
    c("pescatarian-prawn", {"Q007": 120}, {"diet": "pescatarian"}, True),
    c("pescatarian-egg", {"M001": 100}, {"diet": "pescatarian"}, True),
    c("pescatarian-paneer", {"L003": 60}, {"diet": "pescatarian"}, True),
    c("pescatarian-chicken", {"N002": 100}, {"diet": "pescatarian"}, False, {"diet:pescatarian"}),
    c("pescatarian-mutton", {"O003": 100}, {"diet": "pescatarian"}, False, {"diet:pescatarian"}),
    c("pescatarian-pork", {"O048": 100}, {"diet": "pescatarian"}, False, {"diet:pescatarian"}),
    c("non-vegetarian-pork-is-fine", {"O048": 100}, {"diet": "non_vegetarian"}, True),
    # --- tags and ingredients disagree: rejected whichever is wrong
    c(
        "jain-tag-false-on-clean-dish",
        RICE,
        {"diet": "jain"},
        False,
        {"diet:jain"},
        {"jain": False},
    ),
    c(
        "jain-tag-true-on-potato",
        {"F006": 100},
        {"diet": "jain"},
        False,
        {"diet:jain"},
        {"jain": True},
    ),
    c(
        "onion-garlic-tag-on-clean-dish-sattvic",
        RICE,
        {"diet": "sattvic"},
        False,
        {"diet:sattvic"},
        {"contains_onion_garlic": True},
    ),
    c(
        "onion-garlic-tag-false-on-onion-jain",
        {"G017": 20, "D007": 100},
        {"diet": "jain"},
        False,
        {"diet:jain"},
        {"contains_onion_garlic": False, "jain": True},
    ),
    c(
        "veg-tag-false-on-rice",
        RICE,
        {"diet": "vegetarian"},
        False,
        {"diet:vegetarian"},
        {"veg": False},
    ),
    c(
        "egg-tag-on-veg-ingredients",
        RICE,
        {"diet": "vegetarian"},
        False,
        {"diet:vegetarian"},
        {"contains_egg": True},
    ),
    c(
        "veg-tag-true-on-chicken",
        {"N002": 100},
        {"diet": "vegetarian"},
        False,
        {"diet:vegetarian"},
        {"veg": True},
    ),
    c("vegan-tag-false-on-rice", RICE, {"diet": "vegan"}, False, {"diet:vegan"}, {"vegan": False}),
    c(
        "vegan-tag-true-on-ghee",
        {"A015": 60, "X_GHEE": 5},
        {"diet": "vegan"},
        False,
        {"diet:vegan"},
        {"vegan": True},
    ),
    # --- fasting
    c(
        "navratri-rice",
        {"A015": 60, "F006": 100},
        {"fasting": ["navratri"]},
        False,
        {"fasting:navratri"},
    ),
    c(
        "navratri-wheat",
        {"A019": 60, "F006": 100},
        {"fasting": ["navratri"]},
        False,
        {"fasting:navratri"},
    ),
    c("navratri-ragi", {"A010": 40}, {"fasting": ["navratri"]}, False, {"fasting:navratri"}),
    c(
        "navratri-common-salt",
        {"F006": 100, "X_SALT": 1},
        {"fasting": ["navratri"]},
        False,
        {"fasting:navratri"},
    ),
    c(
        "navratri-onion",
        {"F006": 100, "G017": 20},
        {"fasting": ["navratri"]},
        False,
        {"fasting:navratri"},
    ),
    c("navratri-egg", {"M001": 100}, {"fasting": ["navratri"]}, False, {"fasting:navratri"}),
    c("navratri-chicken", {"N002": 100}, {"fasting": ["navratri"]}, False, {"fasting:navratri"}),
    c(
        "navratri-veg-tag-false",
        {"E001": 100},
        {"fasting": ["navratri"]},
        False,
        {"fasting:navratri"},
        {"veg": False},
    ),
    c(
        "navratri-potato-ghee-curd",
        {"F006": 100, "X_GHEE": 5, "X_CURD": 100},
        {"fasting": ["navratri"]},
        True,
    ),
    c(
        "navratri-sweet-potato-milk-sugar",
        {"F013": 150, "X_SUGAR": 5, "L002": 100},
        {"fasting": ["navratri"]},
        True,
    ),
    c("ekadashi-rice", {"A015": 60}, {"fasting": ["ekadashi"]}, False, {"fasting:ekadashi"}),
    c("ekadashi-wheat", {"A019": 60}, {"fasting": ["ekadashi"]}, False, {"fasting:ekadashi"}),
    c(
        "ekadashi-moong-dal",
        {"B010": 30, "F006": 50},
        {"fasting": ["ekadashi"]},
        False,
        {"fasting:ekadashi"},
    ),
    c(
        "ekadashi-besan",
        {"B001": 50, "F006": 50},
        {"fasting": ["ekadashi"]},
        False,
        {"fasting:ekadashi"},
    ),
    c("ekadashi-green-peas", {"D061": 60}, {"fasting": ["ekadashi"]}, False, {"fasting:ekadashi"}),
    c(
        "ekadashi-french-beans",
        {"D049": 100},
        {"fasting": ["ekadashi"]},
        False,
        {"fasting:ekadashi"},
    ),
    c("ekadashi-rajma", {"B020": 45}, {"fasting": ["ekadashi"]}, False, {"fasting:ekadashi"}),
    c("ekadashi-soybean", {"B024": 30}, {"fasting": ["ekadashi"]}, False, {"fasting:ekadashi"}),
    c(
        "ekadashi-onion",
        {"F006": 100, "G017": 20},
        {"fasting": ["ekadashi"]},
        False,
        {"fasting:ekadashi"},
    ),
    c("ekadashi-egg", {"M001": 100}, {"fasting": ["ekadashi"]}, False, {"fasting:ekadashi"}),
    c(
        "ekadashi-allows-salt",
        {"F006": 100, "X_SALT": 1, "X_GHEE": 5},
        {"fasting": ["ekadashi"]},
        True,
    ),
    c(
        "navratri-allows-dal-per-owner-spec",
        {"B010": 30, "F006": 50},
        {"fasting": ["navratri"]},
        True,
    ),
    c(
        "both-fasts-rice-and-dal",
        {"A015": 60, "B010": 30},
        {"fasting": ["navratri", "ekadashi"]},
        False,
        {"fasting:navratri", "fasting:ekadashi"},
    ),
    # --- conditions
    c(
        "t2dm-white-sugar",
        {"A010": 30, "X_SUGAR": 10},
        {"conditions": ["t2dm"]},
        False,
        {"condition:t2dm"},
    ),
    c(
        "t2dm-jaggery",
        {"A010": 30, "I001": 10},
        {"conditions": ["t2dm"]},
        False,
        {"condition:t2dm"},
    ),
    c("t2dm-sugarcane-juice", {"I002": 200}, {"conditions": ["t2dm"]}, False, {"condition:t2dm"}),
    c("t2dm-raisins-are-not-added-sugar", {"E058": 20, "A010": 30}, {"conditions": ["t2dm"]}, True),
    c("t2dm-fresh-fruit", {"E001": 100, "E012": 50}, {"conditions": ["t2dm"]}, True),
    c("t2dm-salt-is-not-sugar", {"A015": 60, "X_SALT": 5}, {"conditions": ["t2dm"]}, True),
    c("ckd-gives-warning-not-rejection", RICE, {"conditions": ["ckd"]}, True),
    c("pcos-gives-warning-not-rejection", RICE, {"conditions": ["pcos"]}, True),
    c("anaemia-gives-warning-not-rejection", RICE, {"conditions": ["anaemia"]}, True),
    # --- several profiles at once
    c(
        "jain-navratri-peanut-hypertension",
        {"A015": 60, "F006": 50, "H012": 10, "X_SALT": 2},
        {
            "diet": "jain",
            "allergens": ["peanut"],
            "fasting": ["navratri"],
            "conditions": ["hypertension"],
        },
        False,
        {"diet:jain", "fasting:navratri", "allergy:peanut", "condition:hypertension"},
    ),
    c(
        "jain-navratri-peanut-hypertension-clean-apple",
        {"E001": 100},
        {
            "diet": "jain",
            "allergens": ["peanut"],
            "fasting": ["navratri"],
            "conditions": ["hypertension"],
        },
        True,
    ),
    c(
        "vegan-gluten-ekadashi-t2dm",
        {"F006": 100, "X_SUGAR": 5, "A019": 30, "X_GHEE": 5},
        {
            "diet": "vegan",
            "allergens": ["gluten"],
            "fasting": ["ekadashi"],
            "conditions": ["t2dm"],
        },
        False,
        {"diet:vegan", "allergy:gluten", "fasting:ekadashi", "condition:t2dm"},
    ),
    c(
        "halal-milk-allergy-pork-and-ghee",
        {"O048": 100, "X_GHEE": 5},
        {"diet": "halal", "allergens": ["milk"]},
        False,
        {"diet:halal", "allergy:milk"},
    ),
]


@pytest.mark.parametrize(("ingredients", "prof", "allowed", "rules", "tags"), CASES)
def test_decision(ingredients, prof, allowed, rules, tags):
    result = check_dish(make(ingredients, **tags), profile(**prof))
    assert result.dish_id == "synthetic"
    assert result.allowed is allowed
    assert (result.reasons == ()) is allowed  # reasons are empty exactly when allowed
    assert rules <= rules_of(result)
    assert all(reason.message.strip() for reason in result.reasons)


def test_check_is_pure():
    dish, prof = make({"A015": 60, "H012": 10}), profile(allergens=["peanut"])
    assert check_dish(dish, prof) == check_dish(dish, prof)


# --- reasons name the ingredient --------------------------------------------------------------


def test_combined_profile_reasons_name_their_ingredients():
    prof = profile(
        diet="jain", allergens=["peanut"], fasting=["navratri"], conditions=["hypertension"]
    )
    result = check_dish(make({"A015": 60, "F006": 50, "H012": 10, "X_SALT": 2}), prof)
    named = {}
    for reason in result.reasons:
        named.setdefault(reason.rule, set()).add(reason.ingredient)
    assert named["allergy:peanut"] == {"H012"}
    assert "F006" in named["diet:jain"]
    assert {"A015", "X_SALT"} <= named["fasting:navratri"]
    assert named["condition:hypertension"] == {None}


def test_hidden_oil_reason_points_at_the_oil():
    result = check_dish(make({"A015": 60, "X_OIL": 5}), profile(allergens=["peanut"]))
    assert [(r.rule, r.ingredient) for r in result.reasons] == [("allergy:peanut", "X_OIL")]


def test_navratri_salt_rejected_but_ekadashi_allows_it():
    dish = make({"F006": 100, "X_SALT": 1})
    both = check_dish(dish, profile(fasting=["navratri", "ekadashi"]))
    assert rules_of(both) == {"fasting:navratri"}
    assert check_dish(dish, profile(fasting=["ekadashi"])).allowed


# --- warnings ---------------------------------------------------------------------------------


@pytest.mark.parametrize("meat", [{"N002": 100}, {"O003": 100}], ids=["chicken", "mutton"])
def test_halal_meat_passes_with_warning(meat):
    result = check_dish(make(meat), profile(diet="halal"))
    assert result.allowed and any("halal" in w.lower() for w in result.warnings)


@pytest.mark.parametrize("ingredients", [{"S006": 100}, {"F006": 100}], ids=["fish", "vegetable"])
def test_halal_without_meat_has_no_warning(ingredients):
    result = check_dish(make(ingredients), profile(diet="halal"))
    assert result.allowed and result.warnings == ()


def test_chicken_carries_no_halal_warning_for_other_diets():
    assert check_dish(make({"N002": 100}), profile()).warnings == ()


@pytest.mark.parametrize("condition", ["ckd", "pcos", "anaemia"])
def test_condition_without_rules_warns_and_does_not_reject(condition):
    result = check_dish(make(RICE), profile(conditions=[condition]))
    assert result.allowed and any(condition in w for w in result.warnings)


def test_condition_without_rules_next_to_one_with_rules():
    result = check_dish(make({"X_SUGAR": 10}), profile(conditions=["t2dm", "ckd"]))
    assert rules_of(result) == {"condition:t2dm"}
    assert any("ckd" in w for w in result.warnings)


@pytest.mark.parametrize("conditions", [["none"], ["t2dm"]])
def test_no_warning_when_every_condition_has_rules(conditions):
    assert check_dish(make(RICE), profile(conditions=conditions)).warnings == ()


# --- unclassified and malformed ingredient codes: rejected for everyone ------------------------


@pytest.mark.parametrize(
    "code", ["F1", "A0155", "a015", "Z999", "X_MYSTERY", "A015 ", "AA015", "F00"]
)
def test_unclassified_code_is_rejected_for_the_least_restricted_user(code):
    result = check_dish(make({"A015": 60, code: 5}), profile())
    assert not result.allowed
    assert ("data:unclassified", code) in {(r.rule, r.ingredient) for r in result.reasons}


@pytest.mark.parametrize("diet", list(DietPattern))
def test_unclassified_code_is_rejected_under_every_diet(diet):
    result = check_dish(make({"A015": 60, "Z999": 5}), profile(diet=diet))
    assert not result.allowed and "data:unclassified" in rules_of(result)


# --- hypertension: per-meal sodium cap ---------------------------------------------------------
# Cap = 1500 mg/day x slot share (breakfast .25, lunch .35, snack .10, dinner .30).
# Salt: 2000 mg / 5 g = 400 mg per g. X_OIL has no sodium. 1 g salt = 400 mg.

SALT_DISH = {"X_SALT": 1, "X_OIL": 5}


@pytest.mark.parametrize(
    ("slots", "slot", "allowed", "cap"),
    [
        pytest.param((L, S), L, True, 525, id="explicit-lunch-allowed"),
        pytest.param((L, S), S, False, 150, id="explicit-snack-rejected"),
        pytest.param((L, S), None, False, 150, id="strictest-of-lunch-and-snack"),
        pytest.param((L, D), None, True, 450, id="strictest-of-lunch-and-dinner"),
        pytest.param((B, L, D), None, False, 375, id="breakfast-is-strictest-of-three"),
        pytest.param((B,), B, False, 375, id="breakfast-400-over-375"),
        pytest.param((D,), D, True, 450, id="dinner-400-under-450"),
    ],
)
def test_sodium_cap_follows_meal_slot(slots, slot, allowed, cap):
    prof = profile(conditions=["hypertension"])
    result = check_dish(make(SALT_DISH, slots=slots), prof, meal_slot=slot)
    assert result.allowed is allowed
    assert result.sodium_mg == pytest.approx(400.0)
    assert result.sodium_cap_mg == pytest.approx(cap)
    assert ("condition:hypertension" in rules_of(result)) is (not allowed)


def test_sodium_adds_ifct_values_to_salt():
    # A015 (rice) has 2.34 mg per 100 g: 100 g gives 2.34 mg, plus 1 g salt at 400 mg.
    result = check_dish(make({"A015": 100, "X_SALT": 1}), profile(conditions=["hypertension"]))
    assert result.sodium_mg == pytest.approx(402.34, abs=0.1)


def test_just_over_and_just_under_the_dinner_cap():
    prof = profile(conditions=["hypertension"])
    under = check_dish(make({"X_SALT": 1.1}, slots=(D,)), prof)  # 440 mg, cap 450
    over = check_dish(make({"X_SALT": 1.2}, slots=(D,)), prof)  # 480 mg
    assert under.allowed and not over.allowed


def test_pure_fat_and_sugar_standins_add_no_sodium():
    dish = make({"X_OIL": 50, "X_GHEE": 50, "X_SUGAR": 50})
    result = check_dish(dish, profile(conditions=["hypertension"]))
    assert result.allowed and result.sodium_mg == 0 and result.warnings == ()


def test_unknown_sodium_is_flagged_as_lower_bound():
    result = check_dish(make({"A015": 60, "Z999": 5}), profile(conditions=["hypertension"]))
    assert any("lower bound" in w and "Z999" in w for w in result.warnings)


def test_no_sodium_figures_without_hypertension():
    result = check_dish(make({"X_SALT": 10}), profile(conditions=["t2dm"]))
    assert result.allowed and result.sodium_mg is None and result.sodium_cap_mg is None


def test_chapati_real_dish_allowed_at_lunch_rejected_as_snack():
    # chapati-2: A019 60 g (2.04 mg/100 g) = 1.2 mg, plus 0.5 g salt = 200 mg: about 201.2 mg.
    dish, prof = DB.dish("chapati-2"), profile(conditions=["hypertension"])
    lunch = check_dish(dish, prof, meal_slot=L)
    snack = check_dish(dish, prof, meal_slot=S)
    assert lunch.allowed and lunch.sodium_mg == pytest.approx(201.2, abs=0.1)
    assert lunch.sodium_cap_mg == pytest.approx(525)
    assert not snack.allowed and snack.sodium_cap_mg == pytest.approx(150)
    assert check_dish(dish, prof).allowed  # dish slots lunch+dinner: cap 450


def test_chicken_curry_is_over_the_dinner_cap():
    # 1.5 g salt alone is 600 mg against a 450 mg dinner cap.
    result = check_dish(DB.dish("chicken-curry"), profile(conditions=["hypertension"]), meal_slot=D)
    assert not result.allowed and result.sodium_mg >= 600


@pytest.mark.parametrize(
    "dish_id",
    [
        "rice-kheer",
        "sweet-lassi",
        "dhokla",
        "tamarind-rice",
        "bhel-puri",
        "ragi-porridge-with-milk",
        "suji-halwa",
    ],
)
def test_t2dm_rejects_real_dishes_with_added_sugar(dish_id):
    result = check_dish(DB.dish(dish_id), profile(conditions=["t2dm"]))
    assert "condition:t2dm" in rules_of(result)


@pytest.mark.parametrize("dish_id", ["fruit-chaat", "plain-boiled-rice"])
def test_t2dm_allows_real_dishes_without_added_sugar(dish_id):
    assert check_dish(DB.dish(dish_id), profile(conditions=["t2dm"])).allowed


# --- the profile model rejects what it does not understand -------------------------------------


@pytest.mark.parametrize("bad", ["peanuts", "Milk", "nuts", "", "gluten-free", "shellfish"])
def test_unknown_allergen_raises(bad):
    with pytest.raises(ValidationError):
        ExclusionProfile(diet="vegan", allergens=[bad])


def test_allergens_as_one_string_raises():
    with pytest.raises(ValidationError):
        ExclusionProfile(diet="vegan", allergens="peanut")


@pytest.mark.parametrize("bad", ["keto", "Vegan", "pescetarian", "", "veg"])
def test_unknown_diet_raises(bad):
    with pytest.raises(ValidationError):
        ExclusionProfile(diet=bad)


@pytest.mark.parametrize("bad", ["ramadan", "navratra", ""])
def test_unknown_fast_raises(bad):
    with pytest.raises(ValidationError):
        ExclusionProfile(diet="vegan", fasting=[bad])


@pytest.mark.parametrize("bad", ["diabetes", "kidney", "T2DM"])
def test_unknown_condition_raises(bad):
    with pytest.raises(ValidationError):
        ExclusionProfile(diet="vegan", conditions=[bad])


@pytest.mark.parametrize(
    "conditions",
    [["none", "t2dm"], ["hypertension", "none"], ["t2dm", "t2dm"], []],
    ids=["none-first", "none-last", "repeated", "empty"],
)
def test_bad_condition_lists_raise(conditions):
    with pytest.raises(ValidationError):
        ExclusionProfile(diet="vegan", conditions=conditions)


def test_extra_profile_field_raises():
    with pytest.raises(ValidationError):
        ExclusionProfile(diet="vegan", pregnant=True)


def test_default_profile_has_no_restrictions():
    prof = ExclusionProfile(diet="non_vegetarian")
    assert prof.conditions == (Condition.NONE,) and not prof.allergens and not prof.fasting


# --- a broken rules file raises RulesError ------------------------------------------------------


def write_rules(tmp_path, mutate):
    data = yaml.safe_load(RULES_PATH.read_text(encoding="utf-8"))
    mutate(data)
    path = tmp_path / "rules.yaml"
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    return path


def test_unchanged_copy_of_the_rules_loads(tmp_path):
    rules = load_rules(write_rules(tmp_path, lambda data: None))
    known = {food.code for food in DB.foods()}
    assert codes_not_in(known, rules) == []


BREAKAGES = {
    "no-peanut-rules": lambda d: d["allergens"].pop("peanut"),
    "no-jain-rules": lambda d: d["diets"].pop("jain"),
    "no-ekadashi-rules": lambda d: d["fasting"].pop("ekadashi"),
    "unknown-top-level-key": lambda d: d.update(surprise=1),
    "no-classified-list": lambda d: d.pop("classified"),
    "unknown-group-in-diet": lambda d: d["diets"]["vegan"]["forbid"].append("no_such_group"),
    "bad-code-token": lambda d: d["groups"].update(egg=["banana"]),
    "backwards-range": lambda d: d["groups"].update(egg=["M015-M001"]),
    "range-across-letters": lambda d: d["groups"].update(egg=["M001-N003"]),
    "unknown-tag": lambda d: d["diets"]["vegan"]["require_tags"].append("gluten_free"),
    "non-boolean-tag": lambda d: d["diets"]["vegan"]["require_tags"].append("meal_slot"),
    "slot-share-missing-snack": lambda d: d["sodium"]["slot_share"].pop("snack"),
    "slot-shares-over-one": lambda d: d["sodium"]["slot_share"].update(breakfast=0.9),
    "slot-share-zero": lambda d: d["sodium"]["slot_share"].update(snack=0),
    "no-hypertension-entry": lambda d: d["conditions"].pop("hypertension"),
    "rules-for-none": lambda d: d["conditions"].update(none={"why": "x"}),
    "unknown-allergen-key": lambda d: d["allergens"].update(
        peanuts=[{"codes": ["H012"], "why": "x"}]
    ),
    "unknown-condition-key": lambda d: d["conditions"].update(gout={"why": "x"}),
}


@pytest.mark.parametrize("mutate", BREAKAGES.values(), ids=BREAKAGES.keys())
def test_broken_rules_raise_rules_error(tmp_path, mutate):
    with pytest.raises(RulesError):
        load_rules(write_rules(tmp_path, mutate))


@pytest.mark.parametrize(
    "text",
    ["", "a: [", "- a\n- b", "just some text"],
    ids=["empty", "bad-yaml", "a-list", "plain-text"],
)
def test_garbage_rules_file_raises_rules_error(tmp_path, text):
    path = tmp_path / "rules.yaml"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(RulesError):
        load_rules(path)


def test_missing_rules_file_raises_rules_error(tmp_path):
    with pytest.raises(RulesError):
        load_rules(tmp_path / "nope.yaml")


# --- data-level safety ------------------------------------------------------------------------


def test_every_rule_code_is_a_real_food_code():
    assert codes_not_in({food.code for food in DB.foods()}) == []


def test_typos_in_rules_would_be_caught():
    known = {food.code for food in DB.foods()}
    assert "H012" in codes_not_in(known - {"H012"})
    assert "S*" in codes_not_in({k for k in known if not k.startswith("S")})


@pytest.mark.parametrize("allergen", list(Allergen))
def test_rules_cover_every_code_the_food_database_treats_as_that_allergen(allergen):
    sources = load_rules().allergens[allergen]
    uncovered = {
        code
        for code in food_db._ALLERGEN_CODES[allergen]
        if not any(code in source.matcher for source in sources)
    }
    assert not uncovered


@pytest.mark.parametrize("dish_id", DISH_IDS)
def test_real_dish_checks_cleanly_against_every_diet_and_allergen(dish_id):
    dish = DB.dish(dish_id)
    for diet in DietPattern:
        for allergen in Allergen:
            result = check_dish(dish, profile(diet=diet, allergens=[allergen]))
            assert result.dish_id == dish_id
            assert result.allowed is (not result.reasons)


@pytest.mark.parametrize("dish_id", DISH_IDS)
def test_real_dish_is_rejected_for_every_allergen_it_contains_or_may_contain(dish_id):
    dish = DB.dish(dish_id)
    for allergen in Allergen:
        in_ingredients = set(dish.ingredients) & food_db._ALLERGEN_CODES[allergen]
        if allergen in allergen_risks(dish) or in_ingredients:
            result = check_dish(dish, profile(allergens=[allergen]))
            assert not result.allowed, (dish_id, allergen)
            assert f"allergy:{allergen.value}" in rules_of(result), (dish_id, allergen)


@pytest.mark.parametrize("dish_id", DISH_IDS)
def test_real_dish_tags_agree_with_the_diet_rules(dish_id):
    dish = DB.dish(dish_id)
    no_flesh = not any(code[0] in "NOPQRS" for code in dish.ingredients)
    expected = {
        "vegetarian": dish.tags.veg,
        "vegan": dish.tags.vegan,
        "jain": dish.tags.jain,
        "eggetarian": no_flesh,
    }
    for diet, should_pass in expected.items():
        assert check_dish(dish, profile(diet=diet)).allowed is should_pass, (dish_id, diet)
