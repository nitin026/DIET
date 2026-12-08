"""Input model for the targets engine."""

from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field, model_validator


class Sex(StrEnum):
    MALE = "male"
    FEMALE = "female"


class Activity(StrEnum):
    SEDENTARY = "sedentary"
    MODERATE = "moderate"
    HEAVY = "heavy"


class Goal(StrEnum):
    LOSE = "lose"
    MAINTAIN = "maintain"
    GAIN = "gain"


class DietType(StrEnum):
    VEGETARIAN = "vegetarian"
    VEGAN = "vegan"
    JAIN = "jain"
    EGGETARIAN = "eggetarian"
    NON_VEGETARIAN = "non_vegetarian"


class Condition(StrEnum):
    T2DM = "t2dm"
    HYPERTENSION = "hypertension"
    PCOS = "pcos"
    CKD = "ckd"
    ANAEMIA = "anaemia"
    NONE = "none"


class HealthProfile(BaseModel):
    # Unknown fields are rejected so a misspelt pregnancy field cannot be silently dropped.
    model_config = ConfigDict(extra="forbid", frozen=True)

    age: int = Field(ge=18, le=59)
    sex: Sex
    height_cm: float = Field(ge=120, le=230, allow_inf_nan=False)
    weight_kg: float = Field(
        ge=30, le=250, allow_inf_nan=False, description="Pre-pregnancy weight if pregnant."
    )
    waist_cm: float | None = Field(default=None, ge=40, le=200, allow_inf_nan=False)
    activity: Activity
    goal: Goal
    diet_type: DietType
    conditions: tuple[Condition, ...] = Field(default=(Condition.NONE,), min_length=1)
    # strict: JSON true/false must not be read as trimester 1 or month 0.
    pregnancy_trimester: int | None = Field(default=None, ge=1, le=3, strict=True)
    lactation_months: int | None = Field(default=None, ge=0, le=12, strict=True)

    @model_validator(mode="after")
    def check_combinations(self) -> "HealthProfile":
        if Condition.NONE in self.conditions and len(self.conditions) > 1:
            raise ValueError("`none` cannot be combined with other conditions")
        if len(set(self.conditions)) != len(self.conditions):
            raise ValueError("conditions must not repeat")
        pregnant = self.pregnancy_trimester is not None
        lactating = self.lactation_months is not None
        if pregnant and lactating:
            raise ValueError("give either pregnancy_trimester or lactation_months, not both")
        if self.sex is Sex.MALE and (pregnant or lactating):
            raise ValueError("pregnancy and lactation apply only to female profiles")
        return self
