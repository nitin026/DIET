"""Load and query IFCT foods and dishes. Dish nutrition is always computed, never stored.

Tags that matter for safety (diet type, allergens) are derived from the ingredients; the tags
written in dishes.yaml must agree with them or loading fails.
"""

import csv
from collections.abc import Collection, Iterable, Mapping
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

from backend.models.food import (
    Allergen,
    Dish,
    DishNutrition,
    Food,
    MealSlot,
    NutrientTotal,
    Region,
)
from backend.models.profile import DietType
from backend.services.constants_loader import load_constants
from backend.services.nutrition import Constants

DATA_DIR = Path(__file__).resolve().parents[1] / "data"
IFCT_PATH = DATA_DIR / "ifct_2017.csv"
STANDINS_PATH = DATA_DIR / "standin_foods.yaml"
DISHES_PATH = DATA_DIR / "dishes.yaml"

NUTRIENTS = (
    "energy_kj",
    "protein_g",
    "fat_g",
    "carbohydrate_g",
    "fibre_g",
    "iron_mg",
    "calcium_mg",
    "zinc_mg",
    "magnesium_mg",
    "sodium_mg",
    "folate_ug",
    "vitamin_c_mg",
    "retinol_ug",
    "beta_carotene_ug",
    "vitamin_d2_ug",
    "vitamin_d3_ug",
    "vitamin_d_25oh_ug",
    "vitamin_b12_ug",
)

# Printed values that look wrong. Kept as printed, but no dish may use them.
SUSPECT_FOODS = {
    "N001": "IFCT prints 1605 kJ, about twice what its protein and fat give.",
}

NOTES = (
    "Computed from raw ingredient values: cooking losses are not applied, so vitamin C, folate "
    "and other heat-sensitive nutrients are likely overstated.",
    "The cooking yield factor is an unverified estimate.",
)


def _codes(letter: str, first: int, last: int) -> frozenset[str]:
    return frozenset(f"{letter}{n:03d}" for n in range(first, last + 1))


# --- ingredient properties -------------------------------------------------------------------

_DAIRY = _codes("L", 1, 4) | {"X_GHEE", "X_CURD"}
_ONION_GARLIC = _codes("G", 11, 13) | _codes("G", 17, 18) | {"D058"}
# Jain practice varies; this excludes roots and tubers, mushrooms, ginger and brinjal.
_JAIN_EXCLUDED = (
    _codes("F", 1, 19) | _codes("J", 1, 4) | _codes("D", 10, 31) | {"G014", "G015"} | _ONION_GARLIC
)
_ALLERGEN_CODES: dict[Allergen, frozenset[str]] = {
    Allergen.MILK: _DAIRY,
    Allergen.EGG: _codes("M", 1, 15),
    # G019: commercial asafoetida is commonly compounded with wheat flour.
    Allergen.GLUTEN: _codes("A", 18, 24) | {"A004", "G019"},
    Allergen.PEANUT: frozenset({"H012"}),
    Allergen.TREE_NUTS: frozenset({"H001", "H005", "H017", "H018", "H021"}),
    Allergen.SESAME: _codes("H", 9, 11),
    Allergen.MUSTARD: frozenset({"H013", "C026"}),
    Allergen.SOY: _codes("B", 24, 25),
    Allergen.FISH: _codes("P", 1, 92) | _codes("S", 1, 6),
    Allergen.CRUSTACEAN: _codes("Q", 1, 5) | _codes("Q", 7, 8) | _codes("S", 7, 10),
    Allergen.MOLLUSC: _codes("R", 1, 7) | {"Q006"},
}


# The oil is not specified, and any of these may be used. Filters treat them as present.
_UNSPECIFIED_OIL_RISKS = frozenset(
    {Allergen.PEANUT, Allergen.MUSTARD, Allergen.SESAME, Allergen.SOY}
)


def allergen_risks(dish: Dish) -> frozenset[Allergen]:
    """Every allergen a dish contains or may contain. Use this, not tags.allergens, to filter."""
    risks = set(dish.tags.allergens) | set(dish.tags.may_contain)
    if "X_OIL" in dish.ingredients:
        risks |= _UNSPECIFIED_OIL_RISKS
    return frozenset(risks)


