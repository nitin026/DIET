"""7-day meal planner. The model only suggests dish IDs; code checks, portions and adds up.

Per day: ask the model for five dishes, run each through the exclusion engine, re-ask with the
reasons (at most twice), then fall back to the best allowed dish. Portions, nutrition and the final
safety check are in backend/services/plan_support.py. If Groq is down, the week is built from
templates (source="template"). No model output is ever shown without passing those checks.
"""

import asyncio
import json
import logging
from collections.abc import Sequence
from typing import Literal, Protocol

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from backend.models.exclusion import ExclusionProfile
from backend.models.plan import MealPlan, PlannedDay, PlanRequest
from backend.models.targets import DailyTargets
from backend.services.constants_loader import load_constants
from backend.services.food_db import NOTES, load_food_db
from backend.services.model_check import load_groq_models
from backend.services.plan_support import (
    PLAN_SLOTS,
    SLOT_NAMES,
    NoSafePlan,
    Pick,
    PlanContext,
    PlanSafetyError,
    load_limits,
)
from backend.settings import MODELS_CONFIG_PATH

logger = logging.getLogger(__name__)

GROQ_CHAT_URL = "https://api.groq.com/openai/v1/chat/completions"
PLANNER_ROLE = "suggester"  # the model that suggests foods, in config/models.yaml
DAYS = 7
MAX_CONCURRENT_DAYS = 2  # Groq rate limits
MAX_REASKS = 2


class LLMUnavailable(RuntimeError):
    """Groq cannot be used right now: down, rate-limited, refused, or no key."""


class BadModelOutput(RuntimeError):
    """The model answered, twice, with something that is not the expected JSON."""


class PlanBlocked(RuntimeError):
    """No plan may be made for this person (for example kidney disease)."""


class LLMClient(Protocol):
    async def complete_json(self, *, model: str, system: str, user: str) -> str: ...


