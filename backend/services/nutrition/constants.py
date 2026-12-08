"""Lookup over the already-loaded constants data. No I/O here."""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from backend.models.targets import InputValue, TargetValue

PROJECT_DEFAULT = "project default"


class ConstantError(LookupError):
    """A constant is missing, ambiguous or unresolved. Never guess in its place."""


@dataclass(frozen=True)
class Constant:
    key: str
    value: Any
    unit: str
    source: str
    page: str | None
    user_note: str | None = None

    @property
    def number(self) -> float:
        if not isinstance(self.value, int | float):
            raise ConstantError(f"{self.key} has no numeric value")
        return float(self.value)

    def as_target(self, formula: str, inputs: dict[str, InputValue] | None = None) -> TargetValue:
        return TargetValue(
            value=None if self.value is None else self.number,
            unit=self.unit,
            formula=formula,
            inputs=inputs or {},
            source=self.source,
            page=self.page,
        )


def _to_constant(entry: Mapping[str, Any]) -> Constant:
    source = entry["source"]
    if isinstance(source, Mapping):
        name, page = str(source["document"]), str(source["page"])
    else:
        name, page = str(source), None
    return Constant(
        key=entry["key"],
        value=entry["value"],
        unit=entry["unit"],
        source=name,
        page=page,
        user_note=entry.get("user_note"),
    )


class Constants:
    def __init__(self, data: Mapping[str, Any]) -> None:
        self._data = data

    def _one(self, matches: list[Mapping[str, Any]], what: str) -> Constant:
        if len(matches) != 1:
            raise ConstantError(f"expected one constant for {what}, found {len(matches)}")
        if matches[0].get("status") == "conflict":
            raise ConstantError(f"{what} is an unresolved source conflict")
        return _to_constant(matches[0])

    def get(
        self,
        key: str,
        *,
        sex: str = "any",
        age_band: str = "adult",
        state: str = "none",
        **qualifiers: str | int,
    ) -> Constant:
        """Return the single ICMR constant for this group. Qualifiers must match exactly."""
        matches = []
        for entry in self._data["constants"]:
            applies = dict(entry["applies_to"])
            group = (
                applies.pop("sex"),
                applies.pop("age_band"),
                applies.pop("physiological_state"),
            )
            if entry["key"] == key and group == (sex, age_band, state) and applies == qualifiers:
                matches.append(entry)
        return self._one(matches, f"{key} sex={sex} age={age_band} state={state} {qualifiers}")

    def default(self, key: str, *, sex: str | None = None) -> Constant:
        matches = [
            e for e in self._data["project_defaults"] if e["key"] == key and e.get("sex") == sex
        ]
        return self._one(matches, f"project default {key} sex={sex}")

    def default_list(self, key: str) -> list[str]:
        value = self.default(key).value
        if not isinstance(value, list):
            raise ConstantError(f"{key} is not a list")
        return [str(item) for item in value]

    def default_text(self, key: str) -> str:
        return str(self.default(key).value)

    def ckd_ranges(self) -> list[tuple[str, Constant]]:
        return [
            (e["group"], self._one([e], f"CKD range {e['group']}"))
            for e in self._data["external_references"]
            if e["key"] == "ckd_protein_per_kg"
        ]
