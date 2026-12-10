"""What routes depend on: the database, the signed-in user and the rate limits."""

from collections.abc import Iterator
from typing import Annotated

from fastapi import Depends, HTTPException, Request
from sqlalchemy.orm import Session

from backend.models.db import User
from backend.services.auth import read_token
from backend.services.rate_limit import RateLimiter

COOKIE = "session"
SIGN_IN = "Please sign in."
ACCOUNT_HEADER = "X-Account"


def get_db(request: Request) -> Iterator[Session]:
    with request.app.state.database.session() as session:
        yield session


Db = Annotated[Session, Depends(get_db)]


def optional_user(request: Request, db: Db) -> User | None:
    token = request.cookies.get(COOKIE)
    if not token:
        return None
    claims = read_token(token, request.app.state.jwt_secret())
    if claims is None:
        return None
    user_id, version = claims
    user = db.get(User, user_id)
    if user is None or user.token_version != version:
        return None
    # The page says whose data it is showing. Another tab may have signed someone else in: that
    # page must not read or write the new person's account.
    if request.headers.get(ACCOUNT_HEADER, str(user.id)) != str(user.id):
        return None
    return user


def current_user(user: Annotated[User | None, Depends(optional_user)]) -> User:
    if user is None:
        raise HTTPException(status_code=401, detail=SIGN_IN)
    return user


CurrentUser = Annotated[User, Depends(current_user)]


def wait_words(seconds: int) -> str:
    if seconds < 90:
        return f"{seconds} seconds"
    return f"{(seconds + 59) // 60} minutes"


def limit(request: Request, name: str, key: object, message: str) -> None:
    """Count one request against the app's `name` limit; 429 with `message` when over it."""
    limiter: RateLimiter = request.app.state.limits[name]
    if seconds := limiter.hit(key):
        raise HTTPException(
            status_code=429,
            detail=f"{message} Please try again in {wait_words(seconds)}.",
            headers={"Retry-After": str(seconds)},
        )
