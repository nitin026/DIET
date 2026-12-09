"""POST /api/plan: a 7-day meal plan. The profile is health data: do not log it."""

import logging
from functools import lru_cache
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException

from backend.agents.meal_planner import (
    GroqClient,
    LLMClient,
    NoSafePlan,
    PlanBlocked,
    PlanSafetyError,
    build_plan,
)
from backend.models.plan import MealPlan, PlanRequest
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


@router.post("/plan")
async def plan(
    request: PlanRequest, client: Annotated[LLMClient, Depends(get_llm_client)]
) -> MealPlan:
    targets = compute_targets(request.profile, load_constants())
    try:
        return await build_plan(request, targets, client)
    except (PlanBlocked, NoSafePlan) as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    except PlanSafetyError as error:
        # Never return a plan that failed its safety check. The reason can name health data.
        logger.error("A plan failed its final safety check (%s)", type(error).__name__)
        raise HTTPException(status_code=500, detail="The plan failed its safety check.") from error