class GroqClient:
    """Chat completions in JSON mode. Errors never include the key."""

    def __init__(self, api_key: str, *, timeout: float = 60.0) -> None:
        self._api_key = api_key
        self._timeout = timeout

    async def complete_json(self, *, model: str, system: str, user: str) -> str:
        if not self._api_key:
            raise LLMUnavailable("GROQ_API_KEY is not set")
        body: dict[str, object] = {
            "model": model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "response_format": {"type": "json_object"},
            "temperature": 0.4,
            "max_completion_tokens": 4000,
        }
        if model.startswith("openai/gpt-oss"):
            body["reasoning_effort"] = "low"
        try:
            async with httpx.AsyncClient(timeout=self._timeout) as http:
                response = await http.post(
                    GROQ_CHAT_URL,
                    json=body,
                    headers={"Authorization": f"Bearer {self._api_key}"},
                )
        except httpx.HTTPError as error:
            raise LLMUnavailable(f"cannot reach Groq: {type(error).__name__}") from error
        if response.status_code != 200:
            raise LLMUnavailable(f"Groq returned HTTP {response.status_code}")
        try:
            content = response.json()["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError, ValueError) as error:
            raise LLMUnavailable("Groq returned an unexpected response") from error
        return content if isinstance(content, str) else ""


def planner_model() -> str:
    return load_groq_models(MODELS_CONFIG_PATH)[PLANNER_ROLE]


# --- prompts -----------------------------------------------------------------------------------

SYSTEM_PROMPT = (
    "You choose dishes for a one-day Indian meal plan. Reply with JSON only, in the form "
    '{"dishes": ["id1", "id2", "id3", "id4", "id5"]}: five dish IDs, one for each slot, in the '
    "order of the slots given. For each slot use only an ID from that slot's menu. Do not repeat a "
    "dish within the day. Avoid the dishes eaten on the previous days. Prefer dishes whose kcal "
    "per serving is close to the slot's target_kcal and that help reach the protein target. You "
    "do not calculate portions and you give no medical advice."
)


class _Suggestion(BaseModel):
    model_config = ConfigDict(extra="ignore")
    dishes: list[str] = Field(min_length=5, max_length=5)


def _day_prompt(
    ctx: PlanContext, pattern: str, day: int, previous: Sequence[Sequence[str]]
) -> dict[str, object]:
    menus: dict[str, list[dict[str, object]]] = {}
    for i, name in enumerate(SLOT_NAMES):
        menu = ctx.menu(i)
        menus[name] = [
            {
                "id": a.dish_id,
                "name": ctx.db.dish(a.dish_id).name,
                "kcal": round(a.energy_kcal or 0),
                "protein_g": round(a.protein_g, 1),
            }
            for a in menu
        ]
    return {
        "day": day,
        "diet": pattern,
        "cuisine": ctx.cuisine.value,
        "daily_energy_target_kcal": round(ctx.energy_kcal),
        "daily_protein_target_g": round(ctx.protein_g),
        "slots": [
            {"slot": name, "target_kcal": round(ctx.targets[i])}
            for i, name in enumerate(SLOT_NAMES)
        ],
        "menu": menus,
        "previous_days_most_recent_first": [list(ids) for ids in previous],
    }


def _reask_prompt(base: dict[str, object], ids: Sequence[str], bad: dict[int, list[str]]) -> str:
    return json.dumps(
        {
            **base,
            "your_previous_answer": list(ids),
            "rejected": [
                {"slot": SLOT_NAMES[i], "dish_id": ids[i], "reasons": reasons}
                for i, reasons in sorted(bad.items())
            ],
            "instruction": "Replace only the rejected slots with menu dishes. Keep the others.",
        },
        ensure_ascii=False,
    )


async def _suggest(client: LLMClient, model: str, user: str) -> list[str]:
    """Ask for five dish IDs. One retry if the reply is not the expected JSON."""
    prompt = user
    for attempt in range(2):
        raw = await client.complete_json(model=model, system=SYSTEM_PROMPT, user=prompt)
        try:
            return _Suggestion.model_validate_json(raw).dishes
        except ValidationError:
            if attempt == 0:
                prompt = (
                    user + '\nYour last reply was not valid JSON of the form {"dishes": [5 ids]}.'
                    " Reply with only that JSON."
                )
    raise BadModelOutput("the model did not return the expected JSON")


# --- one day -----------------------------------------------------------------------------------


_KEEP = ("not a dish ID", "not served as", "One serving is", "already chosen")


def _generic(reasons: Sequence[str]) -> list[str]:
    """Reasons safe to send to Groq: exclusion reasons name allergens, fasts and conditions."""
    return list(
        dict.fromkeys(
            r
            if r.startswith(_KEEP) or any(k in r for k in _KEEP)
            else "not allowed for this person"
            for r in reasons
        )
    )


def _judge(ctx: PlanContext, ids: Sequence[str]) -> dict[int, list[str]]:
    """Reasons each suggested dish is rejected, by slot index. Empty when all are fine."""
    bad: dict[int, list[str]] = {}
    used: set[str] = set()
    for i, dish_id in enumerate(ids):
        reasons = list(ctx.assess(dish_id, i).reasons)
        if dish_id in used:
            reasons.append("it is already chosen for another meal today")
        if reasons:
            bad[i] = _generic(reasons)
        else:
            used.add(dish_id)
    return bad


async def _llm_day(
    ctx: PlanContext,
    client: LLMClient,
    model: str,
    pattern: str,
    day: int,
    previous: Sequence[Sequence[str]],
) -> PlannedDay:
    base = _day_prompt(ctx, pattern, day, previous)
    ids = await _suggest(client, model, json.dumps(base, ensure_ascii=False))
    for attempt in range(MAX_REASKS + 1):
        bad = _judge(ctx, ids)
        if not bad or attempt == MAX_REASKS:
            break
        ids = await _suggest(client, model, _reask_prompt(base, ids, bad))

    used = {ids[i] for i in range(len(ids)) if i not in bad}
    recent = {dish_id for day_ids in previous for dish_id in day_ids}
    picks: list[Pick] = []
    for i, dish_id in enumerate(ids):
        if i in bad:
            fallback = ctx.best_allowed(i, used, recent)
            used.add(fallback.dish_id)
            picks.append(Pick(fallback.dish_id, "fallback"))
        else:
            picks.append(Pick(dish_id, "model"))
    return ctx.finish_day(day, "llm", picks)


def _template_day(ctx: PlanContext, day: int, previous: Sequence[Sequence[str]]) -> PlannedDay:
    used: set[str] = set()
    recent = {dish_id for day_ids in previous for dish_id in day_ids}
    picks = []
    for i in range(len(PLAN_SLOTS)):
        chosen = ctx.best_allowed(i, used, recent)
        used.add(chosen.dish_id)
        picks.append(Pick(chosen.dish_id, "template"))
    return ctx.finish_day(day, "template", picks)


def _ids(day: PlannedDay) -> list[str]:
    return [meal.dish_id for meal in day.meals]


# --- a week ------------------------------------------------------------------------------------


async def _llm_week(
    ctx: PlanContext, client: LLMClient, model: str, pattern: str, days: int, concurrency: int
) -> list[PlannedDay]:
    """All days through the model, at most `concurrency` at once.

    Each day is given the two days before it, so a day starts only when those are finished: with
    that rule the days in practice follow one another. The limit still holds if it is relaxed.
    """
    gate = asyncio.Semaphore(concurrency)
    tasks: list[asyncio.Task[PlannedDay]] = []

    async def one(index: int) -> PlannedDay:
        earlier = [await tasks[p] for p in (index - 1, index - 2) if p >= 0]
        previous = [_ids(day) for day in earlier]
        async with gate:
            try:
                return await _llm_day(ctx, client, model, pattern, index + 1, previous)
            except (BadModelOutput, PlanSafetyError) as error:
                logger.warning("Day %d: using the template (%s)", index + 1, type(error).__name__)
                return _template_day(ctx, index + 1, previous)

    for index in range(days):
        tasks.append(asyncio.create_task(one(index)))
    try:
        return list(await asyncio.gather(*tasks))
    except BaseException:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        raise


def template_week(ctx: PlanContext, days: int = DAYS) -> list[PlannedDay]:
    week: list[PlannedDay] = []
    for index in range(days):
        previous = [_ids(day) for day in reversed(week[-2:])]
        week.append(_template_day(ctx, index + 1, previous))
    return week


def _week_source(week: Sequence[PlannedDay]) -> Literal["llm", "template", "mixed"]:
    sources = {day.source for day in week}
    if sources == {"llm"}:
        return "llm"
    return "template" if sources == {"template"} else "mixed"


def _plan_warnings(request: PlanRequest, targets: DailyTargets) -> list[str]:
    warnings = list(targets.warnings)
    profile = request.profile
    if profile.pregnancy_trimester is not None or profile.lactation_months is not None:
        warnings.append(
            "Food restrictions for pregnancy and breastfeeding (for example raw fish, raw milk "
            "or high-mercury fish) are NOT applied to this plan. Ask your doctor."
        )
    if any(c.value != "none" for c in profile.conditions):
        warnings.append(
            "This plan only excludes some foods for your condition. It is not treatment: "
            "follow your doctor's or dietitian's advice."
        )
    return list(dict.fromkeys(warnings))


async def build_plan(
    request: PlanRequest,
    targets: DailyTargets,
    client: LLMClient,
    *,
    model: str | None = None,
    days: int = DAYS,
    concurrency: int = MAX_CONCURRENT_DAYS,
) -> MealPlan:
    if not targets.plan_allowed or targets.protein is None or targets.protein.value is None:
        raise PlanBlocked(targets.plan_blocked_reason or "No plan can be made for this profile.")
    if targets.energy.value is None:
        raise PlanBlocked("No energy target could be set for this profile.")
    limits = load_limits(load_constants())
    ctx = PlanContext(
        load_food_db(),
        ExclusionProfile(
            diet=request.pattern,
            allergens=request.allergens,
            fasting=request.fasting,
            conditions=request.profile.conditions,
        ),
        energy_kcal=targets.energy.value,
        protein_g=targets.protein.value,
        cuisine=request.cuisine,
        limits=limits,
    )
    try:
        week = await _llm_week(
            ctx, client, model or planner_model(), request.pattern.value, days, concurrency
        )
    except LLMUnavailable as error:
        logger.warning("Groq unavailable, using the template week (%s)", error)
        week = template_week(ctx, days)
    return MealPlan(
        source=_week_source(week),
        energy_target_kcal=round(targets.energy.value, 1),
        protein_target_g=round(targets.protein.value, 1),
        days=week,
        notes=list(NOTES),
        warnings=_plan_warnings(request, targets),
    )


__all__ = [
    "BadModelOutput",
    "GroqClient",
    "LLMClient",
    "LLMUnavailable",
    "NoSafePlan",
    "PlanBlocked",
    "PlanSafetyError",
    "build_plan",
    "planner_model",
    "template_week",
]
