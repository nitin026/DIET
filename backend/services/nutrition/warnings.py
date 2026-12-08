"""Cases where the numbers may not fit the person. Warnings never change a number."""

from backend.models.profile import Condition, Goal, HealthProfile, Sex
from backend.services.nutrition.constants import Constants
from backend.services.nutrition.life_stage import state_of

_CONDITION_NAMES = {
    Condition.T2DM: "type 2 diabetes",
    Condition.HYPERTENSION: "hypertension",
    Condition.PCOS: "PCOS",
    Condition.ANAEMIA: "anaemia",
}


def ckd_warnings(profile: HealthProfile, advice: str) -> list[str]:
    """Kept separate so the caller can put it above every other warning."""
    if Condition.CKD not in profile.conditions:
        return []
    return [f"CKD: only energy and BMI are shown. {advice}"]


def referrals(bmi: float, energy: float, constants: Constants) -> tuple[list[str], list[str]]:
    """Return (warnings, reasons that block a generated plan)."""
    warnings: list[str] = []
    blocks: list[str] = []
    underweight = constants.get("bmi_cutoff_underweight").number
    severe = constants.default("plan_block_bmi_below").number
    high = constants.default("plan_block_bmi_from").number
    energy_limit = constants.default("plan_block_energy_above_kcal").number
    if bmi < severe:
        blocks.append(
            f"BMI is below {severe:g}: no diet plan is generated. Please see a doctor or dietitian."
        )
    elif bmi < underweight:
        warnings.append(f"BMI is below {underweight:g}. Please see a doctor or dietitian.")
    if bmi >= high:
        blocks.append(
            f"BMI is {high:g} or more: no diet plan is generated. "
            "Please see a registered dietitian."
        )
    if energy > energy_limit:
        blocks.append(
            f"Estimated energy is above {energy_limit:g} kcal/day: no diet plan is generated. "
            "Please see a registered dietitian."
        )
    return warnings + blocks, blocks


def profile_warnings(
    profile: HealthProfile, bmi: float, fibre_g: float | None, constants: Constants
) -> list[str]:
    warnings = [
        f"Targets are not adjusted for {_CONDITION_NAMES[c]}. Follow your doctor's advice."
        for c in profile.conditions
        if c in _CONDITION_NAMES
    ]
    if profile.age == constants.default("adolescent_table_warning_age").number:
        ages = constants.default_text("adolescent_table_age_range")
        warnings.append(f"Adult values are used; ICMR nutrient tables class {ages} as adolescents.")
    state = state_of(profile)
    if state == "pregnant":
        warnings += _pregnancy(profile, bmi, constants)
    elif state == "lactating":
        month = constants.default("lactation_early_period_last_month").number
        message = (
            f"The lactation energy addition assumes exclusive breastfeeding up to {month:g} months "
            "and partial breastfeeding after that."
        )
        if fibre_g is not None:  # None means nutrient targets are withheld
            message += f" Several nutrient values are stated for 0-{month:g} months."
        warnings.append(message)
    else:
        warnings += _goal(profile, bmi, constants)
        if profile.sex is Sex.FEMALE and fibre_g is not None:
            calcium = constants.get("calcium_rda", sex="female", state="post-menopausal")
            warnings.append(
                "Values assume you have not reached menopause. After menopause the calcium RDA "
                f"is {calcium.number:g} {calcium.unit} and iron needs may differ."
            )
        usual = constants.get("fibre_ai", sex=profile.sex, activity=profile.activity)
        if fibre_g is not None and fibre_g < usual.number:
            warnings.append(
                f"The fibre target is scaled to energy and is below the {usual.number:g} g/day "
                f"Adequate Intake for your sex and activity ({usual.source}, page {usual.page})."
            )
    if (
        state != "none"
        and fibre_g is not None
        and profile.diet_type in constants.default_list("protein_quality_warning_diet_types")
    ):
        warnings.append(
            "The pregnancy or lactation protein addition assumes good-quality protein. "
            "Combine pulses with cereals at each meal."
        )
    return warnings + _waist(profile, constants)


def _pregnancy(profile: HealthProfile, bmi: float, constants: Constants) -> list[str]:
    warnings = ["Pregnancy needs antenatal care; treat these numbers as a rough guide only."]
    minimum_age = constants.get("pregnancy_minimum_age", sex="female", state="pregnant")
    if profile.age < minimum_age.number:
        warnings.append(
            f"{minimum_age.source} advises being at least {minimum_age.number:g} for pregnancy. "
            "Please see a doctor."
        )
    if bmi < constants.get("bmi_cutoff_underweight").number:
        extra = constants.get("energy_extra_undernourished", sex="female", state="pregnant")
        warnings.append(
            f"BMI is in the underweight range. {extra.source} recommends a further "
            f"{extra.number:g} kcal/day for undernourished women in trimesters "
            f"{constants.default_text('undernourished_extra_trimesters')}; "
            "it is not included here. "
            "Weight gain should be monitored."
        )
    elif bmi >= constants.get("bmi_cutoff_overweight").number:
        low = constants.get(
            "pregnancy_weight_gain_overweight_minimum", sex="female", state="pregnant"
        )
        high = constants.get(
            "pregnancy_weight_gain_overweight_maximum", sex="female", state="pregnant"
        )
        warnings.append(
            f"{low.source} advises gaining not more than {low.number:g}-{high.number:g} kg "
            "at this BMI. "
            "The additions used here assume a larger gain and may be too high."
        )
    return warnings


def _goal(profile: HealthProfile, bmi: float, constants: Constants) -> list[str]:
    under = constants.get("bmi_cutoff_underweight").number
    over = constants.get("bmi_cutoff_overweight").number
    if profile.goal is Goal.LOSE and under <= bmi < over:
        return ["BMI is already in the normal range; weight loss may not be needed."]
    if profile.goal is Goal.GAIN and bmi >= over:
        return ["BMI is already above the normal range; weight gain is not advisable."]
    return []


def _waist(profile: HealthProfile, constants: Constants) -> list[str]:
    if profile.waist_cm is None or state_of(profile) == "pregnant":
        return []
    cutoff = constants.get("waist_cutoff", sex=profile.sex)
    if profile.waist_cm <= cutoff.number:
        return []
    return [
        f"Waist above {cutoff.number:g} cm is linked to higher risk of chronic disease "
        f"({cutoff.source}, page {cutoff.page})."
    ]
