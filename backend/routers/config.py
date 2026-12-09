"""Non-secret settings the frontend needs. Never return a secret from here."""

from fastapi import APIRouter
from pydantic import BaseModel

from backend.settings import get_settings

router = APIRouter(prefix="/api")


class FrontendConfig(BaseModel):
    auth_enabled: bool


@router.get("/config")
def config() -> FrontendConfig:
    return FrontendConfig(auth_enabled=get_settings().auth_enabled)
