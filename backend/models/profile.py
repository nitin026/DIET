"""Input model for the targets engine."""

from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field, model_validator

from backend.data.limits import input_range

_AGE = input_range("age")
_HEIGHT = input_range("height_cm")
_WEIGHT = input_range("weight_kg")
_WAIST = input_range("waist_cm")
_TRIMESTER = input_range("pregnancy_trimester")
_LACTATION = input_range("lactation_months")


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

    age: int = Field(ge=_AGE[0], le=_AGE[1])
    sex: Sex
    height_cm: float = Field(ge=_HEIGHT[0], le=_HEIGHT[1], allow_inf_nan=False)
    weight_kg: float = Field(
        ge=_WEIGHT[0],
        le=_WEIGHT[1],
        allow_inf_nan=False,
        description="Pre-pregnancy weight if pregnant.",
    )
    waist_cm: float | None = Field(default=None, ge=_WAIST[0], le=_WAIST[1], allow_inf_nan=False)
    activity: Activity
    goal: Goal
    diet_type: DietType
    conditions: tuple[Condition, ...] = Field(default=(Condition.NONE,), min_length=1)
    # strict: JSON true/false must not be read as trimester 1 or month 0.
    pregnancy_trimester: int | None = Field(
        default=None, ge=_TRIMESTER[0], le=_TRIMESTER[1], strict=True
    )
    lactation_months: int | None = Field(
        default=None, ge=_LACTATION[0], le=_LACTATION[1], strict=True
    )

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
