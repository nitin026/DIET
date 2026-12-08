"""Output models for the targets engine."""

from pydantic import BaseModel

DISCLAIMER = (
    "Informational estimate, not medical advice. "
    "Consult a doctor or registered dietitian before changing your diet."
)

InputValue = float | int | str | None


class TargetValue(BaseModel):
    value: float | None  # None means the source documents give no value
    unit: str
    formula: str
    inputs: dict[str, InputValue]
    source: str
    page: str | None


class MicronutrientTarget(BaseModel):
    ear: TargetValue
    rda: TargetValue


class BmiResult(BaseModel):
    bmi: TargetValue
    category: str
    cutoffs: dict[str, TargetValue]
    note: str


class CkdProteinRange(BaseModel):
    group: str
    minimum: TargetValue
    maximum: TargetValue


class DailyTargets(BaseModel):
    bmr: TargetValue
    energy: TargetValue
    # The next five are null, and the two dicts empty, when no targets may be given (CKD).
    protein: TargetValue | None
    protein_percent_energy: TargetValue | None  # information only, not a target
    fat: TargetValue | None
    carbohydrate: TargetValue | None
    carbohydrate_aim: str | None  # information only
    fibre: TargetValue | None
    micronutrients: dict[str, MicronutrientTarget]
    upper_limits: dict[str, TargetValue]
    bmi: BmiResult
    plan_allowed: bool
    plan_blocked_reason: str | None
    ckd_protein_information: list[CkdProteinRange]
    ckd_information_note: str | None
    warnings: list[str]
    disclaimer: str = DISCLAIMER
