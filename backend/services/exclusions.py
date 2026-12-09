"""Decide whether a dish is allowed for a person. Deterministic: no model output is used.

The rules are in backend/data/exclusion_rules.yaml; this module only loads and applies them.
It fails closed: a dish with an ingredient the rules do not classify, or a rules file that does
not load, is never reported as allowed.
"""

import re
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, ValidationError

from backend.models.exclusion import (
    DietPattern,
    ExclusionProfile,
    ExclusionResult,
    Fast,
    Reason,
)
from backend.models.food import Allergen, Dish, DishTags, MealSlot
from backend.models.profile import Condition
from backend.services.constants_loader import load_constants
from backend.services.food_db import FoodDB, load_food_db

RULES_PATH = Path(__file__).resolve().parents[1] / "data" / "exclusion_rules.yaml"

_FOOD_CODE = re.compile(r"[A-Z]\d{3}")
_EXACT = re.compile(r"[A-Z]\d{3}|X_[A-Z]+")
_LETTER = re.compile(r"([A-W])\*")
_RANGE = re.compile(r"([A-W])(\d{3})-\1(\d{3})")
_TAG_FIELDS = frozenset(
    name for name, field in DishTags.model_fields.items() if field.annotation is bool
)


class RulesError(ValueError):
    """The rules file is invalid. Nothing may be decided from a broken rules file."""


# --- the rules file ----------------------------------------------------------------------------


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class _Warn(_Strict):
    groups: list[str]
    message: str


class _GroupRule(_Strict):
    forbid: list[str] = []
    require_tags: list[str] = []
    forbid_tags: list[str] = []
    warn: list[_Warn] = []


class _AllergenSource(_Strict):
    codes: list[str]
    why: str


class _ConditionRule(_Strict):
    forbid: list[str] = []
    why: str


class _SodiumRule(_Strict):
    daily_cap_constant: str
    salt_codes: list[str]
    salt_sodium_numerator_constant: str
    salt_sodium_denominator_constant: str
    negligible_codes: list[str]
    slot_share: dict[MealSlot, float]


class _RawRules(_Strict):
    classified: list[str]
    groups: dict[str, list[str]]
    diets: dict[DietPattern, _GroupRule]
    fasting: dict[Fast, _GroupRule]
    allergens: dict[Allergen, list[_AllergenSource]]
    conditions: dict[Condition, _ConditionRule]
    sodium: _SodiumRule


@dataclass(frozen=True)
class _Matcher:
    codes: frozenset[str]
    letters: frozenset[str]

    def __contains__(self, code: str) -> bool:
        if code in self.codes:
            return True
        return bool(_FOOD_CODE.fullmatch(code)) and code[0] in self.letters


def _matcher(tokens: Iterable[str]) -> _Matcher:
    codes: set[str] = set()
    letters: set[str] = set()
    for token in tokens:
        if _EXACT.fullmatch(token):
            codes.add(token)
        elif letter := _LETTER.fullmatch(token):
            letters.add(letter.group(1))
        elif span := _RANGE.fullmatch(token):
            first, last = int(span.group(2)), int(span.group(3))
            if first > last:
                raise RulesError(f"range {token} runs backwards")
            codes.update(f"{span.group(1)}{n:03d}" for n in range(first, last + 1))
        else:
            raise RulesError(f"bad code token {token!r}")
    return _Matcher(frozenset(codes), frozenset(letters))


@dataclass(frozen=True)
class _Rule:
    forbid: tuple[tuple[str, _Matcher], ...]  # (group name, matcher)
    require_tags: tuple[str, ...]
    forbid_tags: tuple[str, ...]
    warn: tuple[tuple[_Matcher, str], ...]


@dataclass(frozen=True)
class _Source:
    matcher: _Matcher
    why: str


@dataclass(frozen=True)
class Rules:
    classified: _Matcher
    diets: Mapping[DietPattern, _Rule]
    fasting: Mapping[Fast, _Rule]
    allergens: Mapping[Allergen, tuple[_Source, ...]]
    conditions: Mapping[Condition, _Rule]
    condition_why: Mapping[Condition, str]
    salt: _Matcher
    negligible: _Matcher
    slot_share: Mapping[MealSlot, float]
    daily_cap_constant: str
    salt_numerator: str
    salt_denominator: str
    all_matchers: tuple[_Matcher, ...]


