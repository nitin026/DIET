"""What /api/chat tells the model: the question, a little about the person, and the sources.

Deterministic, and careful about privacy: the model receives only what the answer needs. Never the
name or e-mail (the app has none), height, weight or waist. Conditions and pregnancy only when the
question is about them or about whether a food suits the person. Allergies and diet always, because
a safe answer needs them.
"""

import re
from collections.abc import Sequence
from dataclasses import dataclass

from backend.models.chat import ChatRequest
from backend.models.plan import MealPlan
from backend.models.profile import Condition
from backend.models.rag import Citation, SearchHit
from backend.models.targets import DailyTargets, MicronutrientTarget, TargetValue
from backend.services.text_norm import words

TOP_PASSAGES = 5
CANDIDATE_POOL = 20  # the search ranks up to this many before duplicates are collapsed
MAX_PASSAGE_CHARS = 1200
MAX_VARIANTS = 8  # near-identical facts merged into one passage

_FIRST_PERSON = frozenset(
    {"my", "mine", "i", "me", "myself", "mera", "meri", "mere", "mujhe", "mujhko", "main", "hume"}
    | {"मेरा", "मेरी", "मेरे", "मुझे", "मैं"}
)
_NUMBER_TOPICS = frozenset(
    {"calorie", "calories", "kcal", "energy", "protein", "proteins", "fat", "fats", "carb"}
    | {"carbs", "carbohydrate", "carbohydrates", "fibre", "fiber", "bmi", "bmr", "target"}
    | {"targets", "requirement", "requirements", "rda", "ear", "limit", "limits", "iron"}
    | {"calcium", "zinc", "folate", "b12", "vitamin", "vitamins", "magnesium", "sodium"}
    | {"salt", "micronutrient", "micronutrients", "mineral", "minerals", "kitna", "kitni"}
    | {"कैलोरी", "प्रोटीन", "आयरन", "कैल्शियम"}
)
_FOOD_SEEKING = frozenset(
    {"food", "foods", "source", "sources", "rich", "recipe", "recipes", "dish", "dishes"}
    | {"meal", "meals", "khana", "snack", "snacks", "breakfast", "lunch", "dinner"}
)
_PLAN_WORDS = frozenset(
    {"plan", "menu", "meal", "meals", "breakfast", "lunch", "dinner", "snack", "snacks", "today"}
    | {"tomorrow", "day", "week", "yesterday", "khana", "aaj", "kal"}
)
_SUITABILITY = frozenset(
    {"can", "should", "ok", "okay", "safe", "allowed", "suitable", "good", "bad", "avoid"}
    | {"kha", "khana", "sakta", "sakti", "chahiye", "theek"}
)
_CONDITION_WORDS: dict[Condition, frozenset[str]] = {
    Condition.T2DM: frozenset(
        {"diabetes", "diabetic", "sugar", "glucose", "insulin", "hba1c", "madhumeh", "t2dm"}
        | {"carb", "carbs", "glycemic", "gi"}
    ),
    Condition.HYPERTENSION: frozenset(
        {"bp", "pressure", "hypertension", "hypertensive", "salt", "sodium", "namak"}
    ),
    Condition.PCOS: frozenset({"pcos", "pcod", "period", "periods", "ovary", "hormone"}),
    Condition.CKD: frozenset(
        {"kidney", "kidneys", "ckd", "renal", "dialysis", "potassium", "phosphorus", "protein"}
    ),
    Condition.ANAEMIA: frozenset(
        {"anaemia", "anemia", "anaemic", "haemoglobin", "hemoglobin", "hb", "iron", "ferritin"}
    ),
}
_PREGNANCY_WORDS = frozenset(
    {"pregnant", "pregnancy", "trimester", "garbh", "garbhavastha", "lactating", "lactation"}
    | {"breastfeeding", "breastfeed", "baby", "delivery"}
)
_MICRONUTRIENT_WORDS: dict[str, frozenset[str]] = {
    "iron": frozenset({"iron", "ayron", "aayron", "आयरन"}),
    "calcium": frozenset({"calcium", "कैल्शियम"}),
    "zinc": frozenset({"zinc"}),
    "folate": frozenset({"folate", "folic", "folicacid", "b9"}),
    "vitamin_b12": frozenset({"b12"}),
    "vitamin_a": frozenset({"retinol", "carotene"}),
    "vitamin_c": frozenset({"ascorbic"}),
    "vitamin_d": frozenset({"cholecalciferol"}),
    "magnesium": frozenset({"magnesium"}),
}
_ALL_MICRO_WORDS = frozenset({"micronutrient", "micronutrients", "vitamin", "vitamins", "mineral"})
_ALL_MICRO_WORDS |= frozenset({"minerals"})
_VITAMIN_NUTRIENTS = ("vitamin_a", "vitamin_b12", "vitamin_c", "vitamin_d", "folate")


