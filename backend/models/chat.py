"""Request model for POST /api/chat."""

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from backend.models.exclusion import DietPattern, ExclusionProfile, Fast
from backend.models.food import Allergen
from backend.models.plan import ALLOWED_REFINEMENTS, DEFAULT_PATTERN, MealPlan
from backend.models.profile import Condition, HealthProfile

MAX_MESSAGE_CHARS = 1000


class ChatRequest(BaseModel):
    """One question. There is no history: each question is answered on its own."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    message: str = Field(min_length=1, max_length=MAX_MESSAGE_CHARS)
    profile: HealthProfile | None = None
    diet: DietPattern | None = None  # defaults from profile.diet_type
    allergens: frozenset[Allergen] = frozenset()
    fasting: frozenset[Fast] = frozenset()
    plan: MealPlan | None = None

    @field_validator("message")
    @classmethod
    def not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("message is empty")
        return value.strip()

    @model_validator(mode="after")
    def check_diet(self) -> "ChatRequest":
        if (
            self.profile is not None
            and self.diet is not None
            and self.diet not in ALLOWED_REFINEMENTS[self.profile.diet_type]
        ):
            raise ValueError(f"diet {self.diet.value} does not fit the profile's diet type")
        return self

    @property
    def pattern(self) -> DietPattern:
        if self.diet is not None:
            return self.diet
        if self.profile is not None:
            return DEFAULT_PATTERN[self.profile.diet_type]
        return DietPattern.NON_VEGETARIAN  # no profile: no diet is known to restrict

    def exclusion_profile(self) -> ExclusionProfile:
        """What the answer guard checks every food against. Never sent to a model."""
        return ExclusionProfile(
            diet=self.pattern,
            allergens=self.allergens,
            fasting=self.fasting,
            conditions=self.profile.conditions if self.profile else (Condition.NONE,),
        )
