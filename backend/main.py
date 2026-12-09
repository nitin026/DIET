"""FastAPI application entry point."""

import logging
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.staticfiles import StaticFiles

from backend.rag.status import index_problem
from backend.routers import chat, config, health, plan, targets
from backend.routers.errors import invalid_request
from backend.services.answer_guard import load_guard_words, load_mention_index
from backend.services.emergency import load_emergency
from backend.services.model_check import verify_models
from backend.settings import MODELS_CONFIG_PATH, REPO_ROOT, get_settings


class UnsafeConfigError(RuntimeError):
    """A combination of settings the app must not run with."""


def check_auth_setting() -> None:
    settings = get_settings()
    if settings.app_env == "production" and not settings.auth_enabled:
        raise UnsafeConfigError("APP_ENV=production requires AUTH_ENABLED=true.")


def check_configured_models() -> None:
    verify_models(get_settings().groq_api_key.get_secret_value(), MODELS_CONFIG_PATH)


def check_chat_data() -> None:
    """The chat's code-side safety data must load, or the app does not start."""
    load_emergency()
    load_guard_words()
    load_mention_index()


def create_app(
    startup_check: Callable[[], None] = check_configured_models,
    index_check: Callable[[], str | None] | None = None,
) -> FastAPI:
    """Build the app. `startup_check` is replaceable so tests need no network or key.

    `index_check` says whether the search index is usable (None when it is, else a message). When
    it is given, /health reports it and /api/chat refuses to answer while it is not usable; the
    app starts either way. It is off by default so tests do not depend on a built index."""

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        check_auth_setting()  # not replaceable, unlike startup_check
        startup_check()
        check_chat_data()  # not replaceable: no chat without its emergency and answer checks
        if index_check is not None and (problem := index_check()) is not None:
            logging.getLogger(__name__).warning("%s", problem)
        yield

    app = FastAPI(title="AI Dietitian (informational, not medical advice)", lifespan=lifespan)
    app.include_router(health.router)
    app.include_router(targets.router)
    app.include_router(config.router)
    app.include_router(plan.router)
    app.include_router(chat.router)
    app.state.index_check = index_check
    app.add_exception_handler(RequestValidationError, invalid_request)
    # Mounted last, so it never hides an API route.
    app.mount("/", StaticFiles(directory=REPO_ROOT / "frontend", html=True))
    return app


app = create_app(index_check=index_problem)
