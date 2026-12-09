"""What the chat tells the model: duplicate facts collapsed, own numbers from DailyTargets."""

import pytest

from backend.models.chat import ChatRequest
from backend.services.chat_context import (
    asks_about_own_numbers,
    build_context,
    collapse_hits,
    relevant_conditions,
    targets_lines,
)
from backend.services.constants_loader import load_constants
from backend.services.nutrition import compute_targets
from tests.chat_helpers import body, hit


def fact(text: str, page: int, key: str = "protein_rda_pregnancy", score: float = 1.0):
    return hit(text, page=page, kind="verified_fact", key=key, score=score)


def test_near_duplicate_facts_with_one_key_become_one_passage_before_the_top_five():
    """The pregnancy-protein problem in the backlog: five RDA facts used to fill every place."""
    hits = [
        fact(f"RDA protein, trimester {t}, is {60 + t} g (PDF page 92).", 92) for t in (1, 2, 3)
    ]
    hits += [fact("RDA protein, with weight gain 10 kg, is 70 g (PDF page 92).", 92)]
    hits += [fact("RDA protein, with weight gain 12 kg, is 72 g (PDF page 92).", 92)]
    hits += [hit("Protein needs rise in pregnancy.", doc="DGI 2024", page=31)]
    passages = collapse_hits(hits)
    assert len(passages) == 2
    assert passages[0].text.count("- RDA protein") == 5  # all five variants, in one passage
    assert passages[1].tags == ("DGI 2024 p.31",)  # the prose is no longer pushed out


def test_a_variant_on_another_page_adds_its_tag_to_the_merged_passage():
    passages = collapse_hits([fact("a (PDF page 92).", 92), fact("b (PDF page 93).", 93)])
    assert len(passages) == 1
    assert passages[0].tags == ("ICMR-NIN RDA 2020 p.92", "ICMR-NIN RDA 2020 p.93")


def test_different_keys_and_non_facts_are_not_merged():
    hits = [fact("x", 1, key="a"), fact("y", 2, key="b"), hit("z", page=3), hit("z2", page=3)]
    assert len(collapse_hits(hits)) == 4


def test_only_the_top_five_passages_are_kept_in_rank_order():
    hits = [hit(f"text {i}", page=i + 1) for i in range(9)]
    passages = collapse_hits(hits)
    assert [p.text for p in passages] == [f"text {i}" for i in range(5)]


def test_a_merged_passage_is_capped_in_size():
    hits = [fact(f"{'word ' * 200}{i}", 92) for i in range(8)]
    assert len(collapse_hits(hits)[0].text) <= 1200


@pytest.mark.parametrize(
    ("message", "own"),
    [
        ("How much protein do I need?", True),
        ("What is my daily calorie target?", True),
        ("mujhe kitna protein chahiye", True),
        ("what is my bmi", True),
        ("Which foods are rich in protein for me?", False),
        ("What is the RDA of iron?", False),
        ("Can I eat rice with diabetes?", False),
        ("Is dal healthy?", False),
    ],
)
def test_own_number_questions_are_told_apart(message, own):
    assert asks_about_own_numbers(message) is own


def test_own_numbers_carry_the_source_and_page_of_daily_targets():
    request = ChatRequest.model_validate(body("How much iron do I need?", profile={}))
    targets = compute_targets(request.profile, load_constants())
    lines, tags = targets_lines(targets, request.message)
    energy = next(line for line in lines if line.startswith("- Daily energy"))
    assert f"[{targets.energy.source} p.{targets.energy.page}]" in energy
    assert any("iron RDA" in line for line in lines)
    context = build_context(request, targets=targets)
    assert context.own_numbers and "Passage" not in context.prompt
    assert set(tags) <= set(context.allowed_citations)


def test_micronutrients_are_sent_only_when_the_question_names_them():
    request = ChatRequest.model_validate(body("How much protein do I need?", profile={}))
    targets = compute_targets(request.profile, load_constants())
    lines, _ = targets_lines(targets, request.message)
    assert not any("zinc" in line or "iron" in line for line in lines)


def test_conditions_are_relevant_only_to_questions_about_them_or_about_suitability():
    request = ChatRequest.model_validate(
        body("Which foods give calcium?", profile={"conditions": ["t2dm", "hypertension"]})
    )
    assert relevant_conditions(request) == ()
    about_salt = request.model_copy(update={"message": "How much salt is too much?"})
    assert [c.value for c in relevant_conditions(about_salt)] == ["hypertension"]
    suitability = request.model_copy(update={"message": "Can I eat mango?"})
    assert len(relevant_conditions(suitability)) == 2


def test_pregnancy_is_sent_only_when_relevant():
    profile = {"sex": "female", "pregnancy_trimester": 2}
    plain = build_context(ChatRequest.model_validate(body("What is fibre?", profile=profile)))
    asked = build_context(
        ChatRequest.model_validate(body("How much iron in pregnancy?", profile=profile))
    )
    assert "Pregnant" not in plain.prompt and "Pregnant, trimester 2" in asked.prompt
