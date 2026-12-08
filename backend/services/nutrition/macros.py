"""Protein, fat, carbohydrate and fibre."""

from backend.models.profile import HealthProfile
from backend.models.targets import InfoLine, InputValue, TargetValue
from backend.services.nutrition.body import shown_bmi
from backend.services.nutrition.constants import PROJECT_DEFAULT, Constants
from backend.services.nutrition.life_stage import extra_qualifiers, state_of


def _protein_weight(
    profile: HealthProfile, constants: Constants
) -> tuple[float, str | None, str | None]:
    """Smaller of actual weight and weight at the obesity cut-off. Continuous at the boundary.

    Returns the weight, and a description and page when the cap applies.
    """
    cutoff = constants.get("bmi_cutoff_obesity")
    capped = cutoff.number * (profile.height_cm / 100) ** 2
    if profile.weight_kg <= capped:
        return profile.weight_kg, None, None
    return (
        capped,
        (
            f"protein_weight_kg = weight at BMI {cutoff.number:g} ({cutoff.source}, page "
            f"{cutoff.page}) for this height, used instead of actual weight (project default)"
        ),
        cutoff.page,
    )


def protein_target(profile: HealthProfile, constants: Constants) -> TargetValue:
    """RDA per kg, or the vegetarian figure, plus any pregnancy or lactation addition."""
    per_kg = constants.get("protein_rda_per_kg", sex=profile.sex)
    label = "RDA"
    if profile.diet_type in constants.default_list("vegetarian_floor_diet_types"):
        per_kg = constants.default("vegetarian_protein_floor_per_kg")
        label = "vegetarian figure"
    weight, capped, cap_page = _protein_weight(profile, constants)
    grams = per_kg.number * weight
    formula = f"{label} {per_kg.number:g} g/kg x protein_weight_kg"
    source, page = per_kg.source, per_kg.page
    if capped:
        formula += f"; {capped}"
        if source != PROJECT_DEFAULT:
            source = f"{PROJECT_DEFAULT} + {source}"
        page = f"{page}, DGI {cap_page}" if page else f"DGI {cap_page}"
    inputs: dict[str, InputValue] = {
        "weight_kg": profile.weight_kg,
        "protein_weight_kg": weight,
        "g_per_kg": per_kg.number,
        "height_cm": profile.height_cm,
        "bmi": shown_bmi(profile, constants),
    }

    state = state_of(profile)
    if state != "none":
        extra = constants.get(
            "protein_extra_rda",
            sex=profile.sex,
            state=state,
            **extra_qualifiers(profile, constants, protein=True),
        )
        grams += extra.number
        formula += f", + {extra.number:g} g ({state}, {extra.source} page {extra.page})"
        inputs["life_stage_addition_g"] = extra.number
        if page is None:
            page = extra.page
        elif page != extra.page:
            page = f"{page}, {extra.page}"
        if extra.source not in source:
            source = f"{source} + {extra.source}"

    return TargetValue(
        value=grams, unit="g/day", formula=formula, inputs=inputs, source=source, page=page
    )


def protein_share(energy: float, protein_g: float, constants: Constants) -> TargetValue:
    """Protein as a share of energy. Information only: it is not a target."""
    per_gram = constants.get("energy_per_gram_protein")
    return TargetValue(
        value=protein_g * per_gram.number / energy * 100,
        unit="percent of energy",
        formula=f"protein_g x {per_gram.number:g} / energy_kcal x 100 (information only)",
        inputs={"protein_g": protein_g, "energy_kcal": energy},
        source=f"calculated; only the kcal/g factor is from {per_gram.source}",
        page=per_gram.page,
    )


def carbohydrate_aim(constants: Constants) -> InfoLine:
    low = constants.get("carbohydrate_dgi_minimum")
    high = constants.get("carbohydrate_dgi_maximum")
    return InfoLine(
        text=(
            f"Aim: {low.number:g}-{high.number:g}% of energy from carbohydrate "
            f"({low.source}, page {low.page}). Information only."
        ),
        values=[low.as_target("Lower end of the aim"), high.as_target("Upper end of the aim")],
    )


def protein_information(
    share: TargetValue, constants: Constants, state: str = "none"
) -> InfoLine | None:
    """A line when protein is above the AMDR share of energy. Not a warning."""
    sex = "any" if state == "none" else "female"
    limit = constants.get("protein_amdr_maximum", sex=sex, state=state)
    assert share.value is not None
    if share.value <= limit.number:
        return None
    return InfoLine(
        text=(
            f"Protein provides {share.value:.1f}% of energy, above the {limit.number:g}% upper "
            f"end of the usual range ({limit.source}, page {limit.page}). Information only."
        ),
        values=[share, limit.as_target("Upper end of the protein range")],
    )


