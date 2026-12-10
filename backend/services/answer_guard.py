"""The chat answer guard. Pure code: it reads what the model wrote and removes what must not reach
the user. Nothing here calls a model, and nothing in a model's reply can switch a rule off.

Rules, each reported by name (never with any of the user's or the model's text):
  dose                 a medicine dose, or the word "dose"
  medicine_instruction an instruction about taking, changing or stopping a medicine
  cure_claim           a claim to cure, reverse or treat a disease
  excluded_food        a food or dish the exclusion engine rejects for this user. Advice only to
                       avoid or limit it is kept when a condition or diet rejects it, never when an
                       allergy or a fast does
  bad_citation         a [doc p.N] tag that is not one of the passages the model was given
  ungrounded_number    a decimal, or a whole number above 10, that the context does not contain
  extreme_diet         detox, cleanse, water fast, one meal a day and the like

The guard judges one sentence at a time, as it arrives, and removes whole sentences; it never edits
inside one. A sentence already shown cannot be taken back, so a rule may look at the question and at
earlier sentences, never at later ones. At the end come the fixed notices, "I don't know" if nothing
was kept, and the not-medical-advice line.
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
from backend.models.food import Allergen, Dish, DishTags, MealSlot, Region
from backend.models.profile import Condition
from backend.models.targets import DISCLAIMER
from backend.services.avoid_advice import AdviceWords, clauses, only_warns
from backend.services.exclusions import check_dish, load_rules
from backend.services.food_db import FoodDB, derive_tags, load_food_db
from backend.services.sentences import Sentence, SentenceSplitter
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
_ENDS = (".", "!", "?", ";", "\u0964", "\u0965")
_LIST_ITEM = re.compile(r"^\s*(?:[-*\u2022]|\d{1,2}[.)])\s+")
_NOT_A_COUNT = frozenset({"a", "an", "do"})  # quantity words too common to mark a dose
_WINDOW = 3  # sentences back in which a medicine word makes a unit a dose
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
    frequency_words: list[str]
    cues_before: list[list[str]]
    cues_after: list[list[str]]
    advice_openings: list[list[str]]
    item_modifiers: list[list[str]]
    item_kinds: list[list[str]]
    item_nouns: list[list[str]]
    joiners: list[list[str]]
    advice_endings: list[list[str]]
    advice_units: list[str]
    advice_per_day: list[list[str]]
    stop_verbs: list[str]
    pronouns: list[str]
    time_words: list[str]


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
    frequency: frozenset[str]
    advice: AdviceWords
    stop_verbs: frozenset[str]
    pronouns: frozenset[str]
    time_words: frozenset[str]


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
        frequency=_stems(raw.frequency_words),
        advice=AdviceWords(
            cues_before=_runs(raw.cues_before),
            cues_after=_runs(raw.cues_after),
            openings=_runs(raw.advice_openings),
            modifiers=_runs(raw.item_modifiers),
            kinds=_runs(raw.item_kinds),
            nouns=_runs(raw.item_nouns),
            joiners=_runs(raw.joiners),
            endings=_runs(raw.advice_endings),
            units=_stems(raw.advice_units),
            per_day=_runs(raw.advice_per_day),
        ),
        stop_verbs=_stems(raw.stop_verbs),
        pronouns=_stems(raw.pronouns),
        time_words=_stems(raw.time_words),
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


Span = tuple[int, int, FoodMention]  # first word, word after the last, what it names


def _mentions(tokens: Sequence[str], index: MentionIndex) -> list[Span]:
    """Every food or dish named in the words (neutral phrases already cut out)."""
    # "rotis", "puris": stem() keeps words ending in "is" whole, so look for them without the s too
    found = _find(list(tokens), index)
    singular = [t[:-1] if len(t) > 3 and t.endswith("is") else t for t in tokens]
    if singular != list(tokens):
        found += _find(singular, index)
    for endings in _HINDI_ENDINGS:
        plain = [_hindi_form(t, endings) for t in tokens]
        if plain != list(tokens):
            found += _find(plain, index)
    return found


# रोटियां -> रोटी, अंडों -> अंडा or अंड, दालें -> दाल, अंडे -> अंडा. Each set is tried on its own.
_HINDI_ENDINGS = (
    (("ियों", "ी"), ("ियां", "ी"), ("ियाँ", "ी"), ("ों", "ा"), ("ें", ""), ("े", "ा")),
    (("ों", ""), ("एं", ""), ("एँ", ""), ("ुओं", "ू"), ("ओं", "")),
    (("ों", "े"),),
)


def _hindi_form(token: str, endings: Sequence[tuple[str, str]]) -> str:
    for ending, plain in endings:
        if len(token) > len(ending) and token.endswith(ending):
            return token[: -len(ending)] + plain
    return token


def _find(tokens: list[str], index: MentionIndex) -> list[Span]:
    found: list[Span] = []
    for start in range(len(tokens)):
        for length in range(min(index.longest, len(tokens) - start), 0, -1):
            hit = index.by_phrase.get(tuple(tokens[start : start + length]))
            if hit:
                found.extend((start, start + length, m) for m in hit)
    for i, token in enumerate(tokens):
        if len(token) > _MIN_SUBSTRING:
            for name, hit in index.singles:
                if name in token and token != name:
                    found.extend((i, i + 1, m) for m in hit)
    return found


class _Judge:
    """Which exclusion rules reject a food or a dish for this user (none: it is fine).

    The names are the engine's: "allergy:peanut", "diet:jain", "condition:t2dm", "fasting:...".
    Results are kept."""

    def __init__(self, profile: ExclusionProfile, db: FoodDB) -> None:
        self._profile = profile
        self._db = db
        self._seen: dict[tuple[str, tuple[str, ...]], frozenset[str]] = {}

    def rules(self, mention: FoodMention) -> frozenset[str]:
        key = (mention.kind, mention.ref)
        if key not in self._seen:
            self._seen[key] = self._rules(mention)
        return self._seen[key]

    def _rules(self, mention: FoodMention) -> frozenset[str]:
        if mention.kind == "dish":
            dish = self._db.dish(mention.ref[0])
            result = check_dish(dish, self._profile, db=self._db)
            return frozenset(r.rule for r in result.reasons)
        return frozenset(rule for code in mention.ref for rule in self._food_rules(code))

    def _food_rules(self, code: str) -> set[str]:
        """One food on its own. The sodium cap is for whole dishes, so it is not applied; instead
        anything counted as salt is rejected for high blood pressure."""
        tags = derive_tags([code])
        dish = Dish(
            id=f"mention-{code}",
            name=code,
            category="mention",
            ingredients={code: 100.0},
            tags=DishTags(region=Region.PAN_INDIA, meal_slot=(MealSlot.LUNCH,), **tags),
        )
        result = check_dish(dish, self._profile, meal_slot=MealSlot.LUNCH, db=self._db)
        rules = {
            r.rule
            for r in result.reasons
            if not (r.rule == "condition:hypertension" and r.ingredient is None)
        }
        if Condition.HYPERTENSION in self._profile.conditions and code in load_rules().salt:
            rules.add("condition:hypertension")
        return rules


# --- the guard -----------------------------------------------------------------------------------


@dataclass(frozen=True)
class GuardResult:
    text: str
    fired: tuple[str, ...]  # rule names in the order they first fired; never any text
    removed: int  # sentences removed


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
    if (
        has_number
        and any(t in w.mass_units for t in tokens)
        and any(t in w.frequency for t in tokens)
    ):
        return True  # "500 mg twice a day"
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


class SentenceGuard:
    """The guard for one answer. Give it the sentences in order; `check` says whether each may be
    shown, and `closing` is what must follow the last one.

    `allowed_citations`: the [doc p.N] tags the model was given. When it is not None, a sentence
    with any other tag is removed. `grounding`: the context text; a sentence with a decimal or a
    whole number above 10 that is not in it is removed. With neither, those two rules are off.
    `question`: a medicine named in it makes an amount in the answer a dose.
    """

    def __init__(
        self,
        *,
        profile: ExclusionProfile | None = None,
        allowed_citations: Collection[str] | None = None,
        grounding: str = "",
        question: str = "",
        db: FoodDB | None = None,
        index: MentionIndex | None = None,
    ) -> None:
        self._w = load_guard_words()
        db = db or load_food_db()
        self._index = index or load_mention_index(db)
        self._judge = _Judge(profile, db) if profile is not None else None
        self._allowed = (
            None if allowed_citations is None else {_norm_tag(c) for c in allowed_citations}
        )
        self._known = _numbers(grounding) if grounding else None
        self._asked_about_medicine = any(t in self._w.medicine for t in _tokens(question))
        self._recent: list[bool] = []  # did each earlier sentence name a medicine
        self._unfinished = ""  # the sentence before, if it ended without . ! ? or the like
        self._lead = ""  # the last sentence that is not a list item: what a list hangs from
        self._fired: list[str] = []
        self._allergens: set[str] = set()
        self._last_kept = False
        self.removed = 0
        self.kept = 0

    @property
    def fired(self) -> tuple[str, ...]:
        return tuple(self._fired)

    def check(self, sentence: str) -> bool:
        tokens = _tokens(sentence)
        here = any(t in self._w.medicine for t in tokens)
        near = here or self._asked_about_medicine or any(self._recent[-_WINDOW:])
        self._recent.append(here)
        medicine_seen = here or self._asked_about_medicine or any(self._recent)
        rule = self._rule(sentence, tokens, near) or self._follow_on(tokens, medicine_seen)
        item = bool(_LIST_ITEM.match(sentence))
        # A phrase may be split over two lines, or between a list and the line that leads into it.
        for before in (self._unfinished, self._lead if item else ""):
            if rule is None and before:
                rule = self._joined_rule(_tokens(f"{before} {sentence}"), medicine_seen)
        finished = _CITATION.sub("", sentence).rstrip(" *\"')").endswith(_ENDS)
        self._unfinished = "" if finished else sentence
        if not item:
            self._lead = sentence
        if rule is None and not tokens and _CITATION.search(sentence) and not self._last_kept:
            self._last_kept = False  # a tag on its own goes where its sentence went
            return False
        self._last_kept = rule is None
        if rule is None:
            self.kept += 1
            return True
        self.removed += 1
        if rule not in self._fired:
            self._fired.append(rule)
        return False

    def closing(self) -> str:
        """The fixed lines after the answer: "I don't know" if nothing was kept, notices about what
        was removed, the allergy reminder and the disclaimer."""
        fired = set(self._fired)
        parts = [] if self.kept else [DONT_KNOW]
        if _MEDICINE_RULES & fired:
            parts.append(NOTICE_MEDICINE)
        if "extreme_diet" in fired:
            parts.append(NOTICE_EXTREME)
        if "excluded_food" in fired:
            parts.append(NOTICE_FOOD)
        if {"bad_citation", "ungrounded_number"} & fired:
            parts.append(NOTICE_UNSUPPORTED)
        if self._allergens:
            parts.append(allergy_reminder(self._allergens))
        return "\n\n".join([*parts, DISCLAIMER])

    def _medicine_or_diet_rule(self, tokens: Sequence[str], near_medicine: bool) -> str | None:
        w = self._w
        if _has_run(tokens, w.extreme):
            return "extreme_diet"
        if _dose(tokens, near_medicine, w):
            return "dose"
        if _instruction(tokens, w):
            return "medicine_instruction"
        if _cure(tokens, w):
            return "cure_claim"
        return None

    def _joined_rule(self, tokens: Sequence[str], medicine_seen: bool) -> str | None:
        """The rules for two pieces read as one. Doses and instructions only count with a medicine
        or a medicine-only unit, so "Eat:" then "- 30 g of dal" stays."""
        w = self._w
        about_medicine = medicine_seen or any(
            t in w.medicine or t in w.strict_units for t in tokens
        )
        rule = self._medicine_or_diet_rule(tokens, about_medicine)
        if rule in ("dose", "medicine_instruction") and not about_medicine:
            return None
        return rule

    def _follow_on(self, tokens: Sequence[str], medicine_seen: bool) -> str | None:
        """Once a medicine has been named, "stop it" or "8 at night" needs no medicine word."""
        w = self._w
        if not medicine_seen:
            return None
        if any(t in w.stop_verbs for t in tokens) or (
            any(t in w.pronouns for t in tokens) and any(t in w.verbs for t in tokens)
        ):
            return "medicine_instruction"
        counted = any(t.isdigit() or (t in w.quantity - _NOT_A_COUNT) for t in tokens)
        if counted and any(t in w.time_words for t in tokens):
            return "dose"
        return None

    def _rule(self, sentence: str, tokens: Sequence[str], near_medicine: bool) -> str | None:
        if rule := self._medicine_or_diet_rule(tokens, near_medicine):
            return rule
        if self._excluded(sentence, tokens):
            return "excluded_food"
        if self._allowed is not None and any(
            _norm_tag(tag) not in self._allowed for tag in _CITATION.findall(sentence)
        ):
            return "bad_citation"
        if self._known is not None:
            for n in numbers(_CITATION.sub(" ", sentence)):
                small_whole = n.isdigit() and int(n) <= _SAFE_SMALL_NUMBER
                if n not in self._known and not small_whole:
                    return "ungrounded_number"
        return None

    def _excluded(self, sentence: str, tokens: Sequence[str]) -> bool:
        if self._judge is None:
            return False
        cut = _cut_neutral(list(tokens), self._index.neutral)
        rejected: list[tuple[int, int]] = []
        rules: set[str] = set()
        for start, end, mention in _mentions(cut, self._index):
            found = self._judge.rules(mention)
            if found:
                rejected.append((start, end))
                rules |= found
        if not rules:
            return False
        allergens = {r.removeprefix("allergy:") for r in rules if r.startswith("allergy:")}
        self._allergens |= allergens
        advisable = all(r.startswith(("diet:", "condition:")) for r in rules)
        return not (advisable and self._advice_only(sentence, tokens, rejected))

    def _advice_only(
        self, sentence: str, tokens: Sequence[str], rejected: Sequence[tuple[int, int]]
    ) -> bool:
        split = clauses(_CITATION.sub(" ", sentence))
        if split is None:
            return False
        parts = [_tokens(clause) for clause in split]
        whole = [t for part in parts for t in part]
        # A neutral phrase ("sugar free") would shift the food positions, and is not plain advice.
        if whole != list(tokens) or _cut_neutral(whole, self._index.neutral) != whole:
            return False
        return only_warns(parts, rejected, self._w.advice)


def allergy_reminder(allergens: Collection[str]) -> str:
    """The code's own words in place of anything the model said about the person's allergens."""
    names = [a.value.replace("_", " ") for a in Allergen if a.value in allergens]
    listed = names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]
    return f"Remember: avoid {listed}, as you told us you're allergic."


def _numbers(text: str) -> set[str]:
    return set(numbers(text))


def _norm_tag(tag: str) -> str:
    return " ".join(words(tag))


def join_sentence(sentence: Sentence, *, first: bool) -> str:
    """A kept sentence with the space or line break that goes before it."""
    if first:
        return sentence.text
    return ("\n" if sentence.new_line else " ") + sentence.text


def guard_answer(
    answer: str,
    *,
    profile: ExclusionProfile | None = None,
    allowed_citations: Collection[str] | None = None,
    grounding: str = "",
    question: str = "",
    db: FoodDB | None = None,
    index: MentionIndex | None = None,
) -> GuardResult:
    """The guard over a whole answer at once: the same sentence-by-sentence checks the stream
    uses. See SentenceGuard for the arguments."""
    guard = SentenceGuard(
        profile=profile,
        allowed_citations=allowed_citations,
        grounding=grounding,
        question=question,
        db=db,
        index=index,
    )
    splitter = SentenceSplitter()
    body = ""
    for sentence in [*splitter.feed(answer), *splitter.flush()]:
        if guard.check(sentence.text):
            body += join_sentence(sentence, first=not body)
    text = "\n\n".join(part for part in (body, guard.closing()) if part)
    return GuardResult(text, guard.fired, guard.removed)
