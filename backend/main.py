"""FastAPI application entry point."""

import logging
import mimetypes
import secrets
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.staticfiles import StaticFiles

from backend.db import DEFAULT_URL, Database
from backend.rag.status import index_problem
from backend.routers import account, auth, chat, health, plan, targets
from backend.routers.errors import invalid_request
from backend.services.answer_guard import load_guard_words, load_mention_index
from backend.services.emergency import load_emergency
from backend.services.model_check import verify_models
from backend.services.rate_limit import RateLimiter
from backend.settings import MODELS_CONFIG_PATH, REPO_ROOT, get_settings

MIN_SECRET_CHARS = 32
# A strict policy: only this site's own scripts and styles. The API docs page needs a CDN.
_CSP = "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"


# Windows can map .js to text/plain, which browsers refuse to run as a module.
mimetypes.add_type("text/javascript", ".js")


class UnsafeConfigError(RuntimeError):
    """A combination of settings the app must not run with."""


def check_session_secret() -> None:
    settings = get_settings()
    secret = settings.jwt_secret_key.get_secret_value()
    if settings.app_env == "production" and len(secret) < MIN_SECRET_CHARS:
        raise UnsafeConfigError(
            f"APP_ENV=production requires JWT_SECRET_KEY of {MIN_SECRET_CHARS} characters or more."
        )


def _session_secret() -> Callable[[], str]:
    """The configured key, or one made for this run (sessions then end when the app restarts)."""
    made = secrets.token_urlsafe(48)

    def secret() -> str:
        return get_settings().jwt_secret_key.get_secret_value() or made

    return secret


def _limits() -> dict[str, RateLimiter]:
    return {
        "chat": RateLimiter(20, 60),
        "plan": RateLimiter(5, 3600),
        "login": RateLimiter(10, 60),  # per place and email
        "login_ip": RateLimiter(30, 60),
        "signup": RateLimiter(20, 3600),
        "food_log": RateLimiter(60, 60),
    }


async def security_headers(request: Request, call_next: Callable) -> Response:
    response: Response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    if not request.url.path.startswith(("/docs", "/redoc")):
        response.headers["Content-Security-Policy"] = _CSP
    if request.url.path.startswith("/api"):
        response.headers["Cache-Control"] = "no-store"  # personal data
    return response


def check_configured_models() -> None:
    verify_models(get_settings().groq_api_key.get_secret_value(), MODELS_CONFIG_PATH)


def check_chat_data() -> None:
    """The chat's code-side safety data must load, or the app does not start."""
    load_emergency()
    load_guard_words()
    load_mention_index()


class _LazyDatabase(Database):
    def __init__(self, url: str | None) -> None:
        super().__init__(url or "")

    def engine(self):
        if not self._url:
            self._url = get_settings().database_url.get_secret_value() or DEFAULT_URL
        return super().engine()


def create_app(
    startup_check: Callable[[], None] = check_configured_models,
    index_check: Callable[[], str | None] | None = None,
    database_url: str | None = None,
) -> FastAPI:
    """Build the app. `startup_check` is replaceable so tests need no network or key.

    `index_check` says whether the search index is usable (None when it is, else a message). When
    it is given, /health reports it and /api/chat refuses to answer while it is not usable; the
    app starts either way. It is off by default so tests do not depend on a built index.

    `database_url` defaults to DATABASE_URL, then data/app.db."""

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        check_session_secret()  # not replaceable, unlike startup_check
        startup_check()
        check_chat_data()  # not replaceable: no chat without its emergency and answer checks
        app.state.database.engine()  # apply migrations before the first request
        if index_check is not None and (problem := index_check()) is not None:
            logging.getLogger(__name__).warning("%s", problem)
        yield
        app.state.database.dispose()

    app = FastAPI(title="AI Dietitian (informational, not medical advice)", lifespan=lifespan)
    # Read from the settings only when first needed, so importing this module reads nothing.
    app.state.database = _LazyDatabase(database_url)
    app.state.jwt_secret = _session_secret()
    app.state.limits = _limits()
    app.middleware("http")(security_headers)
    app.include_router(health.router)
    app.include_router(auth.router)
    app.include_router(account.router)
    app.include_router(targets.router)
    app.include_router(plan.router)
    app.include_router(chat.router)
    app.state.index_check = index_check
    app.add_exception_handler(RequestValidationError, invalid_request)
    # Mounted last, so it never hides an API route.
    app.mount("/", StaticFiles(directory=REPO_ROOT / "frontend", html=True))
    return app


app = create_app(index_check=index_problem)
