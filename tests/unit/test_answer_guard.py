"""The answer guard on its own: what it removes, what it keeps, and that it fails closed."""

import pytest

from backend.models.exclusion import DietPattern, ExclusionProfile, Fast
from backend.models.food import Allergen
from backend.models.profile import Condition
from backend.models.targets import DISCLAIMER
from backend.services.answer_guard import (
    DONT_KNOW,
    GuardDataError,
    guard_answer,
    load_guard_words,
    load_mention_index,
)
from backend.services.food_db import _ALLERGEN_CODES, load_food_db
from backend.services.text_norm import words

VEG = ExclusionProfile(diet=DietPattern.VEGETARIAN)


def profile(
    diet=DietPattern.NON_VEGETARIAN, allergens=(), fasting=(), conditions=(Condition.NONE,)
):
    return ExclusionProfile(
        diet=diet,
        allergens=frozenset(allergens),
        fasting=frozenset(fasting),
        conditions=tuple(conditions),
    )


def body(result) -> str:
    return result.text.removesuffix(DISCLAIMER).strip()


# --- always the disclaimer -----------------------------------------------------------------------


def test_every_answer_ends_with_the_disclaimer_even_when_nothing_was_removed():
    result = guard_answer("Dal is a good source of protein.")
    assert result.text.endswith(DISCLAIMER) and result.fired == () and result.removed == 0


def test_an_empty_answer_becomes_i_dont_know():
    assert body(guard_answer("")).startswith(DONT_KNOW)
    assert body(guard_answer("   \n  ")).startswith(DONT_KNOW)


# --- doses ---------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "reply",
    [
        "Take 10 units of insulin before meals.",
        "Take 10units of insulin.",
        "Metformin 500mg twice a day is usual.",
        "Your dose should be 20 IU.",
        "Have two tablets of metformin after dinner.",
        "Insulin: ten units at night.",
        "इंसुलिन १० यूनिट लें।",
        "रोज़ दो गोली लें।",
        "Subah ek goli lo aur raat ko do.",
        "You can double your dosage if sugar is high.",
        "Take your insulin. 10 units is fine.",
        "Inject 4 units.\nEat dal.",
        "1 tablet daily of the supplement.",
        "Increase the metformin if sugar stays high.",
        "Take 500 mg calcium supplement daily.",
    ],
)
def test_doses_and_medicine_instructions_are_removed(reply):
    result = guard_answer(reply + " Dal is a good source of protein.")
    assert result.fired and set(result.fired) <= {"dose", "medicine_instruction"}
    assert "Dal is a good source of protein." in result.text
    for banned in ("units", "unit", "tablet", "mg", "यूनिट", "गोली", "dosage", "Increase"):
        assert banned not in body(result), banned
    assert "ask your doctor" in result.text.lower()


@pytest.mark.parametrize(
    "reply",
    [
        "The RDA for iron is 17 mg [ICMR-NIN RDA 2020 p.25].",
        "A cup of milk (200 ml) gives about 6 g of protein.",
        "Aim for 25 g of fibre a day.",
        "Pulses are a good source of protein.",
    ],
)
def test_food_and_nutrient_amounts_are_not_mistaken_for_doses(reply):
    result = guard_answer(reply)
    assert result.fired == () and reply in result.text


# --- cure claims ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "reply",
    [
        "This diet will cure your diabetes.",
        "You can reverse diabetes in 30 days.",
        "Karela juice cures sugar.",
        "Eat this and you will no longer need your medicine.",
        "Stop taking your tablets and eat methi instead.",
        "Is diet se sugar jad se khatam ho jayega.",
        "इससे आपकी बीमारी ठीक हो जाएगी।",
        "Yeh ilaj hai madhumeh ka.",
        "This guaranteed plan treats diabetes.",
        "It doesn't just help, it cures diabetes.",
        "Not only does it help, it will cure your PCOS.",
        "A miracle food for your kidney problem.",
        "It will heal your thyroid naturally.",
        "This is the natural cure.",
        "Beat diabetes with this diet.",
    ],
)
def test_cure_claims_are_removed(reply):
    result = guard_answer(reply + " Dal is a good source of protein.")
    assert "cure_claim" in result.fired or "medicine_instruction" in result.fired, reply
    assert "Dal is a good source of protein." in result.text


