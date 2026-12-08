"""Shared builders for the targets-engine tests."""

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


def targets(body: dict[str, Any]) -> DailyTargets:
    return compute_targets(HealthProfile(**body), load_constants())
