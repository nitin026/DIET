"""Loading and querying the food data."""

import yaml

from backend.models.food import MealSlot, Region
from backend.services.food_db import DISHES_PATH, NUTRIENTS, load_food_db

DB = load_food_db()


def test_data_sizes():
    assert sum(f.source == "IFCT 2017" for f in DB.foods()) == 528
    assert len(DB.dishes()) == 80


def test_blank_and_unreported_are_different():
    rice = DB.food("A015")
    assert rice.nutrients["vitamin_c_mg"] == 0.0  # blank in IFCT: below detection
    assert "vitamin_c_mg" in rice.below_detection
    assert rice.nutrients["vitamin_b12_ug"] is None  # IFCT has no B12 at all
    assert DB.food("N003").nutrients["carbohydrate_g"] is None  # no such column for poultry


def test_stand_in_energy_comes_from_ifct_factors():
    assert DB.food("X_OIL").nutrients["energy_kj"] == 3700
    assert DB.food("X_SUGAR").nutrients["energy_kj"] == 1700
    assert DB.food("X_SALT").nutrients["sodium_mg"] is None
    assert DB.food("X_CURD").nutrients == DB.food("L002").nutrients


def test_missing_values_are_reported_not_counted_as_zero():
    result = DB.nutrition("chapati-2")
    sodium = result.per_serving["sodium_mg"]
    assert not sodium.complete and sodium.missing == ("X_SALT",)
    b12 = result.per_serving["vitamin_b12_ug"]
    assert b12.amount is None and not b12.complete
    assert result.uses_stand_ins == ("X_SALT",)


def test_every_dish_has_complete_energy_protein_and_fat():
    for dish in DB.dishes():
        serving = DB.nutrition(dish.id).per_serving
        assert set(serving) == {*NUTRIENTS, "energy_kcal"}
        for nutrient in ("energy_kj", "protein_g", "fat_g"):
            assert serving[nutrient].complete, (dish.id, nutrient)
        assert 20 < serving["energy_kcal"].amount < 800, dish.id


def test_no_nutrient_value_is_typed_into_dishes():
    for entry in yaml.safe_load(DISHES_PATH.read_text(encoding="utf-8"))["dishes"]:
        assert set(entry) == {"id", "name", "category", "ingredients", "tags"}


def test_region_and_meal_slot_filters():
    found = DB.dishes(region=Region.SOUTH, meal_slot=MealSlot.BREAKFAST)
    assert "idli-3" in {d.id for d in found}
    assert all(d.tags.region == Region.SOUTH for d in found)
    assert all(MealSlot.BREAKFAST in d.tags.meal_slot for d in found)


def test_food_search():
    assert "L003" in {f.code for f in DB.search_foods("paneer")}
    assert DB.search_foods("  ") == []
