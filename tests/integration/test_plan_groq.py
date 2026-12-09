"""One real call to Groq. Run with `make test-slow`.

Needs GROQ_API_KEY exported in the shell; skipped when it is not. The request is synthetic: no
real person's data is sent, and the key is never printed.
"""

import asyncio
import os

import pytest

from backend.agents.meal_planner import GroqClient, build_plan
from tests.plan_helpers import make_request, targets_for

# Read at import: the autouse fixture in conftest.py clears the environment for every test.
_KEY = os.environ.get("GROQ_API_KEY", "")


@pytest.mark.slow
@pytest.mark.skipif(not _KEY, reason="GROQ_API_KEY is not exported")
def test_real_groq_plans_three_days():
    request = make_request(profile={"diet_type": "vegetarian"}, cuisine="south")
    plan = asyncio.run(build_plan(request, targets_for(request), GroqClient(_KEY), days=3))
    assert len(plan.days) == 3
    assert plan.source != "template", "Groq was unavailable or its answers were unusable"
    for day in plan.days:
        assert len(day.meals) == 5 and len({m.dish_id for m in day.meals}) == 5
        assert all(0.5 <= m.scale <= 2.0 for m in day.meals)
    assert any(m.chosen_by == "model" for d in plan.days for m in d.meals)
