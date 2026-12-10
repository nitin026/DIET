"""Passwords (argon2) and session tokens (signed JWT). Pure code; nothing here logs."""

from datetime import UTC, datetime, timedelta

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

SESSION_LIFETIME = timedelta(days=7)
_ALGORITHM = "HS256"
_HASHER = PasswordHasher()
# Checked when the email is unknown, so that answer takes as long as a wrong password.
_NO_SUCH_USER = _HASHER.hash("no account has this password")


def hash_password(password: str) -> str:
    return _HASHER.hash(password)


def verify_password(password: str, password_hash: str | None) -> bool:
    try:
        _HASHER.verify(password_hash or _NO_SUCH_USER, password)
    except (VerificationError, InvalidHashError):
        return False
    return password_hash is not None


def issue_token(user_id: int, version: int, secret: str, now: datetime | None = None) -> str:
    issued = now or datetime.now(UTC)
    claims = {"sub": str(user_id), "ver": version, "iat": issued, "exp": issued + SESSION_LIFETIME}
    return jwt.encode(claims, secret, algorithm=_ALGORITHM)


def read_token(token: str, secret: str) -> tuple[int, int] | None:
    """(user id, token version), or None if the token is not ours, altered or expired."""
    try:
        claims = jwt.decode(
            token,
            secret,
            algorithms=[_ALGORITHM],
            options={"require": ["sub", "ver", "exp"]},
        )
        return int(claims["sub"]), int(claims["ver"])
    except (jwt.InvalidTokenError, ValueError, TypeError):
        return None
