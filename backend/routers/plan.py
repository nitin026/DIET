"""POST /api/plan: a 7-day meal plan. The profile is health data: do not log it."""

import logging
from functools import lru_cache
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request

from backend import store
from backend.agents.meal_planner import (
    GroqClient,
    LLMClient,
    NoSafePlan,
    PlanBlocked,
    PlanSafetyError,
    build_plan,
)
from backend.models.plan import MealPlan, PlanRequest
from backend.models.profile import Condition
from backend.routers.deps import CurrentUser, Db, limit
from backend.services.constants_loader import load_constants
from backend.services.nutrition import compute_targets
from backend.settings import get_settings

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api")


@lru_cache
def _groq_client(api_key: str) -> GroqClient:
    return GroqClient(api_key)


def get_llm_client() -> LLMClient:
    """Replaceable in tests with `app.dependency_overrides`."""
    return _groq_client(get_settings().groq_api_key.get_secret_value())


def no_safe_meal(request: PlanRequest, slot: str) -> str:
    """Why no plan could be made, in words for the person. It never suggests dropping an allergy."""
    fast = " ".join(f.value.title() for f in sorted(request.fasting))
    meal = " ".join(filter(None, [fast, slot.replace("_", " ") or "meal"]))
    needs = []
    if request.allergens:
        needs.append("allergies")
    if any(c is not Condition.NONE for c in request.profile.conditions):
        needs.append("health conditions")
    with_needs = f" with your {' and '.join(needs)}" if needs else ""
    return (
        f"We couldn't build a safe {meal}{with_needs} yet. "
        "A registered dietitian can help you plan this."
    )


@router.get("/plan")
def saved_plan(user: CurrentUser, db: Db) -> MealPlan:
    """The last plan, while the saved profile is still the one it was made for."""
    found = store.current_plan(db, user.id)
    if found is None:
        raise HTTPException(404, "No plan for your current profile yet.")
    return found


@router.post("/plan")
async def plan(
    request: PlanRequest,
    http: Request,
    user: CurrentUser,
    db: Db,
    client: Annotated[LLMClient, Depends(get_llm_client)],
) -> MealPlan:
    # A page left open may hold an old profile, without an allergy saved since.
    if not store.is_current(db, user.id, store.profile_key(request)):
        raise HTTPException(409, store.PROFILE_CHANGED)
    db.close()  # no database connection is held while the model works
    limit(http, "plan", user.id, "You can make 5 meal plans an hour.")
    targets = compute_targets(request.profile, load_constants())
    try:
        made = await build_plan(request, targets, client)
        if not store.is_current(db, user.id, store.profile_key(request)):  # changed meanwhile
            raise HTTPException(409, store.PROFILE_CHANGED)
        store.save_plan(db, user.id, request, made)
        return made
    except NoSafePlan as error:
        raise HTTPException(422, no_safe_meal(request, error.slot)) from error
    except PlanBlocked as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    except PlanSafetyError as error:
        # Never return a plan that failed its safety check. The reason can name health data.
        logger.error("A plan failed its final safety check (%s)", type(error).__name__)
        raise HTTPException(status_code=500, detail="The plan failed its safety check.") from error
