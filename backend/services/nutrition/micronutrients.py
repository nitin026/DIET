"""EAR, RDA and upper limits, looked up by sex and life stage."""

from backend.models.profile import HealthProfile
from backend.models.targets import MicronutrientTarget, TargetValue
from backend.services.nutrition.constants import Constants
from backend.services.nutrition.life_stage import state_of

MICRONUTRIENTS = (
    "iron",
    "calcium",
    "zinc",
    "folate",
    "vitamin_b12",
    "vitamin_a",
    "vitamin_c",
    "vitamin_d",
    "magnesium",
)
# The tables print these as an increment on the non-pregnant, non-lactating woman.
_INCREMENT_NUTRIENTS = ("vitamin_b12", "vitamin_c")


def _requirement(
    nutrient: str, kind: str, profile: HealthProfile, constants: Constants
) -> TargetValue:
    state = state_of(profile)
    label = kind.upper()
    if kind == "rda":
        label = "RDA (the individual target)"
    if state != "none" and nutrient in _INCREMENT_NUTRIENTS:
        base = constants.get(f"{nutrient}_{kind}", sex=profile.sex)
        extra = constants.get(f"{nutrient}_extra_{kind}", sex=profile.sex, state=state)
        return TargetValue(
            value=base.number + extra.number,
            unit=base.unit,
            formula=f"{label} {base.number:g} + {extra.number:g} ({state})",
            inputs={"sex": profile.sex, "base": base.number, "addition": extra.number},
            source=extra.source,
            page=extra.page,
        )
    constant = constants.get(f"{nutrient}_{kind}", sex=profile.sex, state=state)
    group = "adult" if state == "none" else state
    formula = f"{label} table value for {profile.sex}, {group}"
    if constant.user_note:
        formula += f". {constant.user_note}"
    return constant.as_target(formula, {"sex": profile.sex, "physiological_state": state})


def micronutrient_targets(
    profile: HealthProfile, constants: Constants
) -> dict[str, MicronutrientTarget]:
    return {
        n: MicronutrientTarget(
            ear=_requirement(n, "ear", profile, constants),
            rda=_requirement(n, "rda", profile, constants),
        )
        for n in MICRONUTRIENTS
    }


def upper_limits(profile: HealthProfile, constants: Constants) -> dict[str, TargetValue]:
    state = state_of(profile)
    limits: dict[str, TargetValue] = {}
    for nutrient in MICRONUTRIENTS:
        constant = constants.get(f"{nutrient}_tul", sex=profile.sex, state=state)
        formula = "Tolerable Upper Limit: do not exceed"
        if constant.value is None:
            formula = "No Tolerable Upper Limit is given"
        if constant.user_note:
            formula += f". {constant.user_note}"
        limits[nutrient] = constant.as_target(formula, {"sex": profile.sex})

    limits["fibre"] = constants.get("fibre_tul").as_target("No Tolerable Upper Limit is given")

    sex = "any" if state == "none" else str(profile.sex)
    protein = constants.get("protein_tul_percent_energy", sex=sex, state=state)
    limits["protein"] = protein.as_target("Protein energy must stay below this share of energy")
    return limits
