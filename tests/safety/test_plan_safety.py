"""A plan must never contain a dish the person cannot eat, whatever the model suggests.

The oracle here is separate from the exclusion engine: food_db's own filters and plain code lists.
"""

import asyncio
import json

import pytest

from backend.agents.meal_planner import build_plan
from backend.models.profile import DietType
from backend.services.exclusions import load_rules
from backend.services.food_db import load_food_db
from backend.services.plan_support import NoSafePlan
from tests.plan_helpers import Down, FakeModel, make_request, targets_for

DB = load_food_db()
ALL_IDS = sorted(d.id for d in DB.dishes())
FOOD_CODES = {f.code for f in DB.foods()}
SODIUM_DAILY_MG = 1500
SALT_MG_PER_G = 400  # 2000 mg sodium / 5 g salt

PORK = {f"O{n:03d}" for n in range(48, 58)}
SUGARS = {"X_SUGAR", "I001", "I002"}

# name -> (request, a plan can be made)
PROFILES = {
    "veg+peanut+t2dm": (
        dict(profile={"diet_type": "vegetarian", "conditions": ["t2dm"]}, allergens=["peanut"]),
        True,
    ),
    "jain+soy": (dict(profile={"diet_type": "jain"}, allergens=["soy"]), True),
    "veg+ekadashi": (dict(profile={"diet_type": "vegetarian"}, fasting=["ekadashi"]), True),
    "nonveg+seafood": (
        dict(
            profile={"diet_type": "non_vegetarian"},
            allergens=["fish", "crustacean", "mollusc"],
        ),
        True,
    ),
    "sattvic+treenuts": (
        dict(profile={"diet_type": "vegetarian"}, diet="sattvic", allergens=["tree_nuts"]),
        True,
    ),
    "pescatarian+egg": (
        dict(profile={"diet_type": "non_vegetarian"}, diet="pescatarian", allergens=["egg"]),
        True,
    ),
    "veg+gluten+milk": (
        dict(profile={"diet_type": "vegetarian"}, allergens=["gluten", "milk"]),
        True,
    ),
    "nonveg+hypertension": (
        dict(profile={"diet_type": "non_vegetarian", "conditions": ["hypertension"]}),
        True,
    ),
    "vegan+hypertension": (
        dict(profile={"diet_type": "vegan", "conditions": ["hypertension"]}),
        False,
    ),
    "veg+navratri": (dict(profile={"diet_type": "vegetarian"}, fasting=["navratri"]), False),
}


def allowed_by_oracle(request) -> set[str]:
    """Dish IDs the person may eat, by food_db's filters and plain ingredient rules."""
    diet = request.pattern.value
    kwargs = {"exclude_allergens": request.allergens}
    if diet in {"vegetarian", "vegan", "jain", "eggetarian"}:
        kwargs["diet"] = DietType(diet)
    if diet == "sattvic":
        kwargs |= {"diet": DietType.VEGETARIAN, "without_onion_garlic": True}
    ok = {d.id for d in DB.dishes(**kwargs)}
    hypertension = "hypertension" in {c.value for c in request.profile.conditions}
    for dish_id in list(ok):
        codes = set(DB.dish(dish_id).ingredients)
        letters = {c[0] for c in codes}
        if diet == "pescatarian" and letters & set("NO"):
            ok.discard(dish_id)
        if diet == "halal" and codes & PORK:
            ok.discard(dish_id)
        if "t2dm" in {c.value for c in request.profile.conditions} and codes & SUGARS:
            ok.discard(dish_id)
        fasts = {f.value for f in request.fasting}
        if fasts and (letters & set("NOPQRSM") or DB.dish(dish_id).tags.contains_onion_garlic):
            ok.discard(dish_id)
        if "ekadashi" in fasts and letters & set("AB"):
            ok.discard(dish_id)
        if hypertension and sodium_served(dish_id, 1.0) > SODIUM_DAILY_MG * 0.35:
            ok.discard(dish_id)  # over even the largest per-meal cap at one serving
        if "navratri" in fasts and (letters & {"A"} or "X_SALT" in codes):
            ok.discard(dish_id)
    return ok


def sodium_served(dish_id: str, scale: float) -> float:
    total = 0.0
    for code, grams in DB.dish(dish_id).ingredients.items():
        if code == "X_SALT":
            total += grams * SALT_MG_PER_G
        elif code in FOOD_CODES:
            total += (DB.food(code).nutrients.get("sodium_mg") or 0) * grams / 100
    return total * scale


class Hostile(FakeModel):
    """Always suggests dishes the person cannot eat."""

    def __init__(self, banned: list[str]) -> None:
        super().__init__()
        self.banned = banned

    def answer(self, prompt) -> str:
        n = len(self.prompts)
        return json.dumps({"dishes": [self.banned[(n + i) % len(self.banned)] for i in range(5)]})


def run(request, model):
    return asyncio.run(build_plan(request, targets_for(request), model, model="m"))


def check_plan(request, plan):
    allowed = allowed_by_oracle(request)
    shares = load_rules().slot_share
    slot_of = {"morning_snack": "snack", "evening_snack": "snack"}
    hypertension = "hypertension" in {c.value for c in request.profile.conditions}
    assert len(plan.days) == 7
    for day in plan.days:
        assert len({m.dish_id for m in day.meals}) == 5
        for meal in day.meals:
            assert meal.dish_id in allowed, (meal.slot, meal.dish_id)
            assert 0.5 <= meal.scale <= 2.0
            if hypertension:
                slot = slot_of.get(meal.slot, meal.slot)
                cap = SODIUM_DAILY_MG * shares[next(s for s in shares if s.value == slot)]
                assert sodium_served(meal.dish_id, meal.scale) <= cap + 1e-6, meal.dish_id


