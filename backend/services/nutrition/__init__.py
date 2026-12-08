"""Deterministic daily-targets engine: pure functions, no I/O, no AI."""

from backend.services.nutrition.constants import ConstantError, Constants
from backend.services.nutrition.engine import compute_targets

__all__ = ["ConstantError", "Constants", "compute_targets"]
