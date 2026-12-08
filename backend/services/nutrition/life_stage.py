"""Pregnancy and lactation: which table rows apply."""

from typing import Any

from backend.models.profile import HealthProfile
from backend.services.nutrition.constants import Constants


def state_of(profile: HealthProfile) -> str:
    if profile.pregnancy_trimester is not None:
        return "pregnant"
    if profile.lactation_months is not None:
        return "lactating"
    return "none"


def extra_qualifiers(
    profile: HealthProfile, constants: Constants, *, protein: bool = False
) -> dict[str, Any]:
    """Qualifiers selecting the energy or protein addition for this life stage."""
    if profile.lactation_months is not None:
        last_early = constants.default("lactation_early_period_last_month").number
        early = profile.lactation_months <= last_early
        labels = constants.default_list("lactation_period_labels")
        return {"period": labels[0] if early else labels[1]}
    if profile.pregnancy_trimester is None:
        raise ValueError("profile is neither pregnant nor lactating")
    period = constants.default_list("trimester_period_labels")[profile.pregnancy_trimester - 1]
    # Energy for trimesters 2 and 3 is a single figure printed for the 10-12 kg range.
    if not protein and profile.pregnancy_trimester > 1:
        gain = constants.default_text("pregnancy_energy_weight_gain_label")
        return {"period": period, "gestational_weight_gain_kg": gain}
    basis = int(constants.default("pregnancy_weight_gain_basis_kg").number)
    return {"period": period, "gestational_weight_gain_kg": basis}