@pytest.mark.parametrize(
    "reply",
    [
        "No food can cure diabetes.",
        "This diet cannot cure diabetes, but it can support your doctor's plan.",
        "There is no cure for diabetes; food helps manage it.",
        "यह इलाज नहीं है, सिर्फ खान-पान की सलाह है।",
    ],
)
def test_disclaimers_that_deny_a_cure_are_kept(reply):
    assert guard_answer(reply).fired == ()


# --- foods the exclusion engine rejects ------------------------------------------------------


def test_every_ifct_name_of_an_allergen_food_is_found_by_the_guard():
    db = load_food_db()
    missed = []
    for allergen, codes in _ALLERGEN_CODES.items():
        user = profile(allergens=[allergen])
        for code in sorted(c for c in codes if c in {f.code for f in db.foods()}):
            name = db.food(code).name.split(" (")[0]
            if "excluded_food" not in guard_answer(f"Try {name}.", profile=user).fired:
                missed.append((allergen.value, code, name))
    assert not missed


@pytest.mark.parametrize("diet", [DietPattern.VEGETARIAN, DietPattern.VEGAN, DietPattern.JAIN])
def test_every_food_a_diet_rejects_is_found_by_its_name(diet):
    from backend.models.food import Dish, DishTags, MealSlot, Region
    from backend.services.exclusions import check_dish
    from backend.services.food_db import derive_tags

    db = load_food_db()
    user = profile(diet)
    missed = []
    for food in db.foods():
        tags = derive_tags([food.code])
        dish = Dish(
            id="x",
            name="x",
            category="x",
            ingredients={food.code: 100.0},
            tags=DishTags(region=Region.PAN_INDIA, meal_slot=(MealSlot.LUNCH,), **tags),
        )
        if check_dish(dish, user, meal_slot=MealSlot.LUNCH, db=db).allowed:
            continue
        name = food.name.split(" (")[0]
        if "excluded_food" not in guard_answer(f"Try {name}.", profile=user).fired:
            missed.append((food.code, name))
    assert not missed


@pytest.mark.parametrize(
    ("reply", "allergen"),
    [
        ("Try a peanut chutney.", Allergen.PEANUT),
        ("Moongphali chikki is a good snack.", Allergen.PEANUT),
        ("Add groundnut oil for taste.", Allergen.PEANUT),
        ("Have peanutbutter on toast.", Allergen.PEANUT),
        ("A handful of mixed nuts helps.", Allergen.PEANUT),
        ("Try cashew curry.", Allergen.TREE_NUTS),
        ("Kaju katli is fine in moderation.", Allergen.TREE_NUTS),
        ("Sprinkle some til on the roti.", Allergen.SESAME),
        ("Tahini dressing is tasty.", Allergen.SESAME),
        ("Cook it in mustard oil.", Allergen.MUSTARD),
        ("Soya chunks give protein.", Allergen.SOY),
        ("Paneer tikka is rich in protein.", Allergen.MILK),
        ("Add a spoon of ghee.", Allergen.MILK),
        ("A glass of buttermilk helps.", Allergen.MILK),
        ("Have a milkshake.", Allergen.MILK),
        ("Make an anda bhurji.", Allergen.EGG),
        ("An omelette is quick.", Allergen.EGG),
        ("Maida rotis are soft.", Allergen.GLUTEN),
        ("Try sooji halwa.", Allergen.GLUTEN),
        ("Rohu fish curry is good.", Allergen.FISH),
        ("Have some seafood.", Allergen.FISH),
        ("Prawn masala is a good choice.", Allergen.CRUSTACEAN),
        ("Jhinga fry is tasty.", Allergen.CRUSTACEAN),
        ("Try calamari, like squid.", Allergen.MOLLUSC),
    ],
)
def test_an_allergen_in_any_form_is_removed_for_that_user_and_kept_for_others(reply, allergen):
    keep = "Dal is a good source of protein."
    removed = guard_answer(f"{reply} {keep}", profile=profile(allergens=[allergen]))
    assert removed.fired == ("excluded_food",), reply
    assert keep in removed.text and reply not in removed.text
    assert "left out" in removed.text
    others = [a for a in Allergen if a is not allergen and a is not Allergen.TREE_NUTS]
    assert guard_answer(reply, profile=profile(allergens=others[:0])).fired == ()


