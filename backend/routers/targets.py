from fastapi import APIRouter

from backend.models.profile import HealthProfile
from backend.models.targets import DailyTargets
from backend.routers.deps import CurrentUser
from backend.services.constants_loader import load_constants
from backend.services.nutrition import compute_targets

router = APIRouter(prefix="/api")


@router.post("/targets")
def targets(profile: HealthProfile, _: CurrentUser) -> DailyTargets:
    # The profile is health data: do not log it.
    return compute_targets(profile, load_constants())
