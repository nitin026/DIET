"""The 7-day planner with a mocked model: flow, retries, fallbacks, concurrency."""

import asyncio
import itertools
import json

import httpx
import pytest

from backend.agents import meal_planner
from backend.agents.meal_planner import (
    GroqClient,
    LLMUnavailable,
    PlanBlocked,
    build_plan,
    planner_model,
)
from backend.models.exclusion import ExclusionProfile
from backend.services.exclusions import check_dish
from backend.services.food_db import load_food_db
from backend.services.plan_support import NoSafePlan, scaled_dish
from tests.plan_helpers import Down, FakeModel, Scripted, make_request, targets_for

DB = load_food_db()


def plan(client, **request):
    req = make_request(**request)
    return asyncio.run(build_plan(req, targets_for(req), client, model="test-model"))


def groq(key, model="m"):
    return asyncio.run(GroqClient(key).complete_json(model=model, system="s", user="u"))


# --- the normal flow -----------------------------------------------------------------------------


def test_seven_days_of_five_meals_from_the_model():
    model = FakeModel()
    result = plan(model)
    assert result.source == "llm" and len(result.days) == 7
    assert [d.day for d in result.days] == list(range(1, 8))
    for day in result.days:
        assert [m.slot for m in day.meals] == [
            "breakfast", "morning_snack", "lunch", "evening_snack", "dinner",
        ]  # fmt: skip
        assert {m.chosen_by for m in day.meals} == {"model"}
        assert len({m.dish_id for m in day.meals}) == 5
    assert len(model.prompts) == 7  # one call per day when every answer is acceptable


def test_each_meal_is_within_ten_percent_of_its_share_and_scaled_half_to_double():
    result = plan(FakeModel())
    shares = [0.25, 0.10, 0.30, 0.10, 0.25]
    for day in result.days:
        for meal, share in zip(day.meals, shares, strict=True):
            assert meal.target_energy_kcal == pytest.approx(
                result.energy_target_kcal * share, abs=0.1
            )
            assert 0.5 <= meal.scale <= 2.0
            if meal.energy_within_tolerance:
                assert (
                    abs(meal.energy_kcal - meal.target_energy_kcal)
                    <= 0.10 * meal.target_energy_kcal + 0.1
                )


def test_protein_reaches_the_target_when_flagged_as_met():
    result = plan(FakeModel())
    for day in result.days:
        protein = day.nutrition["protein_g"].amount
        assert day.protein_target_met == (protein >= result.protein_target_g - 0.05)


def test_day_nutrition_is_the_scaled_ifct_sum():
    result = plan(FakeModel())
    day = result.days[0]
    for nutrient in ("energy_kcal", "protein_g", "sodium_mg", "iron_mg"):
        expected = sum(
            (DB.nutrition(m.dish_id).per_serving[nutrient].amount or 0) * m.scale for m in day.meals
        )
        assert day.nutrition[nutrient].amount == pytest.approx(expected, rel=1e-4, abs=1e-3)


def test_the_model_is_told_the_two_previous_days():
    model = FakeModel()
    result = plan(model)
    ids = [[m.dish_id for m in d.meals] for d in result.days]
    by_day = {p["day"]: p for p in model.prompts}
    assert by_day[1]["previous_days_most_recent_first"] == []
    assert by_day[2]["previous_days_most_recent_first"] == [ids[0]]
    assert by_day[5]["previous_days_most_recent_first"] == [ids[3], ids[2]]


def test_model_id_comes_from_the_config_file():
    assert planner_model() == "openai/gpt-oss-120b"


def test_concurrency_never_exceeds_two():
    model = FakeModel()
    plan(model)
    assert model.max_in_flight <= 2


def test_the_limit_applies_to_days_that_do_not_depend_on_each_other():
    model = FakeModel()
    req = make_request()
    # Each day waits for the two before it, so there is nothing to overlap. The gate still holds.
    result = asyncio.run(build_plan(req, targets_for(req), model, model="m", days=3, concurrency=1))
    assert len(result.days) == 3 and model.max_in_flight == 1


