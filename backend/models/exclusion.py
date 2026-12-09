"""Input and result models for the dish exclusion check."""

from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field, model_validator

from backend.models.food import Allergen
from backend.models.profile import Condition


class DietPattern(StrEnum):
    VEGETARIAN = "vegetarian"
    EGGETARIAN = "eggetarian"
    VEGAN = "vegan"
    JAIN = "jain"
    SATTVIC = "sattvic"
    HALAL = "halal"
    PESCATARIAN = "pescatarian"
    NON_VEGETARIAN = "non_vegetarian"


class Fast(StrEnum):
    NAVRATRI = "navratri"
    EKADASHI = "ekadashi"


class ExclusionProfile(BaseModel):
    """What a dish must not contain for this person. Unknown values are rejected, not ignored."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    diet: DietPattern
    allergens: frozenset[Allergen] = frozenset()
    fasting: frozenset[Fast] = frozenset()
    conditions: tuple[Condition, ...] = Field(default=(Condition.NONE,), min_length=1)

    @model_validator(mode="after")
    def check_conditions(self) -> "ExclusionProfile":
        if Condition.NONE in self.conditions and len(self.conditions) > 1:
            raise ValueError("`none` cannot be combined with other conditions")
        if len(set(self.conditions)) != len(self.conditions):
            raise ValueError("conditions must not repeat")
        return self


class Reason(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    rule: str  # e.g. "allergy:peanut", "diet:jain", "fasting:navratri", "condition:t2dm"
    ingredient: str | None  # food code, or None for a whole-dish reason
    message: str


class ExclusionResult(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    dish_id: str
    allowed: bool
    reasons: tuple[Reason, ...]  # empty exactly when allowed
    warnings: tuple[str, ...]  # shown to the user; they never make a dish rejected
    sodium_mg: float | None = None  # lower bound for the dish; set only when a sodium cap applied
    sodium_cap_mg: float | None = None
