"""Builders and fake models for the planner tests. No test here touches the network."""

import asyncio
import json
from typing import Any

from backend.agents.meal_planner import LLMUnavailable
from backend.models.plan import PlanRequest
from backend.models.targets import DailyTargets
from backend.services.constants_loader import load_constants
from backend.services.nutrition import compute_targets
from tests.targets_helpers import payload


def make_request(**changes: Any) -> PlanRequest:
    profile = changes.pop("profile", {})
    return PlanRequest.model_validate({"profile": payload(**profile), **changes})


def targets_for(request: PlanRequest) -> DailyTargets:
    return compute_targets(request.profile, load_constants())


class FakeModel:
    """A model that answers from the menu in its prompt. Records every call."""

    def __init__(self) -> None:
        self.prompts: list[dict[str, Any]] = []
        self.raw_prompts: list[str] = []
        self.in_flight = 0
        self.max_in_flight = 0

    async def complete_json(self, *, model: str, system: str, user: str) -> str:
        self.in_flight += 1
        self.max_in_flight = max(self.max_in_flight, self.in_flight)
        try:
            await asyncio.sleep(0)
            self.raw_prompts.append(user)
            self.prompts.append(json.loads(user.split("\nYour last reply")[0]))
            return self.answer(self.prompts[-1])
        finally:
            self.in_flight -= 1

    def answer(self, prompt: dict[str, Any]) -> str:
        return json.dumps({"dishes": self.pick(prompt)})

    def pick(self, prompt: dict[str, Any]) -> list[str]:
        """First menu dish per slot that is not used today or on the previous days."""
        avoid = {d for day in prompt["previous_days_most_recent_first"] for d in day}
        chosen: list[str] = []
        for slot in prompt["slots"]:
            options = [m["id"] for m in prompt["menu"][slot["slot"]]]
            fresh = [o for o in options if o not in chosen and o not in avoid]
            pool = fresh or [o for o in options if o not in chosen] or [f"no-menu-{slot['slot']}"]
            chosen.append(pool[0])
        return chosen


class Down:
    """Groq is down or rate-limited."""

    def __init__(self, reason: str = "Groq returned HTTP 429") -> None:
        self.calls = 0
        self.reason = reason

    async def complete_json(self, *, model: str, system: str, user: str) -> str:
        self.calls += 1
        raise LLMUnavailable(self.reason)


class Scripted(FakeModel):
    """Replies from a list, then falls back to the sensible answer."""

    def __init__(self, replies: list[str]) -> None:
        super().__init__()
        self.replies = list(replies)

    def answer(self, prompt: dict[str, Any]) -> str:
        return self.replies.pop(0) if self.replies else super().answer(prompt)