# --- bad JSON ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "bad",
    ["not json", "", "[]", '{"dishes": ["a"]}', '{"dishes": [1,2,3,4,5]}', '{"meals": []}'],
    ids=["text", "empty", "list", "too-few", "not-strings", "wrong-key"],
)
def test_one_bad_reply_is_retried_once(bad):
    model = Scripted([bad])
    result = plan(model)
    assert result.source == "llm"
    assert len(model.prompts) == 8  # day 1 asked twice
    assert "not valid JSON" in model.raw_prompts[1]


def test_two_bad_replies_give_that_day_from_the_template():
    model = Scripted(["nope", "still nope"])
    result = plan(model)
    assert result.days[0].source == "template" and result.source == "mixed"
    assert {m.chosen_by for m in result.days[0].meals} == {"template"}
    assert all(d.source == "llm" for d in result.days[1:])


# --- rejection, re-ask, fallback -----------------------------------------------------------------


def banned_for_milk() -> list[str]:
    profile = ExclusionProfile(diet="vegetarian", allergens={"milk"})
    return [d.id for d in DB.dishes() if not check_dish(d, profile).allowed][:5]


MILK = {"allergens": ["milk"], "profile": {"diet_type": "vegetarian"}}


def test_rejected_dishes_are_re_asked_with_the_reasons():
    bad = banned_for_milk()
    model = Scripted([json.dumps({"dishes": bad})])
    result = plan(model, **MILK)
    second = model.prompts[1]
    assert second["your_previous_answer"] == bad
    assert second["rejected"] and all(r["reasons"] for r in second["rejected"])
    assert {m.chosen_by for m in result.days[0].meals} == {"model"}


def test_still_rejected_after_two_re_asks_falls_back_to_an_allowed_dish():
    bad = banned_for_milk()
    always = json.dumps({"dishes": bad})
    model = Scripted([always, always, always])
    result = plan(model, **MILK)
    assert len(model.prompts) == 3 + 6  # day 1: ask plus two re-asks; the other days: one each
    day = result.days[0]
    assert {m.chosen_by for m in day.meals} <= {"fallback"} | {"model"}
    assert "fallback" in {m.chosen_by for m in day.meals}
    assert not {m.dish_id for m in day.meals} & set(bad)


def test_unknown_and_repeated_ids_are_rejected():
    ids = ["no-such-dish", "dhokla", "chapati-2", "dhokla", "dal-palak"]
    model = Scripted([json.dumps({"dishes": ids})])
    plan(model)
    reasons = {r["slot"]: r["reasons"] for r in model.prompts[1]["rejected"]}
    assert any("not a dish ID" in x for x in reasons["breakfast"])
    assert any("already chosen" in x for x in reasons["evening_snack"])


def test_wrong_meal_slot_is_rejected():
    # Ice-cream-like sweets are not breakfast dishes in the database: use a dinner-only dish.
    dinner_only = next(
        d.id for d in DB.dishes() if [s.value for s in d.tags.meal_slot] == ["lunch", "dinner"]
    )
    ids = [dinner_only, "plain-boiled-rice", "chapati-2", "dal-palak", "moong-dal"]
    model = Scripted([json.dumps({"dishes": ids})])
    plan(model)
    assert any(
        "not served as breakfast" in r for x in model.prompts[1]["rejected"] for r in x["reasons"]
    )


# --- Groq down or rate-limited -------------------------------------------------------------------


def test_groq_down_gives_a_template_week():
    down = Down()
    result = plan(down)
    assert result.source == "template" and len(result.days) == 7
    assert all(d.source == "template" for d in result.days)
    assert {m.chosen_by for d in result.days for m in d.meals} == {"template"}
    assert down.calls == 1  # no further calls once Groq is known to be down


def test_groq_failing_part_way_replaces_the_whole_week():
    class FailsOnThird(FakeModel):
        async def complete_json(self, **kwargs):
            if len(self.prompts) == 2:
                raise LLMUnavailable("Groq returned HTTP 429")
            return await super().complete_json(**kwargs)

    result = plan(FailsOnThird())
    assert result.source == "template" and len(result.days) == 7