def _is_flesh(code: str) -> bool:
    return code[0] in "NOPQRS"


def derive_tags(ingredients: Iterable[str]) -> dict[str, Any]:
    """The safety tags that follow from a list of food codes."""
    codes = set(ingredients)
    egg = bool(codes & _ALLERGEN_CODES[Allergen.EGG])
    veg = not egg and not any(_is_flesh(c) for c in codes)
    return {
        "veg": veg,
        "vegan": veg and not codes & _DAIRY,
        "jain": veg and not codes & _JAIN_EXCLUDED,
        "contains_egg": egg,
        "contains_onion_garlic": bool(codes & _ONION_GARLIC),
        "allergens": tuple(a for a in Allergen if codes & _ALLERGEN_CODES[a]),
    }


# --- loading ---------------------------------------------------------------------------------


class FoodDataError(ValueError):
    """The food data files are inconsistent. Never carry on with a guess."""


def _load_ifct(path: Path) -> dict[str, Food]:
    foods = {}
    with path.open(encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            cells = {n: row[n] for n in NUTRIENTS}
            foods[row["code"]] = Food(
                code=row["code"],
                name=row["name"],
                food_group=row["food_group"],
                source="IFCT 2017",
                pdf_page=int(row["pdf_page"]),
                nutrients={
                    n: None if cell == "" else 0.0 if cell == "bdl" else float(cell)
                    for n, cell in cells.items()
                },
                below_detection=frozenset(n for n, cell in cells.items() if cell == "bdl"),
                note=SUSPECT_FOODS.get(row["code"]),
            )
    return foods


def _load_standins(path: Path, ifct: Mapping[str, Food], constants: Constants) -> dict[str, Food]:
    def factor(key: str) -> float:
        return constants.get(key, age_band="any", state="any").number

    foods = {}
    for entry in yaml.safe_load(path.read_text(encoding="utf-8"))["foods"]:
        if "copy_of" in entry:
            original = ifct[entry["copy_of"]]
            nutrients, below = original.nutrients, original.below_detection
        else:
            macros = entry["macros"]
            nutrients = {n: None for n in NUTRIENTS} | {k: float(v) for k, v in macros.items()}
            # Protein is 0 in every stand-in, so only fat and carbohydrate carry energy.
            if macros["protein_g"] != 0:
                raise FoodDataError(f"{entry['code']}: stand-ins with protein are not supported")
            nutrients["energy_kj"] = macros["fat_g"] * factor("food_energy_fat") + macros[
                "carbohydrate_g"
            ] * factor("food_energy_carbohydrate")
            below = frozenset()
        foods[entry["code"]] = Food(
            code=entry["code"],
            name=entry["name"],
            food_group="Stand-in",
            source="stand-in",
            pdf_page=None,
            nutrients=nutrients,
            below_detection=below,
            note=entry["assumption"],
        )
    return foods


def _check_dish(dish: Dish, foods: Mapping[str, Food]) -> None:
    for code, grams in dish.ingredients.items():
        if code not in foods:
            raise FoodDataError(f"{dish.id}: unknown food code {code}")
        if code in SUSPECT_FOODS:
            raise FoodDataError(f"{dish.id}: {code} must not be used. {SUSPECT_FOODS[code]}")
        if not 0 < grams < 1000:
            raise FoodDataError(f"{dish.id}: implausible weight {grams} g for {code}")
    for tag, expected in derive_tags(dish.ingredients).items():
        written = getattr(dish.tags, tag)
        if tag == "allergens":
            written, expected = set(written), set(expected)
        if written != expected:
            raise FoodDataError(f"{dish.id}: tag {tag} disagrees with the ingredients")


# --- queries ---------------------------------------------------------------------------------


def _suits(dish: Dish, diet: DietType) -> bool:
    tags = dish.tags
    if diet is DietType.VEGETARIAN:
        return tags.veg
    if diet is DietType.VEGAN:
        return tags.vegan
    if diet is DietType.JAIN:
        return tags.jain
    if diet is DietType.EGGETARIAN:
        return not any(_is_flesh(c) for c in dish.ingredients)
    return True


class FoodDB:
    def __init__(
        self, foods: Mapping[str, Food], dishes: Collection[Dish], constants: Constants
    ) -> None:
        self._foods = dict(foods)
        self._constants = constants
        self._dishes: dict[str, Dish] = {}
        for dish in dishes:
            if dish.id in self._dishes:
                raise FoodDataError(f"duplicate dish id {dish.id}")
            _check_dish(dish, self._foods)
            self._dishes[dish.id] = dish

    def food(self, code: str) -> Food:
        return self._foods[code]

    def foods(self) -> list[Food]:
        return list(self._foods.values())

    def search_foods(self, text: str) -> list[Food]:
        wanted = text.casefold().strip()
        return [f for f in self._foods.values() if wanted and wanted in f.name.casefold()]

    def dish(self, dish_id: str) -> Dish:
        return self._dishes[dish_id]

    def dishes(
        self,
        *,
        diet: DietType | None = None,
        exclude_allergens: Collection[Allergen | str] = (),
        without_onion_garlic: bool = False,
        region: Region | None = None,
        meal_slot: MealSlot | None = None,
    ) -> list[Dish]:
        """Dishes passing every filter. An unrecognised allergen raises rather than passes."""
        if isinstance(exclude_allergens, str):
            raise TypeError("exclude_allergens must be a collection, not one string")
        excluded = {Allergen(a) for a in exclude_allergens}
        return [
            d
            for d in self._dishes.values()
            if (diet is None or _suits(d, DietType(diet)))
            and not excluded & allergen_risks(d)
            and not (without_onion_garlic and d.tags.contains_onion_garlic)
            and (region is None or d.tags.region == region)
            and (meal_slot is None or meal_slot in d.tags.meal_slot)
        ]

    def nutrition(self, dish_id: str) -> DishNutrition:
        dish = self.dish(dish_id)
        factor = self._constants.default(f"cooking_yield_{dish.category}").number
        weight = sum(dish.ingredients.values())
        cooked = weight * factor
        serving = {n: self._total(dish, n) for n in NUTRIENTS}
        kj_per_kcal = self._constants.get(
            "kilojoules_per_kilocalorie", age_band="any", state="any"
        ).number
        serving["energy_kcal"] = _scaled(serving["energy_kj"], 1 / kj_per_kcal)
        return DishNutrition(
            dish_id=dish.id,
            ingredient_weight_g=round(weight, 1),
            cooked_weight_g=round(cooked, 1),
            yield_factor=factor,
            yield_verified=False,
            per_serving=serving,
            per_100g_cooked={n: _scaled(t, 100 / cooked) for n, t in serving.items()},
            uses_stand_ins=tuple(
                c for c in dish.ingredients if self._foods[c].source == "stand-in"
            ),
            notes=NOTES,
        )

    def _total(self, dish: Dish, nutrient: str) -> NutrientTotal:
        known: list[float] = []
        missing: list[str] = []
        for code, grams in dish.ingredients.items():
            value = self._foods[code].nutrients[nutrient]
            if value is None:
                missing.append(code)
            else:
                known.append(value * grams / 100)
        return NutrientTotal(
            amount=round(sum(known), 4) if known else None,
            complete=not missing,
            missing=tuple(missing),
        )


def _scaled(total: NutrientTotal, factor: float) -> NutrientTotal:
    amount = None if total.amount is None else round(total.amount * factor, 4)
    return total.model_copy(update={"amount": amount})


def load_foods(constants: Constants) -> dict[str, Food]:
    ifct = _load_ifct(IFCT_PATH)
    return ifct | _load_standins(STANDINS_PATH, ifct, constants)


@lru_cache
def load_food_db() -> FoodDB:
    constants = load_constants()
    data = yaml.safe_load(DISHES_PATH.read_text(encoding="utf-8"))
    dishes = [Dish.model_validate(entry) for entry in data["dishes"]]
    return FoodDB(load_foods(constants), dishes, constants)
