"""Portion solver: scale each dish so every meal lands near its energy share.

Pure code. Each meal's energy must be within a tolerance of its target and the day's protein must
reach its target. Between the limits the solver keeps each meal as close to its target as it can.
"""

import math
from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np
from scipy.optimize import linprog

_EPS = 1e-9
_STEP = 0.05  # portions are shown in steps of 5% of a serving


class PortionError(ValueError):
    """The portions cannot be solved for this input."""


@dataclass(frozen=True)
class MealInput:
    energy_kcal: float  # one standard serving
    protein_g: float  # one standard serving
    max_scale: float  # safety ceiling for this dish (for example from a sodium cap)


@dataclass(frozen=True)
class PortionResult:
    scales: tuple[float, ...]
    energy_within_tolerance: tuple[bool, ...]
    energy_kcal: float
    protein_g: float
    protein_met: bool


def scale_range(
    meal: MealInput, target_kcal: float, *, scale_min: float, scale_max: float, tolerance: float
) -> tuple[float, float] | None:
    """Scales that put this meal within tolerance of its target, or None if there are none."""
    ideal = target_kcal / meal.energy_kcal
    low = max(scale_min, (1 - tolerance) * ideal)
    high = min(scale_max, meal.max_scale, (1 + tolerance) * ideal)
    return (low, high) if low <= high + _EPS else None


def _bounds(
    meals: Sequence[MealInput],
    targets: Sequence[float],
    scale_min: float,
    scale_max: float,
    tolerance: float,
) -> list[tuple[float, float]]:
    bounds = []
    for meal, target in zip(meals, targets, strict=True):
        ceiling = min(scale_max, meal.max_scale)
        if ceiling < scale_min - _EPS:
            raise PortionError("a dish cannot be served at the minimum portion safely")
        fit = scale_range(
            meal, target, scale_min=scale_min, scale_max=scale_max, tolerance=tolerance
        )
        bounds.append(fit or (scale_min, ceiling))
    return bounds


def _solve(
    meals: Sequence[MealInput],
    targets: Sequence[float],
    bounds: Sequence[tuple[float, float]],
    protein_target: float | None,
) -> list[float] | None:
    """Minimise the summed relative energy miss, with protein at its target if asked."""
    n = len(meals)
    cost = np.concatenate([np.zeros(n), np.ones(n)])
    rows: list[np.ndarray] = []
    rhs: list[float] = []
    for i, (meal, target) in enumerate(zip(meals, targets, strict=True)):
        slope = meal.energy_kcal / target
        up = np.zeros(2 * n)
        up[i], up[n + i] = slope, -1.0
        down = np.zeros(2 * n)
        down[i], down[n + i] = -slope, -1.0
        rows += [up, down]
        rhs += [1.0, -1.0]  # slope*x - 1 <= d  and  1 - slope*x <= d
    if protein_target is not None:
        row = np.zeros(2 * n)
        row[:n] = [-m.protein_g for m in meals]
        rows.append(row)
        rhs.append(-protein_target)
    result = linprog(
        cost,
        A_ub=np.array(rows),
        b_ub=np.array(rhs),
        bounds=[*bounds, *[(0, None)] * n],
        method="highs",
    )
    if result.status == 2:  # infeasible
        return None
    if result.status != 0:
        raise PortionError(f"the portion solver stopped early: {result.message}")
    assert result.x is not None  # status 0 always has a solution
    return [float(v) for v in result.x[:n]]


def _holds(
    scales: Sequence[float],
    meals: Sequence[MealInput],
    bounds: Sequence[tuple[float, float]],
    protein_target: float | None,
) -> bool:
    if any(
        not low - _EPS <= s <= high + _EPS for s, (low, high) in zip(scales, bounds, strict=True)
    ):
        return False
    protein = sum(s * m.protein_g for s, m in zip(scales, meals, strict=True))
    return protein_target is None or protein >= protein_target - _EPS


def _rounded(
    scales: Sequence[float],
    meals: Sequence[MealInput],
    bounds: Sequence[tuple[float, float]],
    protein_target: float | None,
) -> list[float]:
    """The solution in 5% steps if that still keeps every limit; otherwise as solved."""
    for snap in (round, math.ceil, math.floor):
        candidate = [round(snap(s / _STEP) * _STEP, 2) for s in scales]
        if _holds(candidate, meals, bounds, protein_target):
            return candidate
    return list(scales)


def solve_portions(
    meals: Sequence[MealInput],
    target_kcal: Sequence[float],
    protein_target_g: float,
    *,
    scale_min: float,
    scale_max: float,
    tolerance: float,
) -> PortionResult:
    """Scales for each meal. Energy within tolerance where the dish allows it; protein at or above
    target where that is possible without leaving the energy limits (`protein_met` says which)."""
    if not meals or len(meals) != len(target_kcal):
        raise PortionError("need one energy target per meal")
    if any(m.energy_kcal <= 0 or m.protein_g < 0 or m.max_scale <= 0 for m in meals):
        raise PortionError("a dish has no usable energy or protein value")
    if any(t <= 0 for t in target_kcal):
        raise PortionError("energy targets must be above zero")

    bounds = _bounds(meals, target_kcal, scale_min, scale_max, tolerance)
    solved = _solve(meals, target_kcal, bounds, protein_target_g)
    wanted: float | None = protein_target_g
    if solved is None:
        wanted = None
        solved = _solve(meals, target_kcal, bounds, None)
        if solved is None:
            raise PortionError("no portions satisfy the limits")
    scales = _rounded(solved, meals, bounds, wanted)

    within = tuple(
        scale_range(m, t, scale_min=scale_min, scale_max=scale_max, tolerance=tolerance) is not None
        and abs(s * m.energy_kcal - t) <= tolerance * t + _EPS
        for s, m, t in zip(scales, meals, target_kcal, strict=True)
    )
    protein = sum(s * m.protein_g for s, m in zip(scales, meals, strict=True))
    return PortionResult(
        scales=tuple(scales),
        energy_within_tolerance=within,
        energy_kcal=sum(s * m.energy_kcal for s, m in zip(scales, meals, strict=True)),
        protein_g=protein,
        protein_met=protein >= protein_target_g - _EPS,
    )