def sodium_information(constants: Constants) -> InfoLine:
    """The hypertension limit, beside the general adult figures. Information only."""
    limit = constants.get("sodium_hypertension_specific")
    general = constants.get("sodium_recommended")
    salt = constants.get("salt_maximum")
    return InfoLine(
        text=(
            f"With high blood pressure: no more than {limit.number:g} mg sodium a day "
            f"({limit.source}, page {limit.page}). For adults generally the figure is "
            f"{general.number:g} mg sodium (page {general.page}), with salt not more than "
            f"{salt.number:g} g a day ({salt.source}, page {salt.page}). Information only; "
            "follow your doctor's advice."
        ),
        values=[
            limit.as_target("Daily sodium should not exceed this with high blood pressure"),
            general.as_target("General adult sodium figure"),
            salt.as_target("General adult salt maximum"),
        ],
    )


def fat_and_carbohydrate(
    energy: float, protein_g: float, constants: Constants, state: str = "none"
) -> tuple[TargetValue, TargetValue, list[str]]:
    """Fat aims at its maximum share and carbohydrate takes the remainder.

    Fat is lowered toward its minimum if carbohydrate would otherwise fall below the DGI
    figure. The three macronutrients always sum to the energy target.
    """
    kcal_protein = constants.get("energy_per_gram_protein").number
    kcal_carb = constants.get("energy_per_gram_carbohydrate").number
    kcal_fat = constants.get("energy_per_gram_fat").number
    fat_low = constants.get("fat_dgi_minimum")
    fat_high = constants.get("fat_dgi_maximum")
    carb_aim_low = constants.get("carbohydrate_dgi_minimum")

    protein_percent = protein_g * kcal_protein / energy * 100
    room_for_fat = 100 - protein_percent - carb_aim_low.number
    fat_percent = min(fat_high.number, max(fat_low.number, room_for_fat))
    fat_g = fat_percent / 100 * energy / kcal_fat
    carb_g = (energy - protein_g * kcal_protein - fat_g * kcal_fat) / kcal_carb
    if carb_g < 0:
        raise ValueError("protein and fat exceed the energy target")
    carb_percent = carb_g * kcal_carb / energy * 100

    warnings = _macro_warnings(carb_percent, carb_g, fat_g, constants, state)
    fat = TargetValue(
        value=fat_g,
        unit="g/day",
        formula=(
            f"{fat_percent:.1f}% of energy / {kcal_fat:g}; aims at {fat_high.number:g}%, lowered "
            f"toward {fat_low.number:g}% only to keep carbohydrate at {carb_aim_low.number:g}%"
        ),
        inputs={
            "energy_kcal": energy,
            "protein_percent": protein_percent,
            "fat_percent": fat_percent,
            "fat_min_g": fat_low.number / 100 * energy / kcal_fat,
            "fat_max_g": fat_high.number / 100 * energy / kcal_fat,
        },
        source=f"{PROJECT_DEFAULT} (aim) within the {fat_high.source} range",
        page=fat_high.page,
    )
    carbohydrate = TargetValue(
        value=carb_g,
        unit="g/day",
        formula=f"(energy - protein x {kcal_protein:g} - fat x {kcal_fat:g}) / {kcal_carb:g}",
        inputs={
            "energy_kcal": energy,
            "protein_g": protein_g,
            "fat_g": fat_g,
            "carbohydrate_percent": carb_percent,
        },
        source=f"remainder; fat share from {fat_high.source}",
        page=fat_high.page,
    )
    return fat, carbohydrate, warnings


def _macro_warnings(
    carb_percent: float, carb_g: float, fat_g: float, constants: Constants, state: str
) -> list[str]:
    sex = "any" if state == "none" else "female"
    low = constants.get("carbohydrate_amdr_minimum", sex=sex, state=state)
    high = constants.get("carbohydrate_amdr_maximum", sex=sex, state=state)
    warnings = []
    # A tiny tolerance so a share exactly on a limit is not reported through rounding error.
    if not low.number - 1e-9 <= carb_percent <= high.number + 1e-9:
        warnings.append(
            f"Macronutrient check: carbohydrate is {carb_percent:.1f}% of energy, outside the "
            f"{low.number:g}-{high.number:g}% range ({low.source}, page {low.page})."
        )
    grams_low = constants.get("carbohydrate_minimum_g_low")
    grams_high = constants.get("carbohydrate_minimum_g_high")
    if carb_g < grams_high.number:
        warnings.append(
            f"Carbohydrate target is below the minimum of {grams_low.number:g}-"
            f"{grams_high.number:g} g/day ({grams_high.source}, page {grams_high.page})."
        )
    fat_floor = constants.get("fat_minimum_g")
    if fat_g < fat_floor.number:
        warnings.append(
            f"Fat target is below the minimum of {fat_floor.number:g} g/day "
            f"({fat_floor.source}, page {fat_floor.page})."
        )
    return warnings


def fibre_target(profile: HealthProfile, energy: float, constants: Constants) -> TargetValue:
    state = state_of(profile)
    sex = "any" if state == "none" else str(profile.sex)
    density = constants.get("fibre_ai_per_1000_kcal", sex=sex, state=state)
    return TargetValue(
        value=density.number * energy / 1000,
        unit="g/day",
        formula=f"{density.number:g} g x energy_kcal / 1000 (Adequate Intake)",
        inputs={"energy_kcal": energy},
        source=density.source,
        page=density.page,
    )
