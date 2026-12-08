"""BMI with Asian-Indian cut-offs."""

from backend.models.profile import HealthProfile
from backend.models.targets import BmiResult, TargetValue
from backend.services.nutrition.constants import Constants


def bmi_value(profile: HealthProfile) -> float:
    """BMI used by every rule. Only floating-point noise is removed, so exact cut-offs hold."""
    return round(profile.weight_kg / (profile.height_cm / 100) ** 2, 9)


def shown_bmi(profile: HealthProfile, constants: Constants) -> float:
    return round(bmi_value(profile), int(constants.default("bmi_decimals").number))


def assess_bmi(profile: HealthProfile, constants: Constants) -> BmiResult:
    under = constants.get("bmi_cutoff_underweight")
    over = constants.get("bmi_cutoff_overweight")
    obese = constants.get("bmi_cutoff_obesity")
    formula = constants.get("bmi_formula")
    bmi = bmi_value(profile)

    if bmi < under.number:
        category = "underweight"
    elif bmi < over.number:
        category = "normal"
    elif bmi <= obese.number:
        category = "overweight"
    else:
        category = "obese"

    note = (
        f"Asian cut-offs from {over.source}: overweight from {over.number:g} to "
        f"{obese.number:g} (page {over.page}), obese above {obese.number:g} (page {obese.page})."
    )
    if profile.pregnancy_trimester is not None:
        note += " Calculated from pre-pregnancy weight."

    return BmiResult(
        bmi=TargetValue(
            value=shown_bmi(profile, constants),
            unit=formula.unit,
            formula=str(formula.value),
            inputs={"weight_kg": profile.weight_kg, "height_cm": profile.height_cm},
            source=formula.source,
            page=formula.page,
        ),
        category=category,
        cutoffs={
            "underweight_below": under.as_target("BMI below this is underweight"),
            "overweight_from": over.as_target("BMI from this is overweight"),
            "obese_above": obese.as_target("BMI above this is obese"),
        },
        note=note,
    )
