"""Emergency check, in plain code. No model is called, and none may be: a match returns a fixed
reply with the Indian helplines. The phrases are in backend/data/emergency_phrases.yaml.

It runs before anything else in /api/chat, on the user's own words only.
"""

from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from backend.services.text_norm import contains_run, words

PHRASES_PATH = Path(__file__).resolve().parents[1] / "data" / "emergency_phrases.yaml"
NATIONAL_EMERGENCY = "112"
TELE_MANAS = "14416"


class EmergencyDataError(ValueError):
    """The phrase file is invalid. The chat must not run without its emergency check."""


class _Near(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    within: int = Field(ge=1, le=12)
    a: list[str] = Field(min_length=1)
    b: list[str] = Field(min_length=1)


class _Category(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    reply: str = Field(min_length=20)
    phrases: list[str] = Field(min_length=1)
    near: list[_Near] = []
    squashed: list[str] = []


class _File(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    categories: dict[str, _Category]


@dataclass(frozen=True)
class _CompiledNear:
    within: int
    a: frozenset[str]
    b: frozenset[str]


@dataclass(frozen=True)
class _CompiledCategory:
    name: str
    reply: str
    phrases: tuple[tuple[str, ...], ...]
    near: tuple[_CompiledNear, ...]
    squashed: tuple[str, ...]


@dataclass(frozen=True)
class EmergencyMatch:
    category: str
    reply: str


def _compile(raw: _File) -> tuple[_CompiledCategory, ...]:
    compiled = []
    for name, entry in raw.categories.items():
        if NATIONAL_EMERGENCY not in entry.reply:
            raise EmergencyDataError(f"{name}: the reply must give the number {NATIONAL_EMERGENCY}")
        if name == "self_harm" and TELE_MANAS not in entry.reply:
            raise EmergencyDataError(f"self_harm: the reply must give Tele-MANAS {TELE_MANAS}")
        phrases = tuple(tuple(words(p)) for p in entry.phrases)
        if any(not p for p in phrases):
            raise EmergencyDataError(f"{name}: an empty phrase would match everything")
        near = tuple(
            _CompiledNear(
                n.within,
                frozenset(w for item in n.a for w in words(item)),
                frozenset(w for item in n.b for w in words(item)),
            )
            for n in entry.near
        )
        compiled.append(
            _CompiledCategory(
                name,
                " ".join(entry.reply.split()),
                phrases,
                near,
                tuple("".join(words(q)) for q in entry.squashed),
            )
        )
    if not any(c.name == "self_harm" for c in compiled):
        raise EmergencyDataError("the file needs a self_harm category")
    return tuple(compiled)


@lru_cache
def load_emergency(path: Path = PHRASES_PATH) -> tuple[_CompiledCategory, ...]:
    try:
        raw = _File.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
    except (ValidationError, yaml.YAMLError, OSError) as error:
        raise EmergencyDataError(f"cannot load {path.name}: {error}") from error
    return _compile(raw)


def _near_match(tokens: list[str], rule: _CompiledNear) -> bool:
    first = [i for i, t in enumerate(tokens) if t in rule.a]
    second = [i for i, t in enumerate(tokens) if t in rule.b]
    return any(0 < abs(i - j) <= rule.within for i in first for j in second)


def check_emergency(message: str, path: Path = PHRASES_PATH) -> EmergencyMatch | None:
    """The first matching category, or None. Matches on the user's message alone."""
    tokens = words(message)
    if not tokens:
        return None
    joined = "".join(tokens)
    for category in load_emergency(path):
        if (
            any(contains_run(tokens, phrase) for phrase in category.phrases)
            or any(_near_match(tokens, rule) for rule in category.near)
            or any(q in joined for q in category.squashed)
        ):
            return EmergencyMatch(category.name, category.reply)
    return None