def _compile(raw: _RawRules) -> Rules:
    groups = {name: _matcher(tokens) for name, tokens in raw.groups.items()}

    def group(name: str) -> _Matcher:
        if name not in groups:
            raise RulesError(f"unknown group {name!r}")
        return groups[name]

    def tags(names: Sequence[str]) -> tuple[str, ...]:
        for name in names:
            if name not in _TAG_FIELDS:
                raise RulesError(f"{name!r} is not a boolean dish tag")
        return tuple(names)

    def rule(entry: _GroupRule) -> _Rule:
        return _Rule(
            forbid=tuple((n, group(n)) for n in entry.forbid),
            require_tags=tags(entry.require_tags),
            forbid_tags=tags(entry.forbid_tags),
            warn=tuple(
                (_matcher(t for g in w.groups if group(g) for t in raw.groups[g]), w.message)
                for w in entry.warn
            ),
        )

    for enum, given in ((DietPattern, raw.diets), (Fast, raw.fasting), (Allergen, raw.allergens)):
        missing = {m.value for m in enum} - {k.value for k in given}
        if missing:
            raise RulesError(f"no rules for {sorted(missing)}")
    if set(raw.sodium.slot_share) != set(MealSlot):
        raise RulesError("slot_share must cover every meal slot")
    if not all(0 < share <= 1 for share in raw.sodium.slot_share.values()):
        raise RulesError("each slot share must be above 0 and at most 1")
    if sum(raw.sodium.slot_share.values()) > 1.0 + 1e-9:
        raise RulesError("slot shares add up to more than 1")
    if Condition.NONE in raw.conditions:
        raise RulesError("`none` cannot have rules")
    if Condition.HYPERTENSION not in raw.conditions:
        raise RulesError("hypertension needs an entry: its sodium cap is applied under it")

    classified = _matcher(raw.classified)
    all_tokens = [t for tokens in raw.groups.values() for t in tokens]
    all_tokens += [t for sources in raw.allergens.values() for s in sources for t in s.codes]
    all_tokens += raw.classified + raw.sodium.salt_codes + raw.sodium.negligible_codes
    return Rules(
        classified=classified,
        diets={k: rule(v) for k, v in raw.diets.items()},
        fasting={k: rule(v) for k, v in raw.fasting.items()},
        allergens={
            a: tuple(_Source(_matcher(s.codes), s.why) for s in sources)
            for a, sources in raw.allergens.items()
        },
        conditions={k: rule(_GroupRule(forbid=v.forbid)) for k, v in raw.conditions.items()},
        condition_why={k: v.why for k, v in raw.conditions.items()},
        salt=_matcher(raw.sodium.salt_codes),
        negligible=_matcher(raw.sodium.negligible_codes),
        slot_share=dict(raw.sodium.slot_share),
        daily_cap_constant=raw.sodium.daily_cap_constant,
        salt_numerator=raw.sodium.salt_sodium_numerator_constant,
        salt_denominator=raw.sodium.salt_sodium_denominator_constant,
        all_matchers=(_matcher(all_tokens),),
    )


@lru_cache
def load_rules(path: Path = RULES_PATH) -> Rules:
    try:
        raw = _RawRules.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
    except (ValidationError, yaml.YAMLError, OSError) as error:
        raise RulesError(f"cannot load {path.name}: {error}") from error
    return _compile(raw)


def codes_not_in(known: Collection[str], rules: Rules | None = None) -> list[str]:
    """Rule codes (ranges expanded) that are not food codes. A typo in the rules shows up here."""
    matcher = (rules or load_rules()).all_matchers[0]
    unknown = sorted(c for c in matcher.codes if c not in known)
    unknown += sorted(f"{x}*" for x in matcher.letters if not any(k[:1] == x for k in known))
    return unknown


# --- the check ---------------------------------------------------------------------------------


def _label(db: FoodDB, code: str) -> str:
    try:
        return f"{db.food(code).name.split(' (')[0]} ({code})"
    except KeyError:
        return code


def _sodium_mg(
    dish: Dish, db: FoodDB, rules: Rules, mg_per_g_salt: float
) -> tuple[float, tuple[str, ...]]:
    """Sodium in one serving: a lower bound, and the ingredients with no sodium value."""
    total = 0.0
    unknown: list[str] = []
    for code, grams in dish.ingredients.items():
        if code in rules.salt:
            total += grams * mg_per_g_salt
        elif code in rules.negligible:
            continue
        else:
            try:
                per_100g = db.food(code).nutrients.get("sodium_mg")
            except KeyError:
                per_100g = None
            if per_100g is None:
                unknown.append(code)
            else:
                total += per_100g * grams / 100
    return total, tuple(unknown)


