"""Pregnancy and lactation: which table rows apply."""

from typing import Any

from backend.models.profile import HealthProfile
from backend.services.nutrition.constants import Constants

_TRIMESTERS = {1: "1st trimester", 2: "2nd trimester", 3: "3rd trimester"}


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
        return {"period": "0-6 months" if early else "7-12 months"}
    if profile.pregnancy_trimester is None:
        raise ValueError("profile is neither pregnant nor lactating")
    period = _TRIMESTERS[profile.pregnancy_trimester]
    # Energy for trimesters 2 and 3 is a single figure printed for the 10-12 kg range.
    if not protein and profile.pregnancy_trimester > 1:
        return {"period": period, "gestational_weight_gain_kg": "10-12"}
    basis = int(constants.default("pregnancy_weight_gain_basis_kg").number)
    return {"period": period, "gestational_weight_gain_kg": basis}