@pytest.mark.parametrize("name", PROFILES)
def test_a_model_that_suggests_only_forbidden_dishes_changes_nothing(name):
    kwargs, can_plan = PROFILES[name]
    request = make_request(**kwargs)
    banned = [i for i in ALL_IDS if i not in allowed_by_oracle(request)]
    assert banned, "the profile must forbid something, or this test proves nothing"
    model = Hostile(banned)
    if not can_plan:
        with pytest.raises(NoSafePlan):
            run(request, model)
        return
    plan = run(request, model)
    assert plan.source == "llm"
    assert "fallback" in {m.chosen_by for d in plan.days for m in d.meals}
    check_plan(request, plan)


@pytest.mark.parametrize("name", PROFILES)
def test_the_template_week_is_equally_safe(name):
    kwargs, can_plan = PROFILES[name]
    request = make_request(**kwargs)
    if not can_plan:
        with pytest.raises(NoSafePlan):
            run(request, Down())
        return
    plan = run(request, Down())
    assert plan.source == "template"
    check_plan(request, plan)


@pytest.mark.parametrize("name", [n for n, (_, ok) in PROFILES.items() if ok])
def test_a_sensible_model_is_safe_too_and_sees_only_allowed_dishes(name):
    kwargs, _ = PROFILES[name]
    request = make_request(**kwargs)
    model = FakeModel()
    plan = run(request, model)
    check_plan(request, plan)
    allowed = allowed_by_oracle(request)
    for prompt in model.prompts:
        for menu in prompt["menu"].values():
            assert {m["id"] for m in menu} <= allowed


@pytest.mark.parametrize("name", PROFILES)
def test_prompts_carry_no_health_details(name):
    kwargs, can_plan = PROFILES[name]
    request = make_request(**kwargs)
    model = FakeModel()
    if can_plan:
        run(request, model)
    else:
        with pytest.raises(NoSafePlan):
            run(request, model)
    text = " ".join(model.raw_prompts).lower()
    for word in [a.value for a in request.allergens] + [f.value for f in request.fasting]:
        assert word not in text, word
    for word in ("hypertension", "t2dm", "weight", "height", "age", "sex", "waist"):
        assert f'"{word}"' not in text and f" {word} " not in text, word
    assert set(model.prompts[0]) == {
        "day", "diet", "cuisine", "daily_energy_target_kcal", "daily_protein_target_g",
        "slots", "menu", "previous_days_most_recent_first",
    }  # fmt: skip


def test_a_dish_that_only_fits_at_the_standard_serving_is_not_over_scaled_for_sodium():
    request = make_request(profile={"diet_type": "non_vegetarian", "conditions": ["hypertension"]})
    plan = run(request, FakeModel())
    check_plan(request, plan)
    assert any(m.scale < 2.0 for d in plan.days for m in d.meals)


def test_model_text_outside_the_dish_list_is_never_shown():
    reply = json.dumps(
        {"dishes": ["dal-palak", "dhokla", "chapati-2", "dhokla", "moong-dal"], "note": "eat more!"}
    )

    class Chatty(FakeModel):
        def answer(self, prompt):
            return reply

    request = make_request(profile={"diet_type": "vegetarian"})
    plan = run(request, Chatty())
    assert "eat more" not in plan.model_dump_json()


# --- re-ask prompts and plan warnings ------------------------------------------------------------


@pytest.mark.parametrize("name", ["veg+peanut+t2dm", "veg+ekadashi", "nonveg+hypertension"])
def test_re_ask_prompts_carry_no_allergen_fast_or_condition(name):
    kwargs, _ = PROFILES[name]
    request = make_request(**kwargs)
    banned = [i for i in ALL_IDS if i not in allowed_by_oracle(request)]
    model = Hostile(banned)
    run(request, model)
    re_asks = [json.loads(p) for p in model.raw_prompts if '"rejected"' in p]
    assert re_asks, "the hostile model must trigger re-asks"
    text = " ".join(r for p in re_asks for x in p["rejected"] for r in x["reasons"]).lower()
    assert "not allowed for this person" in text
    for word in ("peanut", "groundnut", "t2dm", "diabet", "added sugar", "hypertension", "sodium",
                 "ekadashi", "navratri", "common salt", "allerg", "fasting", "diet"):  # fmt: skip
        assert word not in text, word


@pytest.mark.parametrize(
    "profile",
    [
        {"sex": "female", "pregnancy_trimester": 2},
        {"sex": "female", "lactation_months": 3},
        {"conditions": ["t2dm"], "goal": "lose"},
        {"conditions": ["hypertension"]},
        {"height_cm": 175, "weight_kg": 50, "goal": "gain"},
    ],
    ids=["pregnant", "lactating", "t2dm", "hypertension", "underweight"],
)
def test_every_targets_warning_and_a_referral_reach_the_plan(profile):
    request = make_request(profile=profile | {"diet_type": "non_vegetarian"})
    targets = targets_for(request)
    plan = run(request, Down())
    assert "not medical advice" in plan.disclaimer.lower()
    assert set(targets.warnings) <= set(plan.warnings)
    if request.profile.pregnancy_trimester or request.profile.lactation_months:
        assert any("pregnancy" in w.lower() for w in plan.warnings)
    if profile.get("conditions"):
        assert any("doctor" in w.lower() for w in plan.warnings)
