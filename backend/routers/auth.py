"""Sign up, sign in and sign out. The session is a signed JWT in an httpOnly cookie."""

import re
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator

from backend import store
from backend.models.db import User
from backend.routers.deps import COOKIE, CurrentUser, Db, limit, optional_user
from backend.services.auth import SESSION_LIFETIME, hash_password, issue_token, verify_password
from backend.settings import get_settings

router = APIRouter(prefix="/api/auth")

MIN_PASSWORD = 8
MAX_PASSWORD = 128
_EMAIL = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")
_TOO_MANY = "Too many attempts."


class Credentials(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: str = Field(max_length=254)
    password: str = Field(max_length=MAX_PASSWORD)

    @field_validator("email")
    @classmethod
    def tidy_email(cls, value: str) -> str:
        value = value.strip().lower()
        if not _EMAIL.fullmatch(value):
            raise ValueError("not an email address")
        return value


class SignUp(Credentials):
    password: str = Field(min_length=MIN_PASSWORD, max_length=MAX_PASSWORD)
    consent: Literal[True]  # the person has read what is stored and sent


class Account(BaseModel):
    id: int
    email: str


def _start_session(request: Request, response: Response, user: User) -> Account:
    response.set_cookie(
        COOKIE,
        issue_token(user.id, user.token_version, request.app.state.jwt_secret()),
        max_age=int(SESSION_LIFETIME.total_seconds()),
        httponly=True,
        samesite="lax",
        secure=get_settings().app_env == "production",
        path="/",
    )
    return Account(id=user.id, email=user.email)


def _caller(request: Request) -> str:
    return request.client.host if request.client else ""


@router.post("/signup", status_code=201)
def sign_up(body: SignUp, request: Request, response: Response, db: Db) -> Account:
    limit(request, "signup", _caller(request), _TOO_MANY)
    try:
        user = store.create_user(db, body.email, hash_password(body.password))
    except store.EmailTaken:
        raise HTTPException(409, "An account with this email already exists.") from None
    return _start_session(request, response, user)


@router.post("/login")
def log_in(body: Credentials, request: Request, response: Response, db: Db) -> Account:
    # Both limits slow down password guessing: against one account, and from one place.
    limit(request, "login", (_caller(request), body.email), _TOO_MANY)
    limit(request, "login_ip", _caller(request), _TOO_MANY)
    user = store.user_by_email(db, body.email)
    if not verify_password(body.password, None if user is None else user.password_hash):
        raise HTTPException(401, "Wrong email or password.")
    assert user is not None
    return _start_session(request, response, user)


@router.post("/logout", status_code=204)
def log_out(
    response: Response, db: Db, user: Annotated[User | None, Depends(optional_user)]
) -> None:
    """Ends every session of the account, so a copied cookie stops working too."""
    if user is not None:
        store.end_sessions(db, user)
    response.delete_cookie(COOKIE, path="/")


@router.get("/me")
def me(user: CurrentUser) -> Account:
    return Account(id=user.id, email=user.email)
