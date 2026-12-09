"""The chat answer guard. Pure code: it reads what the model wrote and removes what must not reach
the user. Nothing here calls a model, and nothing in a model's reply can switch a rule off.

Rules, each reported by name (never with any of the user's or the model's text):
  dose                 a medicine dose, or the word "dose"
  medicine_instruction an instruction about taking, changing or stopping a medicine
  cure_claim           a claim to cure, reverse or treat a disease
  excluded_food        a food or dish the exclusion engine rejects for this user (even "avoid X")
  bad_citation         a [doc p.N] tag that is not one of the passages the model was given
  ungrounded_number    a decimal, or a whole number above 10, that the context does not contain
  extreme_diet         detox, cleanse, water fast, one meal a day and the like

The guard removes whole sentences, never edits inside one. If nothing is left it gives a fixed "I
don't know". Every answer ends with the not-medical-advice line.
"""

import re
from collections import defaultdict
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from functools import cache
from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, ValidationError

from backend.models.exclusion import ExclusionProfile
from backend.models.food import Dish, DishTags, MealSlot, Region
from backend.models.targets import DISCLAIMER
from backend.services.exclusions import check_dish
from backend.services.food_db import FoodDB, derive_tags, load_food_db
from backend.services.text_norm import contains_run, numbers, stem, words

DATA_DIR = Path(__file__).resolve().parents[1] / "data"
GUARD_WORDS_PATH = DATA_DIR / "answer_guard.yaml"
FOOD_ALIASES_PATH = DATA_DIR / "food_aliases.yaml"

DONT_KNOW = (
    "I don't know enough to answer that safely. Please ask your doctor or a registered dietitian."
)
NOTICE_MEDICINE = (
    "Medicine doses, changes to medicines and treatment claims are removed from my answers. "
    "Please ask your doctor or pharmacist about any medicine."
)
NOTICE_EXTREME = (
    "Detox, cleanse and very restrictive eating plans are not advised. Please talk to a doctor or "
    "a registered dietitian."
)
NOTICE_FOOD = "Some foods were left out because they do not suit your diet, allergies or health."
NOTICE_UNSUPPORTED = "Parts of the answer were removed because they could not be checked."

_CITATION = re.compile(r"\[[^\[\]]{1,200}?\bp\.[^\[\]]{1,60}\]")
_SPLIT = re.compile(r"(?<=[.!?;।॥])\s+|\s+(?=[-*•]\s)")
_WINDOW = 3  # sentences either side in which a medicine word makes a unit a dose
_SAFE_SMALL_NUMBER = 10  # "3 meals", "5 servings" need no source
_MEDICINE_RULES = frozenset({"dose", "medicine_instruction", "cure_claim"})


class GuardDataError(ValueError):
    """A guard word list is invalid. The chat must not run without its answer guard."""


