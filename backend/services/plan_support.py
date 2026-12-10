"""Deterministic parts of the 7-day planner: dish checks, fallbacks, portions, day totals.

A model only suggests dish IDs. Everything here decides whether a dish is allowed, how much of it
is served, and what the day adds up to. Nothing a model writes is trusted.
"""

import math
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from typing import Literal

from backend.models.exclusion import ExclusionProfile
from backend.models.food import Dish, MealSlot, NutrientTotal, Region
from backend.models.plan import PlannedDay, PlannedMeal
from backend.services.exclusions import check_dish
from backend.services.food_db import NOTES, FoodDB
from backend.services.nutrition import Constants
from backend.services.portions import (
    MealInput,
    PortionError,
    PortionResult,
    scale_range,
    solve_portions,
)

PLAN_SLOTS: tuple[tuple[str, MealSlot], ...] = (
    ("breakfast", MealSlot.BREAKFAST),
    ("morning_snack", MealSlot.SNACK),
    ("lunch", MealSlot.LUNCH),
    ("evening_snack", MealSlot.SNACK),
    ("dinner", MealSlot.DINNER),
)
SLOT_NAMES = tuple(name for name, _ in PLAN_SLOTS)
_SODIUM_MARGIN = 0.999  # stay just under the sodium cap, so rounding cannot cross it


class NoSafePlan(RuntimeError):
    """No dish in the database fits this person for a meal. The plan cannot be made."""

    def __init__(self, message: str, slot: str = "") -> None:
        super().__init__(message)
        self.slot = slot


class PlanSafetyError(RuntimeError):
    """A finished day failed the final exclusion check. It must never be returned."""


@dataclass(frozen=True)
class Limits:
    shares: tuple[float, ...]  # fraction of daily energy for each plan slot
    scale_min: float
    scale_max: float
    tolerance: float  # fraction


def load_limits(constants: Constants) -> Limits:
    shares = tuple(float(s) / 100 for s in constants.default_list("meal_energy_shares_percent"))
    if len(shares) != len(PLAN_SLOTS) or abs(sum(shares) - 1.0) > 1e-9:
        raise ValueError("meal_energy_shares_percent must give one share per slot, adding to 100")
    return Limits(
        shares=shares,
        scale_min=constants.default("portion_scale_min").number,
        scale_max=constants.default("portion_scale_max").number,
        tolerance=constants.default("meal_energy_tolerance_percent").number / 100,
    )


@dataclass(frozen=True)
class Assessment:
    dish_id: str
    blocking: tuple[str, ...]  # safety, slot or data reasons: the dish cannot be used
    scale_issue: str | None  # energy cannot be brought near the target by scaling
    energy_kcal: float | None
    protein_g: float
    max_scale: float
    scale_gap: float  # how far outside the allowed scales the ideal one is (log); 0 when it fits

    @property
    def ok(self) -> bool:
        return not self.blocking and self.scale_issue is None

    @property
    def reasons(self) -> tuple[str, ...]:
        return self.blocking + ((self.scale_issue,) if self.scale_issue else ())


@dataclass(frozen=True)
class Pick:
    dish_id: str
    chosen_by: Literal["model", "fallback", "template"]


