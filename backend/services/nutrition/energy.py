"""BMR and energy: BMR x PAL, then pregnancy or lactation, then one goal adjustment."""

from backend.models.profile import Condition, Goal, HealthProfile
from backend.models.targets import InputValue, TargetValue
from backend.services.nutrition.constants import PROJECT_DEFAULT, Constants
from backend.services.nutrition.life_stage import extra_qualifiers, state_of


def age_band(age: int, constants: Constants) -> str:
    youngest = constants.default("minimum_age").number
    oldest = constants.default("maximum_age").number
    if not youngest <= age <= oldest:
        raise ValueError(f"only ages {youngest:g}-{oldest:g} are supported")
    return "18-29" if age < constants.default("bmr_older_band_from_age").number else "30-59"


def basal_metabolic_rate(profile: HealthProfile, constants: Constants) -> TargetValue:
    band = age_band(profile.age, constants)
    equation = constants.get("bmr_equation", sex=profile.sex, age_band=band)
    reduction = constants.get("bmr_reduction", sex=profile.sex)
    slope = float(equation.value["slope_per_kg"])
    intercept = float(equation.value["intercept"])
    bmr = (slope * profile.weight_kg + intercept) * (1 - reduction.number / 100)
    return TargetValue(
        value=bmr,
        unit="kcal/day",
        formula=(
            f"({slope:g} x weight_kg + {intercept:g}) x (1 - {reduction.number:g}/100), "
            f"FAO/WHO/UNU equation for age {band}"
        ),
        inputs={"weight_kg": profile.weight_kg, "age": profile.age, "sex": profile.sex},
        source=equation.source,
        page=equation.page,
    )


def energy_target(
    profile: HealthProfile, bmr: float, bmr_page: str | None, bmi: float, constants: Constants
) -> tuple[TargetValue, list[str]]:
    """Return the energy target and any warnings about adjustments made or not applied."""
    warnings: list[str] = []
    pal = constants.get("pal", activity=profile.activity)
    energy = bmr * pal.number
    steps = [f"BMR x PAL {pal.number:g}"]
    pages = [str(bmr_page), str(pal.page)]
    inputs: dict[str, InputValue] = {"bmr": bmr, "pal": pal.number}
    source = pal.source

    state = state_of(profile)
    if state != "none":
        extra = constants.get(
            "energy_extra", sex=profile.sex, state=state, **extra_qualifiers(profile, constants)
        )
        energy += extra.number
        steps.append(f"+ {extra.number:g} ({state})")
        pages.append(str(extra.page))
        inputs["life_stage_addition"] = extra.number

    adjustment, reason = _goal_adjustment(profile, energy, bmi, constants)
    if reason:
        warnings.append(reason)
    if adjustment:
        energy += adjustment
        sign = "+" if adjustment > 0 else "-"
        steps.append(f"{sign} {abs(adjustment):g} (goal: {profile.goal})")
        inputs["goal_adjustment"] = adjustment
        source = f"{source} + {PROJECT_DEFAULT}"

    floor = constants.default("energy_floor", sex=profile.sex)
    if energy < floor.number:
        message = f"Energy raised to the minimum of {floor.number:g} kcal/day."
        if adjustment < 0:
            message += " The full weight-loss deficit was not applied."
        warnings.append(message)
        inputs["energy_before_floor"] = energy
        inputs["floor"] = floor.number
        energy = floor.number
        steps.append(f"raised to floor {floor.number:g}")
        source = PROJECT_DEFAULT

    target = TargetValue(
        value=energy,
        unit="kcal/day",
        formula=", ".join(steps),
        inputs=inputs,
        source=source,
        page=None if source == PROJECT_DEFAULT else ", ".join(dict.fromkeys(pages)),
    )
    return target, warnings


def _goal_adjustment(
    profile: HealthProfile, energy: float, bmi: float, constants: Constants
) -> tuple[float, str | None]:
    if profile.goal is Goal.MAINTAIN:
        return 0.0, None
    if Condition.CKD in profile.conditions:
        return 0.0, f"Goal `{profile.goal}` not applied with kidney disease."
    if state_of(profile) != "none":
        return 0.0, (
            f"Goal `{profile.goal}` not applied during pregnancy or lactation. "
            "Weight changes at this stage need medical supervision."
        )
    if profile.goal is Goal.GAIN:
        return constants.default("energy_surplus_gain_kcal").number, None
    if bmi < constants.get("bmi_cutoff_underweight").number:
        return 0.0, "Weight-loss goal not applied because BMI is in the underweight range."
    cap_kcal = constants.default("energy_deficit_max_kcal").number
    cap_share = constants.default("energy_deficit_max_percent").number / 100
    return -min(cap_kcal, cap_share * energy), None
