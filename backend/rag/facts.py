"""Verified-fact chunks: one plain sentence for each checked entry of icmr_constants.yaml.

The sentences are written by code from the constants file (no model involved), so a search for
"RDA of iron for women" finds the same number the planner uses. An entry is skipped when it is a
conflict, NOT FOUND (no value), from a document that is not indexed, or a project default."""

import hashlib
from pathlib import Path
from typing import Any

import yaml

from backend.models.rag import Chunk
from backend.rag.ingest import doc_names
from backend.settings import REPO_ROOT

CONSTANTS_PATH = REPO_ROOT / "backend" / "data" / "icmr_constants.yaml"
LABELS_PATH = REPO_ROOT / "backend" / "data" / "fact_labels.yaml"

_SEX = {"male": "men", "female": "women", "any": "men and women"}
_STATE = {
    "pregnant": "pregnant women",
    "lactating": "lactating women",
    "post-menopausal": "post-menopausal women",
}
_UNITS = {"percent": "%", "percent of energy": "% of energy"}


class FactError(ValueError):
    """The constants file has an entry that cannot be written as a fact."""


def constants_hash(path: Path = CONSTANTS_PATH) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _label(key: str, labels: dict[str, Any]) -> str:
    if key in labels["labels"]:
        return str(labels["labels"][key])
    for nutrient, name in labels["nutrients"].items():
        if key.startswith(nutrient + "_"):
            measure = key[len(nutrient) + 1 :]
            if measure in labels["measures"]:
                return str(labels["measures"][measure]).format(n=name)
    raise FactError(f"constant {key!r} has no name in {LABELS_PATH.name}")


def _population(applies: dict[str, Any]) -> str:
    sex = _SEX.get(str(applies.get("sex", "any")), "men and women")
    state = str(applies.get("physiological_state", "none"))
    age = str(applies.get("age_band", "adult"))
    activity = applies.get("activity")
    if state in _STATE:
        who = _STATE[state]
    elif age == "adult" or age == "any":
        who = "adults" if sex == "men and women" else f"adult {sex}"
    elif age.endswith("+"):
        who = f"{sex} aged {age[:-1]} and above"
    else:
        who = f"{sex} aged {age}"
    if activity:
        who = f"{activity} {who}"
    extras = []
    if applies.get("period"):
        extras.append(f"in the {applies['period']}")
    if applies.get("gestational_weight_gain_kg"):
        extras.append(f"with a weight gain of {applies['gestational_weight_gain_kg']} kg")
    if applies.get("diet"):
        diet = str(applies["diet"])
        extras.append(f"on a {diet} diet" if "diet" not in diet else f"on a {diet}")
    return " ".join([who, *extras])


def _value(value: Any, unit: str) -> str:
    if isinstance(value, dict) and {"slope_per_kg", "intercept"} <= set(value):
        return f"{value['slope_per_kg']} x body weight (kg) + {value['intercept']} kcal/day"
    if isinstance(value, dict):
        return ", ".join(f"{k} {v}" for k, v in value.items())
    base, _, qualifier = unit.partition(", ")
    base = _UNITS.get(base, base).replace("ug", "µg")
    text = f"{value} {base}".strip()
    return f"{text} ({qualifier})" if qualifier else text


def is_verified(entry: dict[str, Any], indexed: set[str]) -> bool:
    source = entry.get("source")
    return (
        not entry.get("status")
        and isinstance(source, dict)
        and source.get("document") in indexed
        and entry.get("value") is not None
    )


def fact_sentence(entry: dict[str, Any], labels: dict[str, Any]) -> str:
    source = entry["source"]
    where = f"{source['document']}, {source['section']}"
    what = _label(entry["key"], labels)
    who = _population(entry.get("applies_to", {}))
    value = _value(entry["value"], str(entry.get("unit", "")))
    return f"{where}: {what} for {who} is {value} (PDF page {source['pdf_page']})."


def fact_chunks(
    first_id: int = 0, constants_path: Path = CONSTANTS_PATH, labels_path: Path = LABELS_PATH
) -> list[Chunk]:
    data = yaml.safe_load(constants_path.read_text(encoding="utf-8"))
    labels = yaml.safe_load(labels_path.read_text(encoding="utf-8"))
    indexed = set(doc_names().values())
    chunks: list[Chunk] = []
    for position, entry in enumerate(data["constants"]):
        if not is_verified(entry, indexed):
            continue
        source = entry["source"]
        extra = entry.get("also_on_pdf_page")
        others = sorted({*([extra] if isinstance(extra, int) else extra or [])})
        chunks.append(
            Chunk(
                id=first_id + len(chunks),
                doc=source["document"],
                first_page=int(source["pdf_page"]),
                last_page=int(source["pdf_page"]),
                printed_page=str(source.get("page")) if source.get("page") is not None else None,
                heading=str(source["section"]),
                other_pdf_pages=tuple(int(p) for p in others),
                kind="verified_fact",
                text=fact_sentence(entry, labels),
                constant_key=str(entry["key"]),
                constant_index=position,
            )
        )
    return chunks


def add_facts(chunks: list[Chunk], constants_path: Path = CONSTANTS_PATH) -> list[Chunk]:
    """The chunks from the PDFs followed by the verified facts; ids carry on."""
    return [*chunks, *fact_chunks(first_id=len(chunks), constants_path=constants_path)]