def _has(tokens: Sequence[str], vocabulary: frozenset[str]) -> bool:
    return any(t in vocabulary for t in tokens)


# --- what the question is about -----------------------------------------------------------------


def asks_about_own_numbers(message: str) -> bool:
    """A question about the person's own targets ("how much protein do I need?").

    These are answered from the calculator's DailyTargets, with the source and page it carries,
    and not from search results."""
    tokens = words(message)
    return (
        _has(tokens, _FIRST_PERSON)
        and _has(tokens, _NUMBER_TOPICS)
        and not _has(tokens, _FOOD_SEEKING)
    )


def asks_about_plan(message: str) -> bool:
    return _has(words(message), _PLAN_WORDS)


def relevant_conditions(request: ChatRequest) -> tuple[Condition, ...]:
    """The person's conditions that this question is about, or all when it asks if a food suits
    them. Never anything the question has no link to."""
    if request.profile is None:
        return ()
    tokens = words(request.message)
    personal = _has(tokens, _FIRST_PERSON) and _has(tokens, _SUITABILITY)
    return tuple(
        c
        for c in request.profile.conditions
        if c is not Condition.NONE
        and (personal or _has(tokens, _CONDITION_WORDS.get(c, frozenset())))
    )


def pregnancy_relevant(request: ChatRequest) -> bool:
    profile = request.profile
    if profile is None or (
        profile.pregnancy_trimester is None and profile.lactation_months is None
    ):
        return False
    tokens = words(request.message)
    personal = _has(tokens, _FIRST_PERSON) and _has(tokens, _SUITABILITY)
    return personal or _has(tokens, _PREGNANCY_WORDS)


# --- sources -------------------------------------------------------------------------------------


def citation_tag(citation: Citation) -> str:
    """The text the model must copy to cite a passage, for example "ICMR-NIN RDA 2020 p.92"."""
    pages = (
        str(citation.pdf_page)
        if citation.last_pdf_page == citation.pdf_page
        else f"{citation.pdf_page}-{citation.last_pdf_page}"
    )
    return f"{citation.doc} p.{pages}"


@dataclass(frozen=True)
class Passage:
    tags: tuple[str, ...]  # the citation tag, then those of merged variants on other pages
    text: str


def collapse_hits(hits: Sequence[SearchHit], top: int = TOP_PASSAGES) -> list[Passage]:
    """Verified facts that share a constants key (one per trimester, say) become one passage,
    placed where the best of them ranked. Then the first `top` passages are kept.

    Without this, five facts about the same number can take every place and push out the guideline
    text that explains it."""
    passages: list[Passage] = []
    by_key: dict[str, int] = {}
    variants: dict[int, list[str]] = {}
    for hit in hits:
        tag = citation_tag(hit.citation)
        key = hit.constant_key if hit.kind == "verified_fact" else None
        if key is not None and key in by_key:
            at = by_key[key]
            if hit.text not in variants[at] and len(variants[at]) < MAX_VARIANTS:
                variants[at].append(hit.text)
                first = passages[at]
                if tag not in first.tags:
                    passages[at] = Passage((*first.tags, tag), first.text)
            continue
        if key is not None:
            by_key[key] = len(passages)
        variants[len(passages)] = [hit.text]
        passages.append(Passage((tag,), hit.text))
    merged = [
        Passage(
            p.tags, "\n".join(f"- {t}" for t in variants[i]) if len(variants[i]) > 1 else p.text
        )
        for i, p in enumerate(passages)
    ]
    return [Passage(p.tags, p.text[:MAX_PASSAGE_CHARS]) for p in merged[:top]]


def _target_tag(target: TargetValue) -> str:
    if target.page:
        return f"[{target.source} p.{target.page}]"
    return f"[{target.source}]"


def _line(label: str, target: TargetValue | None) -> str | None:
    if target is None or target.value is None:
        return None
    value = f"{target.value:g}"
    return f"- {label}: {value} {target.unit} {_target_tag(target)}"


def _micro_names(message: str) -> list[str]:
    tokens = words(message)
    if _has(tokens, _ALL_MICRO_WORDS):
        return list(_MICRONUTRIENT_WORDS)
    chosen = [n for n, vocab in _MICRONUTRIENT_WORDS.items() if _has(tokens, vocab)]
    if "vitamin" in tokens:
        chosen += [n for n in _VITAMIN_NUTRIENTS if n not in chosen]
    return chosen


