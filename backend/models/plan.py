"""Request and response models for the 7-day planner."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from backend.models.exclusion import DietPattern, Fast
from backend.models.food import Allergen, NutrientTotal, Region
from backend.models.profile import DietType, HealthProfile
from backend.models.targets import DISCLAIMER

# A more specific diet may refine the profile's diet type, never loosen it.
ALLOWED_REFINEMENTS: dict[DietType, frozenset[DietPattern]] = {
    DietType.VEGETARIAN: frozenset({DietPattern.VEGETARIAN, DietPattern.SATTVIC}),
    DietType.VEGAN: frozenset({DietPattern.VEGAN}),
    DietType.JAIN: frozenset({DietPattern.JAIN}),
    DietType.EGGETARIAN: frozenset({DietPattern.EGGETARIAN}),
    DietType.NON_VEGETARIAN: frozenset(
        {DietPattern.NON_VEGETARIAN, DietPattern.HALAL, DietPattern.PESCATARIAN}
    ),
}
DEFAULT_PATTERN: dict[DietType, DietPattern] = {
    DietType.VEGETARIAN: DietPattern.VEGETARIAN,
    DietType.VEGAN: DietPattern.VEGAN,
    DietType.JAIN: DietPattern.JAIN,
    DietType.EGGETARIAN: DietPattern.EGGETARIAN,
    DietType.NON_VEGETARIAN: DietPattern.NON_VEGETARIAN,
}


class PlanRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    profile: HealthProfile
    diet: DietPattern | None = None  # defaults from profile.diet_type
    allergens: frozenset[Allergen] = frozenset()
    fasting: frozenset[Fast] = frozenset()
    cuisine: Region = Region.PAN_INDIA  # pan_india: no regional preference

    @model_validator(mode="after")
    def check_diet(self) -> "PlanRequest":
        if self.diet is not None and self.diet not in ALLOWED_REFINEMENTS[self.profile.diet_type]:
            raise ValueError(f"diet {self.diet.value} does not fit the profile's diet type")
        return self

    @property
    def pattern(self) -> DietPattern:
        return self.diet or DEFAULT_PATTERN[self.profile.diet_type]


class PlannedMeal(BaseModel):
    slot: str  # breakfast, morning_snack, lunch, evening_snack, dinner
    dish_id: str
    dish_name: str
    scale: float  # multiple of the standard serving
    energy_kcal: float | None
    protein_g: float | None
    target_energy_kcal: float
    energy_within_tolerance: bool
    chosen_by: Literal["model", "fallback", "template"]
    warnings: list[str]


class PlannedDay(BaseModel):
    day: int = Field(ge=1)
    source: Literal["llm", "template"]
    meals: list[PlannedMeal]
    nutrition: dict[str, NutrientTotal]  # sum over the day, from IFCT; includes energy_kcal
    protein_target_met: bool
    warnings: list[str]


class MealPlan(BaseModel):
    source: Literal["llm", "template", "mixed"]
    energy_target_kcal: float
    protein_target_g: float
    days: list[PlannedDay]
    notes: list[str]
    warnings: list[str]  # from the targets engine, plus referrals; show them with the plan
    disclaimer: str = DISCLAIMER
