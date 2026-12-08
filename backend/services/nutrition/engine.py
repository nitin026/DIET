"""Assemble DailyTargets. Pure: the caller supplies the loaded constants."""

from backend.models.profile import Condition, HealthProfile
from backend.models.targets import (
    CkdProteinRange,
    DailyTargets,
    MicronutrientTarget,
    TargetValue,
)
from backend.services.nutrition.body import assess_bmi, bmi_value
from backend.services.nutrition.constants import Constant, Constants
from backend.services.nutrition.energy import basal_metabolic_rate, energy_target
from backend.services.nutrition.life_stage import state_of
from backend.services.nutrition.macros import (
    carbohydrate_aim,
    fat_and_carbohydrate,
    fibre_target,
    protein_information,
    protein_share,
    protein_target,
    sodium_information,
)
from backend.services.nutrition.micronutrients import micronutrient_targets, upper_limits
from backend.services.nutrition.warnings import ckd_warnings, profile_warnings, referrals

SPECIALIST_ADVICE = "Please follow your nephrologist's or renal dietitian's advice."
CKD_REASON = (
    "Chronic kidney disease: only energy and BMI are given and no diet plan is generated. "
    f"{SPECIALIST_ADVICE}"
)
CKD_PREGNANCY_ADVICE = (
    "Kidney disease in pregnancy or breastfeeding needs specialist care. "
    "Please follow your nephrologist's and obstetrician's advice."
)
CKD_RANGE_SCOPE = (
    "KDOQI 2020 ranges apply to metabolically stable adults under clinical care. "
    "KDOQI is not one of this project's ICMR sources."
)


def _ckd_ranges(profile: HealthProfile, constants: Constants) -> list[CkdProteinRange]:
    """KDOQI groups for information; none in pregnancy or lactation."""
    if state_of(profile) != "none":
        return []
    rows = constants.ckd_ranges()
    wanted = ", with diabetes" if Condition.T2DM in profile.conditions else ", without diabetes"
    rows = [(group, c) for group, c in rows if group.endswith(wanted)]
    return [_ckd_range(group, c) for group, c in rows]


def _ckd_range(group: str, constant: Constant) -> CkdProteinRange:
    def bound(which: str) -> TargetValue:
        return TargetValue(
            value=float(constant.value[which]),
            unit=constant.unit,
            formula=f"KDOQI 2020 {which}, information only: {group}",
            inputs={},
            source=constant.source,
            page=constant.page,
        )

    return CkdProteinRange(group=group, minimum=bound("minimum"), maximum=bound("maximum"))


def _rounded(target: TargetValue, constants: Constants) -> TargetValue:
    if target.value is None:
        return target
    decimals = int(constants.default("output_decimals").number)
    return target.model_copy(update={"value": round(target.value, decimals)})


def compute_targets(profile: HealthProfile, constants: Constants) -> DailyTargets:
    bmr = basal_metabolic_rate(profile, constants)
    assert bmr.value is not None
    bmi = bmi_value(profile)
    energy, energy_warnings = energy_target(profile, bmr.value, bmr.page, bmi, constants)
    assert energy.value is not None
    has_ckd = Condition.CKD in profile.conditions
    state = state_of(profile)
    if state == "none":
        advice, reason = SPECIALIST_ADVICE, CKD_REASON
    else:
        advice = reason = CKD_PREGNANCY_ADVICE
    ranges = _ckd_ranges(profile, constants) if has_ckd else []

    protein = share = fat = carbohydrate = fibre = None
    protein_line = None
    micronutrients: dict[str, MicronutrientTarget] = {}
    limits: dict[str, TargetValue] = {}
    macro_warnings: list[str] = []
    if not has_ckd:
        protein = protein_target(profile, constants)
        assert protein.value is not None
        exact_share = protein_share(energy.value, protein.value, constants)
        protein_line = protein_information(exact_share, constants, state)
        share = _rounded(exact_share, constants)
        fat, carbohydrate, macro_warnings = fat_and_carbohydrate(
            energy.value, protein.value, constants, state
        )
        fibre = fibre_target(profile, energy.value, constants)
        micronutrients = micronutrient_targets(profile, constants)
        limits = upper_limits(profile, constants)

    referral_warnings, blocks = referrals(bmi, energy.value, constants)
    if has_ckd:
        blocks = [reason, *blocks]
    hypertension = Condition.HYPERTENSION in profile.conditions and not has_ckd

    return DailyTargets(
        bmr=_rounded(bmr, constants),
        energy=_rounded(energy, constants),
        protein=None if protein is None else _rounded(protein, constants),
        protein_percent_energy=share,
        fat=None if fat is None else _rounded(fat, constants),
        carbohydrate=None if carbohydrate is None else _rounded(carbohydrate, constants),
        carbohydrate_aim=None if has_ckd else carbohydrate_aim(constants),
        protein_information=protein_line,
        sodium_information=sodium_information(constants) if hypertension else None,
        fibre=None if fibre is None else _rounded(fibre, constants),
        micronutrients=micronutrients,
        upper_limits=limits,
        bmi=assess_bmi(profile, constants),
        plan_allowed=not blocks,
        plan_blocked_reason=" ".join(blocks) or None,
        ckd_protein_information=ranges,
        ckd_information_note=CKD_RANGE_SCOPE if ranges else None,
        warnings=[
            *ckd_warnings(profile, advice),
            *referral_warnings,
            *energy_warnings,
            *macro_warnings,
            *profile_warnings(profile, bmi, None if fibre is None else fibre.value, constants),
        ],
    )