def check_dish(
    dish: Dish,
    profile: ExclusionProfile,
    *,
    meal_slot: MealSlot | None = None,
    db: FoodDB | None = None,
) -> ExclusionResult:
    """Allowed or rejected, with every reason. Rejects if any rule fires.

    `meal_slot` picks the sodium cap for hypertension. Without it, the strictest cap of the
    dish's own meal slots is used.
    """
    rules = load_rules()
    db = db or load_food_db()
    reasons: list[Reason] = []
    warnings: list[str] = []

    def reject(rule: str, ingredient: str | None, message: str) -> None:
        reason = Reason(rule=rule, ingredient=ingredient, message=message)
        if reason not in reasons:
            reasons.append(reason)

    def apply(label: str, rule: _Rule, what: str) -> None:
        for name, matcher in rule.forbid:
            for code in dish.ingredients:
                if code in matcher:
                    reject(label, code, f"{_label(db, code)} is not allowed: {what} ({name}).")
        for tag in rule.require_tags:
            if not getattr(dish.tags, tag):
                reject(label, None, f"The dish is not tagged `{tag}`, which {what} needs.")
        for tag in rule.forbid_tags:
            if getattr(dish.tags, tag):
                reject(label, None, f"The dish is tagged `{tag}`, which {what} does not allow.")
        for matcher, message in rule.warn:
            if any(code in matcher for code in dish.ingredients) and message not in warnings:
                warnings.append(message)

    for code in dish.ingredients:
        if code not in rules.classified:
            reject("data:unclassified", code, f"Ingredient {code} is not classified; not checked.")

    for allergen in sorted(profile.allergens, key=lambda a: a.value):
        label = f"allergy:{allergen.value}"
        before = len(reasons)
        for source in rules.allergens[allergen]:
            for code in dish.ingredients:
                if code in source.matcher:
                    reject(label, code, f"{_label(db, code)}: {source.why}.")
        if len(reasons) > before:
            continue  # an ingredient already explains it
        if allergen in dish.tags.allergens:
            reject(label, None, f"The dish is listed as containing {allergen.value}.")
        if allergen in dish.tags.may_contain:
            reject(label, None, f"The dish may contain {allergen.value} in common recipes.")

    apply(f"diet:{profile.diet.value}", rules.diets[profile.diet], f"a {profile.diet.value} diet")
    for fast in sorted(profile.fasting, key=lambda f: f.value):
        apply(f"fasting:{fast.value}", rules.fasting[fast], f"the {fast.value} fast")

    sodium_mg: float | None = None
    cap_mg: float | None = None
    for condition in profile.conditions:
        if condition is Condition.NONE:
            continue
        if condition in rules.conditions:
            apply(
                f"condition:{condition.value}",
                rules.conditions[condition],
                f"{condition.value}: {rules.condition_why[condition]}",
            )
        else:
            warnings.append(f"No exclusion rules exist for {condition.value}; none were applied.")
        if condition is Condition.HYPERTENSION:
            constants = load_constants()
            slots = [meal_slot] if meal_slot else list(dish.tags.meal_slot)
            share = min(rules.slot_share[s] for s in slots)
            cap_mg = constants.get(rules.daily_cap_constant).number * share
            mg_per_g_salt = (
                constants.get(rules.salt_numerator).number
                / constants.get(rules.salt_denominator).number
            )
            sodium_mg, unknown = _sodium_mg(dish, db, rules, mg_per_g_salt)
            if sodium_mg > cap_mg:
                reject(
                    "condition:hypertension",
                    None,
                    f"About {sodium_mg:.0f} mg sodium in one serving; the cap is {cap_mg:.0f} mg "
                    f"for this meal.",
                )
            if unknown:
                warnings.append("Sodium is a lower bound: no value for " + ", ".join(unknown) + ".")

    return ExclusionResult(
        dish_id=dish.id,
        allowed=not reasons,
        reasons=tuple(reasons),
        warnings=tuple(warnings),
        sodium_mg=None if sodium_mg is None else round(sodium_mg, 1),
        sodium_cap_mg=None if cap_mg is None else round(cap_mg, 1),
    )