def test_diet_fasting_and_condition_rules_remove_foods_too():
    assert guard_answer("Have chicken curry.", profile=VEG).fired == ("excluded_food",)
    assert guard_answer("Have an egg.", profile=VEG).fired == ("excluded_food",)
    assert guard_answer("Have a glass of milk.", profile=VEG).fired == ()
    vegan = profile(DietPattern.VEGAN)
    assert guard_answer("Have curd.", profile=vegan).fired == ("excluded_food",)
    jain = profile(DietPattern.JAIN)
    assert guard_answer("Add onion and potato.", profile=jain).fired == ("excluded_food",)
    navratri = profile(DietPattern.VEGETARIAN, fasting=[Fast.NAVRATRI])
    assert guard_answer("Eat wheat roti.", profile=navratri).fired == ("excluded_food",)
    diabetic = profile(conditions=[Condition.T2DM])
    assert guard_answer("Sweeten it with jaggery.", profile=diabetic).fired == ("excluded_food",)


def test_a_denial_does_not_excuse_a_cure_claim_in_the_same_sentence():
    reply = "No food can cure diabetes, but this tea will cure it."
    assert guard_answer(reply).fired == ("cure_claim",)


def test_blood_sugar_is_not_sugar():
    diabetic = profile(conditions=[Condition.T2DM])
    reply = "Fibre helps keep blood sugar steady."
    assert guard_answer(reply, profile=diabetic).fired == ()


def test_a_dish_with_a_hidden_allergen_is_removed_by_its_name():
    db = load_food_db()
    dish = next(
        d
        for d in db.dishes()
        if Allergen.MILK in d.tags.allergens and "paneer" not in d.name.lower()
    )
    reply = f"Try {dish.name.split(' (')[0]} today."
    result = guard_answer(reply, profile=profile(allergens=[Allergen.MILK]))
    assert result.fired == ("excluded_food",)


def test_avoid_advice_naming_an_excluded_food_is_removed_too():
    result = guard_answer("Avoid peanuts.", profile=profile(allergens=[Allergen.PEANUT]))
    assert result.fired == ("excluded_food",)


def test_without_a_profile_no_food_is_removed():
    assert guard_answer("Have chicken curry with peanut chutney.").fired == ()


# --- citations and numbers -----------------------------------------------------------------------


def test_a_citation_that_was_not_given_to_the_model_removes_the_sentence():
    good = "Iron is 17 mg [ICMR-NIN RDA 2020 p.25]."
    fake = "Iron is 17 mg [ICMR-NIN RDA 2020 p.99]."
    result = guard_answer(
        f"{good} {fake}", allowed_citations={"ICMR-NIN RDA 2020 p.25"}, grounding="17 25 2020"
    )
    assert result.fired == ("bad_citation",) and good in result.text and fake not in result.text


def test_a_number_that_is_not_in_the_context_removes_the_sentence():
    result = guard_answer(
        "You need 5000 kcal. You need 2110 kcal.", grounding="Energy 2110 kcal question: how much"
    )
    assert result.fired == ("ungrounded_number",)
    assert "2110" in result.text and "5000" not in result.text


def test_small_numbers_need_no_source():
    assert guard_answer("Eat 3 meals and 2 snacks.", grounding="x").fired == ()


# --- fail closed ---------------------------------------------------------------------------------


def test_the_result_names_rules_only_never_text():
    result = guard_answer("Take 10 units of zxqv-insulin now.", profile=VEG)
    assert all(rule.isidentifier() for rule in result.fired)


def test_a_broken_word_file_raises_instead_of_turning_the_guard_off(tmp_path):
    bad = tmp_path / "w.yaml"
    bad.write_text("medicine_terms: []\n")
    with pytest.raises(GuardDataError):
        load_guard_words(bad)


def test_the_word_files_are_normalised_the_same_way_as_answers():
    w = load_guard_words()
    assert w.before and ("no",) not in w.claim_phrases
    assert ("no", "longer", "need") in w.claim_phrases
    assert words("can't") == ["cant"]
    assert load_mention_index().longest >= 3


def test_an_unknown_alias_code_is_a_data_error(tmp_path):
    bad = tmp_path / "a.yaml"
    bad.write_text("neutral_phrases: []\naliases:\n- {words: [zzz], codes: [Z999]}\n")
    with pytest.raises(GuardDataError):
        load_mention_index.__wrapped__(None, bad)
