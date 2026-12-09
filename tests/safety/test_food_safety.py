"""Diet and allergen filters must never let an excluded ingredient through."""

import pytest

from backend.models.food import Allergen, Dish
from backend.models.profile import DietType
from backend.services.constants_loader import load_constants
from backend.services.food_db import (
    FoodDataError,
    FoodDB,
    allergen_risks,
    load_food_db,
    load_foods,
)

DB = load_food_db()


def codes(**filters) -> set[str]:
    return {code for dish in DB.dishes(**filters) for code in dish.ingredients}


DAIRY = {"L001", "L002", "L003", "L004", "X_GHEE", "X_CURD"}


def has_flesh(found: set[str]) -> bool:
    return any(c[0] in "NOPQRS" for c in found)


def test_vegetarian_has_no_flesh_or_egg():
    found = codes(diet=DietType.VEGETARIAN)
    assert not has_flesh(found) and "M001" not in found


def test_vegan_has_no_dairy():
    found = codes(diet=DietType.VEGAN)
    assert not has_flesh(found) and not found & (DAIRY | {"M001"})


def test_jain_has_no_roots_onion_garlic_or_mushroom():
    found = codes(diet=DietType.JAIN)
    assert not has_flesh(found)
    assert not found & {"M001", "G011", "G014", "G017", "J001", "D031"}
    assert not any(c.startswith("F") for c in found)


def test_eggetarian_has_egg_but_no_flesh():
    found = codes(diet=DietType.EGGETARIAN)
    assert "M001" in found and not has_flesh(found)


@pytest.mark.parametrize(
    ("allergen", "banned"),
    [
        (Allergen.MILK, DAIRY),
        (Allergen.PEANUT, {"H012"}),
        (Allergen.GLUTEN, {"A019", "A021", "A022", "A024", "G019"}),
        (Allergen.TREE_NUTS, {"H005"}),
        (Allergen.MUSTARD, {"H013", "C026"}),
        (Allergen.FISH, {"S006", "P034", "P057"}),
        (Allergen.CRUSTACEAN, {"Q007"}),
        (Allergen.EGG, {"M001"}),
    ],
)
def test_excluded_allergen_never_appears(allergen, banned):
    assert codes() & banned, "the data should contain something to exclude"
    assert not codes(exclude_allergens=[allergen]) & banned


@pytest.mark.parametrize("bad", [["peanuts"], ["Milk"], "milk"])
def test_unrecognised_allergen_input_raises(bad):
    with pytest.raises((ValueError, TypeError)):
        DB.dishes(exclude_allergens=bad)


def test_without_onion_garlic():
    assert not codes(without_onion_garlic=True) & {"G011", "G017"}


def database_with(dish_id: str, **changes) -> FoodDB:
    data = DB.dish(dish_id).model_dump()
    data["tags"].update(changes.pop("tags", {}))
    data.update(changes)
    constants = load_constants()
    return FoodDB(load_foods(constants), [Dish.model_validate(data)], constants)


@pytest.mark.parametrize(
    "tags",
    [{"vegan": True}, {"allergens": []}, {"jain": True}, {"contains_onion_garlic": False}],
)
def test_wrong_tag_stops_loading(tags):
    with pytest.raises(FoodDataError, match="disagrees"):
        database_with("matar-paneer", tags=tags)


def test_adding_an_ingredient_without_retagging_stops_loading():
    with pytest.raises(FoodDataError, match="disagrees"):
        database_with("plain-boiled-rice", ingredients={"A015": 60, "H012": 10})


@pytest.mark.parametrize("ingredients", [{"Z999": 10}, {"N001": 100}, {"A015": -5}])
def test_bad_ingredient_stops_loading(ingredients):
    with pytest.raises(FoodDataError):
        database_with("plain-boiled-rice", ingredients=ingredients)


def ids(**filters) -> set[str]:
    return {dish.id for dish in DB.dishes(**filters)}


@pytest.mark.parametrize("allergen", ["peanut", "mustard", "sesame", "soy"])
def test_unspecified_oil_is_never_offered_as_free_of_oil_allergens(allergen):
    assert "X_OIL" not in codes(exclude_allergens=[allergen])


@pytest.mark.parametrize(
    ("dish_id", "allergen"),
    [
        ("egg-fried-rice", "soy"),
        ("egg-fried-rice", "gluten"),
        ("tamarind-rice", "gluten"),
        ("ven-pongal", "gluten"),
        ("kadhi", "gluten"),
        ("dhokla", "gluten"),
        ("dhokla", "sesame"),
        ("toor-dal-tadka", "gluten"),
    ],
)
def test_common_variation_is_excluded(dish_id, allergen):
    assert dish_id in ids()
    assert dish_id not in ids(exclude_allergens=[allergen])


def test_no_filtered_dish_carries_the_excluded_risk():
    for allergen in Allergen:
        for dish in DB.dishes(exclude_allergens=[allergen]):
            assert allergen not in allergen_risks(dish), (dish.id, allergen)