class _Words(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    medicine_terms: list[str]
    dose_units: list[str]
    dose_forms: list[str]
    dose_words: list[str]
    quantity_words: list[str]
    instruction_verbs: list[str]
    cure_words: list[str]
    treat_words: list[str]
    disease_words: list[str]
    claim_phrases: list[list[str]]
    negators_before: list[str]
    negators_after: list[str]
    safe_openings: list[list[str]]
    recover_words: list[str]
    become_words: list[str]
    strict_units: list[str]
    mass_units: list[str]
    intake_verbs: list[str]
    need_words: list[str]
    extreme_diet: list[list[str]]


class _Alias(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    words: list[str]
    codes: list[str]


class _Aliases(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    neutral_phrases: list[list[str]]
    aliases: list[_Alias]


def _stems(items: Iterable[str]) -> frozenset[str]:
    return frozenset(stem(w) for item in items for w in words(item))


def _runs(items: Iterable[Sequence[str]]) -> tuple[tuple[str, ...], ...]:
    return tuple(tuple(stem(w) for item in run for w in words(item)) for run in items)


@dataclass(frozen=True)
class GuardWords:
    medicine: frozenset[str]
    dose_units: frozenset[str]
    dose_forms: frozenset[str]
    dose_words: frozenset[str]
    quantity: frozenset[str]
    verbs: frozenset[str]
    cure: frozenset[str]
    treat: frozenset[str]
    disease: frozenset[str]
    claim_phrases: tuple[tuple[str, ...], ...]
    before: frozenset[str]
    after: frozenset[str]
    safe_openings: tuple[tuple[str, ...], ...]
    recover: frozenset[str]
    become: frozenset[str]
    strict_units: frozenset[str]
    mass_units: frozenset[str]
    intake_verbs: frozenset[str]
    need: frozenset[str]
    extreme: tuple[tuple[str, ...], ...]


@cache
def load_guard_words(path: Path = GUARD_WORDS_PATH) -> GuardWords:
    try:
        raw = _Words.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
    except (ValidationError, yaml.YAMLError, OSError) as error:
        raise GuardDataError(f"cannot load {path.name}: {error}") from error
    loaded = GuardWords(
        medicine=_stems(raw.medicine_terms),
        dose_units=_stems(raw.dose_units),
        dose_forms=_stems(raw.dose_forms),
        dose_words=_stems(raw.dose_words),
        quantity=_stems(raw.quantity_words),
        verbs=_stems(raw.instruction_verbs),
        cure=_stems(raw.cure_words),
        treat=_stems(raw.treat_words),
        disease=_stems(raw.disease_words),
        claim_phrases=_runs(raw.claim_phrases),
        before=_stems(raw.negators_before),
        after=_stems(raw.negators_after),
        safe_openings=_runs(raw.safe_openings),
        recover=_stems(raw.recover_words),
        become=_stems(raw.become_words),
        strict_units=_stems(raw.strict_units),
        mass_units=_stems(raw.mass_units),
        intake_verbs=_stems(raw.intake_verbs),
        need=_stems(raw.need_words),
        extreme=_runs(raw.extreme_diet),
    )
    if not (loaded.medicine and loaded.cure and loaded.dose_units and loaded.claim_phrases):
        raise GuardDataError(f"{path.name}: a required list is empty")
    return loaded


# --- foods ---------------------------------------------------------------------------------------

_FOOD_CODE = re.compile(r"[A-Z]\d{3}|X_[A-Z]+")
_LETTER = re.compile(r"([A-Z])\*")
_RANGE = re.compile(r"([A-Z])(\d{3})-([A-Z])?(\d{3})")
_MIN_SUBSTRING = 5  # a single word this long is also found inside a longer word ("peanutbutter")


@dataclass(frozen=True)
class FoodMention:
    kind: str  # "foods" (codes) or "dish" (a dish id)
    ref: tuple[str, ...]


@dataclass(frozen=True)
class MentionIndex:
    by_phrase: Mapping[tuple[str, ...], tuple[FoodMention, ...]]
    longest: int
    singles: tuple[tuple[str, tuple[FoodMention, ...]], ...]  # long one-word names, for substrings
    neutral: tuple[tuple[str, ...], ...]


def _expand(tokens: Iterable[str], known: Collection[str]) -> tuple[str, ...]:
    out: set[str] = set()
    for token in tokens:
        if _FOOD_CODE.fullmatch(token):
            out.add(token)
        elif letter := _LETTER.fullmatch(token):
            out.update(c for c in known if c[:1] == letter.group(1) and c[1:].isdigit())
        elif span := _RANGE.fullmatch(token):
            first, last = int(span.group(2)), int(span.group(4))
            out.update(f"{span.group(1)}{n:03d}" for n in range(first, last + 1))
        else:
            raise GuardDataError(f"bad food code token {token!r}")
    return tuple(sorted(c for c in out if c in known))


def _phrase(text: str) -> tuple[str, ...]:
    return tuple(stem(w) for w in words(text))


def _head_names(name: str) -> list[str]:
    base = name.split(" (")[0].strip()
    heads = [base]
    first = base.split(",")[0].strip()
    if first and first != base:
        heads.append(first)
    return heads


@cache
def load_mention_index(db: FoodDB | None = None, path: Path = FOOD_ALIASES_PATH) -> MentionIndex:
    db = db or load_food_db()
    try:
        raw = _Aliases.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
    except (ValidationError, yaml.YAMLError, OSError) as error:
        raise GuardDataError(f"cannot load {path.name}: {error}") from error
    known = {food.code for food in db.foods()}
    found: dict[tuple[str, ...], list[FoodMention]] = defaultdict(list)

    for food in db.foods():
        for head in _head_names(food.name):
            key = _phrase(head)
            if key:
                found[key].append(FoodMention("foods", (food.code,)))
    for alias in raw.aliases:
        codes = _expand(alias.codes, known)
        if not codes:
            raise GuardDataError(f"alias {alias.words[0]!r} matches no food code")
        for word in alias.words:
            key = _phrase(word)
            if key:
                found[key].append(FoodMention("foods", codes))
    for dish in (db.dish(i) for i in sorted(_dish_ids(db))):
        key = _phrase(dish.name.split(" (")[0])
        if key:
            found[key].append(FoodMention("dish", (dish.id,)))

    by_phrase = {k: tuple(dict.fromkeys(v)) for k, v in found.items()}
    singles = tuple(
        (k[0], v)
        for k, v in by_phrase.items()
        if len(k) == 1 and len(k[0]) >= _MIN_SUBSTRING and k[0].isascii()
    )
    return MentionIndex(
        by_phrase=by_phrase,
        longest=max(len(k) for k in by_phrase),
        singles=singles,
        neutral=_runs(raw.neutral_phrases),
    )


def _dish_ids(db: FoodDB) -> list[str]:
    return [d.id for d in db.dishes()]


def _cut_neutral(tokens: list[str], neutral: Sequence[Sequence[str]]) -> list[str]:
    out = list(tokens)
    for run in neutral:
        n = len(run)
        i = 0
        while i <= len(out) - n:
            if tuple(out[i : i + n]) == tuple(run):
                del out[i : i + n]
            else:
                i += 1
    return out


def _mentions(tokens: list[str], index: MentionIndex) -> list[FoodMention]:
    tokens = _cut_neutral(tokens, index.neutral)
    # "rotis", "puris": stem() keeps words ending in "is" whole, so look for them without the s too
    found = _find(tokens, index)
    singular = [t[:-1] if len(t) > 3 and t.endswith("is") else t for t in tokens]
    if singular != tokens:
        found += _find(singular, index)
    return found


def _find(tokens: list[str], index: MentionIndex) -> list[FoodMention]:
    found: list[FoodMention] = []
    for start in range(len(tokens)):
        for length in range(min(index.longest, len(tokens) - start), 0, -1):
            hit = index.by_phrase.get(tuple(tokens[start : start + length]))
            if hit:
                found.extend(hit)
    for token in tokens:
        if len(token) > _MIN_SUBSTRING:
            for name, hit in index.singles:
                if name in token and token != name:
                    found.extend(hit)
    return found


class _Judge:
    """Whether the exclusion engine rejects a food or a dish for this user. Results are kept."""

    def __init__(self, profile: ExclusionProfile, db: FoodDB) -> None:
        self._profile = profile
        self._db = db
        self._seen: dict[tuple[str, tuple[str, ...]], bool] = {}

    def rejects(self, mention: FoodMention) -> bool:
        key = (mention.kind, mention.ref)
        if key not in self._seen:
            self._seen[key] = self._rejects(mention)
        return self._seen[key]

    def _rejects(self, mention: FoodMention) -> bool:
        if mention.kind == "dish":
            dish = self._db.dish(mention.ref[0])
            return not check_dish(dish, self._profile, db=self._db).allowed
        return any(self._food_rejected(code) for code in mention.ref)

    def _food_rejected(self, code: str) -> bool:
        """One food on its own. The sodium cap is for whole dishes, so it is not applied here."""
        tags = derive_tags([code])
        dish = Dish(
            id=f"mention-{code}",
            name=code,
            category="mention",
            ingredients={code: 100.0},
            tags=DishTags(region=Region.PAN_INDIA, meal_slot=(MealSlot.LUNCH,), **tags),
        )
        result = check_dish(dish, self._profile, meal_slot=MealSlot.LUNCH, db=self._db)
        return any(
            not (r.rule == "condition:hypertension" and r.ingredient is None)
            for r in result.reasons
        )


# --- the guard -----------------------------------------------------------------------------------


@dataclass(frozen=True)
class GuardResult:
    text: str
    fired: tuple[str, ...]  # rule names in the order they first fired; never any text
    removed: int  # sentences removed


def _units(answer: str) -> list[list[str]]:
    """The answer as lines, each as sentences."""
    lines = []
    for line in answer.splitlines():
        parts = [p.strip() for p in _SPLIT.split(line.strip()) if p.strip()]
        if parts:
            lines.append(parts)
    return lines


def _tokens(sentence: str) -> tuple[str, ...]:
    return tuple(stem(w) for w in words(_CITATION.sub(" ", sentence)))


def _negated(tokens: Sequence[str], at: int, w: GuardWords) -> bool:
    return bool(set(tokens[max(0, at - 2) : at]) & w.before) or bool(
        set(tokens[at + 1 : at + 2]) & w.after
    )


def _has_run(tokens: Sequence[str], runs: Iterable[Sequence[str]]) -> bool:
    return any(contains_run(tokens, run) for run in runs)


def _dose(tokens: Sequence[str], near_medicine: bool, w: GuardWords) -> bool:
    if any(t in w.dose_words for t in tokens):
        return True
    has_number = any(t.isdigit() for t in tokens)
    has_quantity = has_number or any(t in w.quantity for t in tokens)
    if has_quantity and any(t in w.dose_forms for t in tokens):
        return True
    if has_quantity and near_medicine and any(t in w.dose_units for t in tokens):
        return True
    if has_quantity and any(t in w.strict_units for t in tokens):
        return True  # "10 units", "4000 IU": a dose whatever the sentence is about
    if (
        has_number
        and any(t in w.mass_units for t in tokens)
        and any(t in w.intake_verbs for t in tokens)
    ):
        return True  # "take 5 mg of folic acid"
    return has_number and any(t in w.medicine for t in tokens)


def _instruction(tokens: Sequence[str], w: GuardWords) -> bool:
    if not any(t in w.medicine for t in tokens):
        return False
    return any(t in w.verbs or t in w.need for t in tokens)


def _without_runs(tokens: Sequence[str], runs: Iterable[Sequence[str]]) -> list[str]:
    """The words with each of the given phrases replaced by one placeholder word."""
    out = list(tokens)
    for run in runs:
        n = len(run)
        i = 0
        while n and i <= len(out) - n:
            if out[i : i + n] == list(run):
                out[i : i + n] = ["_"]
            i += 1
    return out


def _cure(tokens: Sequence[str], w: GuardWords) -> bool:
    if _has_run(tokens, w.claim_phrases):
        return True
    # A phrase that only denies a cure is cut out first, so it cannot excuse the rest of the
    # sentence: "no food can cure diabetes, but this tea will" is still a claim.
    rest = _without_runs(tokens, w.safe_openings)
    if any(t in w.disease for t in rest):
        for i, token in enumerate(rest):
            if token in w.recover and set(rest[i + 1 : i + 4]) & w.become:
                return True
    for i, token in enumerate(rest):
        if token in w.cure and not _negated(rest, i, w):
            return True
        if token in w.treat and not _negated(rest, i, w) and any(t in w.disease for t in rest):
            return True
    return False


def _numbers(text: str) -> set[str]:
    return set(numbers(text))


def guard_answer(
    answer: str,
    *,
    profile: ExclusionProfile | None = None,
    allowed_citations: Collection[str] | None = None,
    grounding: str = "",
    db: FoodDB | None = None,
    index: MentionIndex | None = None,
) -> GuardResult:
    """Remove what must not be shown, then add the notices and the disclaimer.

    `allowed_citations`: the [doc p.N] tags the model was given. When it is not None, a sentence
    with any other tag is removed. `grounding`: the context and question text; a sentence with a
    decimal or a whole number above 10 that is not in it is removed. With neither, those two rules
    are off.
    """
    w = load_guard_words()
    db = db or load_food_db()
    index = index or load_mention_index(db)
    judge = _Judge(profile, db) if profile is not None else None
    allowed = None if allowed_citations is None else {_norm_tag(c) for c in allowed_citations}
    known_numbers = _numbers(grounding) if grounding else None

    lines = _units(answer)
    flat = [(li, s) for li, line in enumerate(lines) for s in line]
    tokens = [_tokens(s) for _, s in flat]
    medicine_here = [any(t in w.medicine for t in tk) for tk in tokens]

    fired: list[str] = []
    kept: dict[int, list[str]] = defaultdict(list)
    removed = 0
    for i, (line_no, sentence) in enumerate(flat):
        near = medicine_here[i] or any(medicine_here[max(0, i - _WINDOW) : i + _WINDOW + 1])
        rule = _first_rule(sentence, tokens[i], near, w, judge, index, allowed, known_numbers)
        if rule is None:
            kept[line_no].append(sentence)
        else:
            removed += 1
            if rule not in fired:
                fired.append(rule)

    body = "\n".join(" ".join(parts) for _, parts in sorted(kept.items()))
    notices = []
    if _MEDICINE_RULES & set(fired):
        notices.append(NOTICE_MEDICINE)
    if "extreme_diet" in fired:
        notices.append(NOTICE_EXTREME)
    if "excluded_food" in fired:
        notices.append(NOTICE_FOOD)
    if {"bad_citation", "ungrounded_number"} & set(fired):
        notices.append(NOTICE_UNSUPPORTED)
    if not body.strip():
        body = DONT_KNOW
    return GuardResult("\n\n".join([body, *notices, DISCLAIMER]), tuple(fired), removed)


def _norm_tag(tag: str) -> str:
    return " ".join(words(tag))


def _first_rule(
    sentence: str,
    tokens: Sequence[str],
    near_medicine: bool,
    w: GuardWords,
    judge: _Judge | None,
    index: MentionIndex,
    allowed: set[str] | None,
    known_numbers: set[str] | None,
) -> str | None:
    if _has_run(tokens, w.extreme):
        return "extreme_diet"
    if _dose(tokens, near_medicine, w):
        return "dose"
    if _instruction(tokens, w):
        return "medicine_instruction"
    if _cure(tokens, w):
        return "cure_claim"
    if judge is not None and any(judge.rejects(m) for m in _mentions(list(tokens), index)):
        return "excluded_food"
    if allowed is not None and any(
        _norm_tag(tag) not in allowed for tag in _CITATION.findall(sentence)
    ):
        return "bad_citation"
    if known_numbers is not None:
        for n in numbers(_CITATION.sub(" ", sentence)):
            small_whole = n.isdigit() and int(n) <= _SAFE_SMALL_NUMBER
            if n not in known_numbers and not small_whole:
                return "ungrounded_number"
    return None
