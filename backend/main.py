"""FastAPI application entry point."""

from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError

from backend.routers import health, targets
from backend.routers.errors import invalid_request
from backend.services.model_check import verify_models
from backend.settings import MODELS_CONFIG_PATH, get_settings


def check_configured_models() -> None:
    verify_models(get_settings().groq_api_key.get_secret_value(), MODELS_CONFIG_PATH)


def create_app(startup_check: Callable[[], None] = check_configured_models) -> FastAPI:
    """Build the app. `startup_check` is replaceable so tests need no network or key."""

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        startup_check()
        yield

    app = FastAPI(title="AI Dietitian (informational, not medical advice)", lifespan=lifespan)
    app.include_router(health.router)
    app.include_router(targets.router)
    app.add_exception_handler(RequestValidationError, invalid_request)
    return app


app = create_app()