class PlanContext:
    def __init__(
        self,
        db: FoodDB,
        profile: ExclusionProfile,
        *,
        energy_kcal: float,
        protein_g: float,
        cuisine: Region,
        limits: Limits,
    ) -> None:
        self.db = db
        self.profile = profile
        self.energy_kcal = energy_kcal
        self.protein_g = protein_g
        self.cuisine = cuisine
        self.limits = limits
        self.targets = tuple(energy_kcal * share for share in limits.shares)
        self._assessed: dict[tuple[str, int], Assessment] = {}
        self._dish_ids = sorted(d.id for d in db.dishes())

    # --- one dish in one slot --------------------------------------------------------------

    def assess(self, dish_id: str, slot_index: int) -> Assessment:
        key = (dish_id, slot_index)
        if key not in self._assessed:
            self._assessed[key] = self._assess(dish_id, slot_index)
        return self._assessed[key]

    def _assess(self, dish_id: str, slot_index: int) -> Assessment:
        try:
            dish = self.db.dish(dish_id)
        except KeyError:
            return Assessment(dish_id, ("not a dish ID in the database",), None, None, 0, 0, 0)
        _, meal_slot = PLAN_SLOTS[slot_index]
        blocking: list[str] = []
        if meal_slot not in dish.tags.meal_slot:
            blocking.append(f"{dish.name} is not served as {meal_slot.value}")
        result = check_dish(dish, self.profile, meal_slot=meal_slot, db=self.db)
        blocking += [reason.message for reason in result.reasons]

        max_scale = math.inf
        if result.sodium_mg and result.sodium_cap_mg:
            max_scale = result.sodium_cap_mg / result.sodium_mg * _SODIUM_MARGIN

        nutrition = self.db.nutrition(dish_id).per_serving
        energy = nutrition["energy_kcal"].amount
        protein = nutrition["protein_g"].amount or 0.0
        if energy is None or energy <= 0:
            blocking.append(f"{dish.name} has no energy value")
            return Assessment(dish_id, tuple(blocking), None, None, protein, max_scale, 0)

        limits = self.limits
        meal = MealInput(energy, protein, max_scale)
        target = self.targets[slot_index]
        fit = scale_range(
            meal,
            target,
            scale_min=limits.scale_min,
            scale_max=limits.scale_max,
            tolerance=limits.tolerance,
        )
        issue = None
        gap = 0.0
        if fit is None:
            ideal = target / energy
            gap = max(
                0.0,
                math.log(limits.scale_min / ideal),
                math.log(ideal / min(limits.scale_max, max_scale)),
            )
            issue = (
                f"One serving is {energy:.0f} kcal, which cannot be scaled between "
                f"{limits.scale_min:g}x and {limits.scale_max:g}x to reach about "
                f"{target:.0f} kcal for this meal"
            )
        return Assessment(dish_id, tuple(blocking), issue, energy, protein, max_scale, gap)

    # --- choosing --------------------------------------------------------------------------

    def _in_cuisine(self, dish: Dish) -> bool:
        return self.cuisine is Region.PAN_INDIA or dish.tags.region in (
            self.cuisine,
            Region.PAN_INDIA,
        )

    def menu(self, slot_index: int) -> list[Assessment]:
        """Dishes usable in this slot, the cuisine's own first choice, protein-dense first."""
        usable = [a for i in self._dish_ids if (a := self.assess(i, slot_index)).ok]
        local = [a for a in usable if self._in_cuisine(self.db.dish(a.dish_id))]
        return sorted(local or usable, key=_density_key)

    def best_allowed(
        self, slot_index: int, used_today: Collection[str], recent: Collection[str]
    ) -> Assessment:
        """The most protein-dense allowed dish for the slot, avoiding repeats where it can."""
        pool = [a for a in self.menu(slot_index) if a.dish_id not in used_today]
        fresh = [a for a in pool if a.dish_id not in recent]
        if fresh or pool:
            return (fresh or pool)[0]
        # Nothing scales to the target: take a safe dish that gets closest. Never an unsafe one.
        safe = [
            a
            for i in self._dish_ids
            if not (a := self.assess(i, slot_index)).blocking and i not in used_today
        ]
        if not safe:
            slot = SLOT_NAMES[slot_index]
            raise NoSafePlan(f"No dish in the database fits every restriction for {slot}.", slot)
        return min(safe, key=lambda a: (a.scale_gap, *_density_key(a)))

    # --- a whole day -----------------------------------------------------------------------

    def finish_day(
        self, day: int, source: Literal["llm", "template"], picks: Sequence[Pick]
    ) -> PlannedDay:
        """Portions, totals and the final exclusion check for five chosen dishes."""
        if len(picks) != len(PLAN_SLOTS):
            raise PlanSafetyError("a day needs one dish for each meal")
        if len({p.dish_id for p in picks}) != len(picks):
            raise PlanSafetyError("a dish appears twice in one day")
        assessed = [self.assess(p.dish_id, i) for i, p in enumerate(picks)]
        if any(a.blocking or a.energy_kcal is None for a in assessed):
            raise PlanSafetyError("a chosen dish is not allowed")
        limits = self.limits
        try:
            portions = solve_portions(
                [MealInput(a.energy_kcal or 0, a.protein_g, a.max_scale) for a in assessed],
                self.targets,
                self.protein_g,
                scale_min=limits.scale_min,
                scale_max=limits.scale_max,
                tolerance=limits.tolerance,
            )
        except PortionError as error:
            raise PlanSafetyError(str(error)) from error

        meals = self._meals(picks, assessed, portions)
        problems, warnings = self._final_check(meals)
        if problems:
            raise PlanSafetyError("; ".join(problems))
        if not portions.protein_met:
            warnings.append(
                f"Protein reaches {portions.protein_g:.0f} g of the {self.protein_g:.0f} g "
                "target: these dishes cannot reach it without leaving the energy limits."
            )
        warnings += NOTES
        return PlannedDay(
            day=day,
            source=source,
            meals=meals,
            nutrition=self._day_nutrition(meals),
            protein_target_met=portions.protein_met,
            warnings=_unique(warnings),
        )

    def _meals(
        self, picks: Sequence[Pick], assessed: Sequence[Assessment], portions: PortionResult
    ) -> list[PlannedMeal]:
        meals = []
        for i, (pick, a) in enumerate(zip(picks, assessed, strict=True)):
            scale = portions.scales[i]
            within = portions.energy_within_tolerance[i]
            note = [] if within else [f"{a.scale_issue or 'Energy is outside the 10% limit'}."]
            meals.append(
                PlannedMeal(
                    slot=SLOT_NAMES[i],
                    dish_id=pick.dish_id,
                    dish_name=self.db.dish(pick.dish_id).name,
                    scale=scale,
                    energy_kcal=None if a.energy_kcal is None else round(a.energy_kcal * scale, 1),
                    protein_g=round(a.protein_g * scale, 1),
                    target_energy_kcal=round(self.targets[i], 1),
                    energy_within_tolerance=within,
                    chosen_by=pick.chosen_by,
                    warnings=note,
                )
            )
        return meals

    def _final_check(self, meals: Sequence[PlannedMeal]) -> tuple[list[str], list[str]]:
        """Run the exclusion check on each meal as served: scaled, so sodium counts too."""
        problems: list[str] = []
        warnings: list[str] = []
        for meal, (_, meal_slot) in zip(meals, PLAN_SLOTS, strict=True):
            served = scaled_dish(self.db.dish(meal.dish_id), meal.scale)
            result = check_dish(served, self.profile, meal_slot=meal_slot, db=self.db)
            problems += [f"{meal.slot}: {r.message}" for r in result.reasons]
            warnings += result.warnings
        return problems, warnings

    def _day_nutrition(self, meals: Sequence[PlannedMeal]) -> dict[str, NutrientTotal]:
        totals: dict[str, list[tuple[float | None, bool, tuple[str, ...]]]] = {}
        for meal in meals:
            for name, total in self.db.nutrition(meal.dish_id).per_serving.items():
                amount = None if total.amount is None else total.amount * meal.scale
                totals.setdefault(name, []).append((amount, total.complete, total.missing))
        day: dict[str, NutrientTotal] = {}
        for name, parts in totals.items():
            known = [a for a, _, _ in parts if a is not None]
            day[name] = NutrientTotal(
                amount=round(sum(known), 4) if known else None,
                complete=all(complete for _, complete, _ in parts),
                missing=tuple(sorted({m for _, _, missing in parts for m in missing})),
            )
        return day


def scaled_dish(dish: Dish, scale: float) -> Dish:
    """The dish with every ingredient weight multiplied: what is actually served."""
    return dish.model_copy(
        update={"ingredients": {code: grams * scale for code, grams in dish.ingredients.items()}}
    )


def _density_key(a: Assessment) -> tuple[float, str]:
    energy = a.energy_kcal or 1.0
    return (-a.protein_g / energy, a.dish_id)


def _unique(items: Sequence[str]) -> list[str]:
    return list(dict.fromkeys(items))
