"""Food composition and dish models."""

from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field


class Allergen(StrEnum):
    MILK = "milk"
    EGG = "egg"
    GLUTEN = "gluten"
    PEANUT = "peanut"
    TREE_NUTS = "tree_nuts"
    SESAME = "sesame"
    MUSTARD = "mustard"
    SOY = "soy"
    FISH = "fish"
    CRUSTACEAN = "crustacean"
    MOLLUSC = "mollusc"


class Region(StrEnum):
    NORTH = "north"
    SOUTH = "south"
    EAST = "east"
    WEST = "west"
    PAN_INDIA = "pan_india"


class MealSlot(StrEnum):
    BREAKFAST = "breakfast"
    LUNCH = "lunch"
    SNACK = "snack"
    DINNER = "dinner"


class _Frozen(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Food(_Frozen):
    code: str
    name: str
    food_group: str
    source: str  # "IFCT 2017" or "stand-in"
    pdf_page: int | None
    nutrients: dict[str, float | None]  # per 100 g edible portion; None = not reported
    below_detection: frozenset[str]  # blank in IFCT, counted as 0
    note: str | None = None


class DishTags(_Frozen):
    veg: bool
    vegan: bool
    jain: bool
    contains_egg: bool
    contains_onion_garlic: bool
    allergens: tuple[Allergen, ...]  # from the listed ingredients
    may_contain: tuple[Allergen, ...] = ()  # common recipe variations; filtered like allergens
    region: Region
    meal_slot: tuple[MealSlot, ...] = Field(min_length=1)


class Dish(_Frozen):
    id: str
    name: str
    category: str  # selects the cooking yield factor
    ingredients: dict[str, float] = Field(min_length=1)  # food code -> grams per serving
    tags: DishTags


class NutrientTotal(_Frozen):
    amount: float | None  # sum over the ingredients that report it; None if none does
    complete: bool  # False: the true amount is unknown and may be higher
    missing: tuple[str, ...]  # food codes with no value


class DishNutrition(_Frozen):
    dish_id: str
    ingredient_weight_g: float
    cooked_weight_g: float
    yield_factor: float
    yield_verified: bool
    per_serving: dict[str, NutrientTotal]
    per_100g_cooked: dict[str, NutrientTotal]
    uses_stand_ins: tuple[str, ...]
    notes: tuple[str, ...]