def targets_lines(targets: DailyTargets, message: str) -> tuple[list[str], list[str]]:
    """The person's own numbers, one line each with its source and page, and those tags."""
    lines: list[str | None] = [
        _line("Daily energy", targets.energy),
        _line("Daily protein", targets.protein),
        _line("Daily fat", targets.fat),
        _line("Daily carbohydrate", targets.carbohydrate),
        _line("Daily fibre", targets.fibre),
        _line("BMI", targets.bmi.bmi),
    ]
    if targets.bmi.category:
        lines.append(f"- BMI category: {targets.bmi.category}")
    wanted = _micro_names(message)
    for name in wanted:
        entry: MicronutrientTarget | None = targets.micronutrients.get(name)
        if entry is not None:
            lines.append(_line(f"{name} RDA (the target)", entry.rda))
            lines.append(_line(f"{name} EAR (the average need)", entry.ear))
        limit = targets.upper_limits.get(name)
        if limit is not None:
            lines.append(_line(f"{name} upper limit", limit))
    if not targets.plan_allowed and targets.plan_blocked_reason:
        lines.append(f"- No targets are given for this profile: {targets.plan_blocked_reason}")
    text = [x for x in lines if x]
    tags = sorted({m for x in text for m in re.findall(r"\[([^\[\]]+)\]", x)})
    return text, tags


# --- the plan and the person ---------------------------------------------------------------------


def plan_lines(plan: MealPlan | None) -> list[str]:
    """Dish names by day. No nutrition values: those come only from the calculator."""
    if plan is None:
        return ["No meal plan has been made yet."]
    return [
        f"Day {day.day}: "
        + "; ".join(f"{m.slot.replace('_', ' ')}: {m.dish_name}" for m in day.meals)
        for day in plan.days
    ]


def person_lines(request: ChatRequest) -> list[str]:
    profile = request.profile
    lines = []
    if profile is not None:
        lines.append(f"Person: {profile.sex.value}, age {profile.age}.")
    lines.append(f"Diet: {request.pattern.value.replace('_', ' ')}.")
    if request.allergens:
        names = ", ".join(sorted(a.value.replace("_", " ") for a in request.allergens))
        lines.append(f"Allergies (never suggest these): {names}.")
    if request.fasting:
        lines.append("Fasting: " + ", ".join(sorted(f.value for f in request.fasting)) + ".")
    conditions = relevant_conditions(request)
    if conditions:
        lines.append("Health conditions: " + ", ".join(c.value for c in conditions) + ".")
    if profile is not None and pregnancy_relevant(request):
        if profile.pregnancy_trimester is not None:
            lines.append(f"Pregnant, trimester {profile.pregnancy_trimester}.")
        else:
            lines.append("Breastfeeding.")
    return lines


# --- the whole prompt ----------------------------------------------------------------------------


@dataclass(frozen=True)
class ChatContext:
    prompt: str  # the user turn sent to the model
    allowed_citations: frozenset[str]  # the [doc p.N] tags the answer may use
    grounding: str  # everything the answer's numbers may come from
    own_numbers: bool
    passages: int
    sources: dict[str, str]  # citation tag -> the text it points to, to show the reader


def _clean(question: str) -> str:
    """The question sits between marker lines; it must not be able to close them."""
    return question.replace("<", "(").replace(">", ")")


def build_context(
    request: ChatRequest,
    *,
    passages: Sequence[Passage] = (),
    targets: DailyTargets | None = None,
) -> ChatContext:
    """`targets` is given for a question about the person's own numbers; `passages` otherwise."""
    parts = ["<context>", *person_lines(request)]
    allowed: set[str] = set()
    own = targets is not None
    sources: dict[str, str] = {}
    if targets is not None:
        lines, tags = targets_lines(targets, request.message)
        parts += ["The person's own daily targets, from the app's calculator. Cite each as shown:"]
        parts += lines
        allowed.update(tags)
        sources = {t: "\n".join(x for x in lines if f"[{t}]" in x) for t in tags}
    if not own and asks_about_plan(request.message):
        parts += ["The person's current meal plan:", *plan_lines(request.plan)]
    for number, passage in enumerate(passages, start=1):
        cite_as = " ".join(f"[{t}]" for t in passage.tags)
        parts.append(f"Passage {number}, cite as {cite_as}:\n{passage.text}")
        allowed.update(passage.tags)
        for tag in passage.tags:
            sources[tag] = "\n\n".join(filter(None, [sources.get(tag), passage.text]))
    if not own and not passages:
        parts.append("No passage was found for this question.")
    parts += ["</context>", "<question>", _clean(request.message), "</question>"]
    prompt = "\n".join(parts)
    grounding = prompt.split("<question>")[0]  # the question is no evidence for its own numbers
    return ChatContext(prompt, frozenset(allowed), grounding, own, len(passages), sources)