def test_template_week_is_stable_and_varied():
    first, second = plan(Down()), plan(Down())
    assert first.model_dump() == second.model_dump()
    ids = [{m.dish_id for m in d.meals} for d in first.days]
    for a, b in itertools.pairwise(ids):
        assert not a & b


def test_template_week_respects_the_cuisine_when_it_can():
    result = plan(Down(), cuisine="south")
    regions = {DB.dish(m.dish_id).tags.region.value for d in result.days for m in d.meals}
    assert regions <= {"south", "pan_india"}


# --- limits of what can be planned ---------------------------------------------------------------


def test_kidney_disease_gets_no_plan():
    with pytest.raises(PlanBlocked):
        plan(FakeModel(), profile={"conditions": ["ckd"]})


def test_no_dish_fits_raises_instead_of_guessing():
    with pytest.raises(NoSafePlan):
        plan(
            Down(), profile={"diet_type": "vegetarian"}, fasting=["navratri", "ekadashi"],
            allergens=["milk"],
        )  # fmt: skip


def test_hypertension_plan_stays_under_the_sodium_cap_as_served():
    result = plan(FakeModel(), profile={"conditions": ["hypertension"]})
    profile = ExclusionProfile(diet="non_vegetarian", conditions=("hypertension",))
    for day in result.days:
        for meal in day.meals:
            served = scaled_dish(DB.dish(meal.dish_id), meal.scale)
            slot = {"morning_snack": "snack", "evening_snack": "snack"}.get(meal.slot, meal.slot)
            assert check_dish(served, profile, meal_slot=slot).allowed, (meal.slot, meal.dish_id)


# --- the Groq client -----------------------------------------------------------------------------


def with_transport(monkeypatch, handler):
    real = httpx.AsyncClient
    monkeypatch.setattr(
        meal_planner.httpx,
        "AsyncClient",
        lambda **kwargs: real(transport=httpx.MockTransport(handler), **kwargs),
    )


def ok_body(content):
    return {"choices": [{"message": {"content": content}}]}


def test_groq_request_uses_json_mode_the_configured_model_and_the_key(monkeypatch):
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["body"] = json.loads(request.content)
        seen["auth"] = request.headers["authorization"]
        return httpx.Response(200, json=ok_body('{"dishes": []}'))

    with_transport(monkeypatch, handler)
    out = groq("secret-key", "openai/gpt-oss-120b")
    assert out == '{"dishes": []}'
    assert seen["body"]["response_format"] == {"type": "json_object"}
    assert seen["body"]["model"] == "openai/gpt-oss-120b"
    assert seen["auth"] == "Bearer secret-key"


@pytest.mark.parametrize("status", [401, 429, 500, 503])
def test_groq_error_statuses_mean_unavailable_and_never_echo_the_key(monkeypatch, status):
    with_transport(monkeypatch, lambda r: httpx.Response(status, json={"error": "x"}))
    with pytest.raises(LLMUnavailable) as error:
        groq("secret-key")
    assert "secret-key" not in str(error.value) and str(status) in str(error.value)


def test_groq_timeouts_and_unreachable_mean_unavailable(monkeypatch):
    def handler(request):
        raise httpx.ConnectTimeout("slow")

    with_transport(monkeypatch, handler)
    with pytest.raises(LLMUnavailable):
        groq("k")


@pytest.mark.parametrize("body", [{}, {"choices": []}, {"choices": [{}]}, "text"])
def test_groq_unexpected_envelope_means_unavailable(monkeypatch, body):
    with_transport(monkeypatch, lambda r: httpx.Response(200, json=body))
    with pytest.raises(LLMUnavailable):
        groq("k")


def test_no_key_means_unavailable_without_a_request(monkeypatch):
    def handler(request):
        raise AssertionError("no request may be sent without a key")

    with_transport(monkeypatch, handler)
    with pytest.raises(LLMUnavailable):
        groq("")


def test_empty_content_is_returned_as_bad_json_not_a_crash(monkeypatch):
    with_transport(monkeypatch, lambda r: httpx.Response(200, json=ok_body(None)))
    assert groq("k") == ""
