"""Shared builders for the targets-engine tests."""

from fractions import Fraction
from math import floor
from typing import Any

from backend.models.profile import HealthProfile
from backend.models.targets import DailyTargets
from backend.services.constants_loader import load_constants
from backend.services.nutrition import compute_targets

MICRONUTRIENTS = (
    "iron",
    "calcium",
    "zinc",
    "folate",
    "vitamin_b12",
    "vitamin_a",
    "vitamin_c",
    "vitamin_d",
    "magnesium",
)


def payload(**changes: Any) -> dict[str, Any]:
    """A valid request body: the 25-year-old, 65 kg, sedentary reference man."""
    base: dict[str, Any] = {
        "age": 25,
        "sex": "male",
        "height_cm": 170,
        "weight_kg": 65,
        "activity": "sedentary",
        "goal": "maintain",
        "diet_type": "non_vegetarian",
    }
    return base | changes


def woman(**changes: Any) -> dict[str, Any]:
    return payload(**({"sex": "female", "height_cm": 160, "weight_kg": 55} | changes))


def expected_shown_bmi(height_cm: float, weight_kg: float) -> float:
    """BMI as it should be displayed, worked in exact fractions.

    Cut off at one decimal; just above 27.5 (below 27.6) two decimals, at least 27.51.
    """
    bmi = Fraction(str(weight_kg)) / (Fraction(str(height_cm)) / 100) ** 2
    if Fraction("27.5") < bmi < Fraction("27.6"):
        return max(floor(bmi * 100), 2751) / 100
    return floor(bmi * 10) / 10


def targets(body: dict[str, Any]) -> DailyTargets:
    return compute_targets(HealthProfile(**body), load_constants())
