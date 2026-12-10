"""Reading and writing a person's data. Every function that touches it takes the user's id and
filters by it; routers do not query the tables themselves."""

import hashlib
import json
from collections.abc import Sequence
from datetime import date
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.models.db import ChatMessage, FoodLog, Plan, Profile, User
from backend.models.plan import MealPlan, PlanRequest

HISTORY_LIMIT = 50
LOG_LIMIT = 100


class EmailTaken(RuntimeError):
    """An account with this email already exists."""


# --- accounts -------------------------------------------------------------------------------------


def create_user(db: Session, email: str, password_hash: str) -> User:
    user = User(email=email, password_hash=password_hash)
    db.add(user)
    try:
        db.commit()
    except IntegrityError as error:
        db.rollback()
        raise EmailTaken from error
    return user


def user_by_email(db: Session, email: str) -> User | None:
    return db.scalar(select(User).where(User.email == email))


def end_sessions(db: Session, user: User) -> None:
    user.token_version += 1
    db.add(user)
    db.commit()


# --- profile and plan -----------------------------------------------------------------------------


def profile_key(request: PlanRequest | None) -> str:
    """The same for the same profile. A plan or answer made for another profile is not shown:
    it may hold a food this person must now avoid."""
    if request is None:
        return ""
    data = request.model_dump(mode="json")
    for field in ("allergens", "fasting"):
        data[field] = sorted(data[field])
    data["profile"]["conditions"] = sorted(data["profile"]["conditions"])
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()


def saved_profile(db: Session, user_id: int) -> PlanRequest | None:
    row = db.get(Profile, user_id)
    return None if row is None else PlanRequest.model_validate(row.data)


PROFILE_CHANGED = (
    "Your saved profile has changed, perhaps on another device. Reload the page and try again."
)


def is_current(db: Session, user_id: int, key: str) -> bool:
    """Whether `key` is that of the saved profile. True when nothing is saved yet."""
    saved = saved_profile(db, user_id)
    return saved is None or profile_key(saved) == key


def save_profile(db: Session, user_id: int, request: PlanRequest) -> None:
    data = request.model_dump(mode="json")
    row = db.get(Profile, user_id)
    if row is None:
        db.add(Profile(user_id=user_id, data=data))
    else:
        row.data = data
    db.commit()


def save_plan(db: Session, user_id: int, request: PlanRequest, plan: MealPlan) -> None:
    db.execute(delete(Plan).where(Plan.user_id == user_id))  # one plan is kept
    db.add(
        Plan(user_id=user_id, profile_key=profile_key(request), data=plan.model_dump(mode="json"))
    )
    db.commit()


def current_plan(db: Session, user_id: int) -> MealPlan | None:
    """The saved plan, only while the saved profile is the one it was made for."""
    request = saved_profile(db, user_id)
    if request is None:
        return None
    row = db.scalar(
        select(Plan)
        .where(Plan.user_id == user_id, Plan.profile_key == profile_key(request))
        .order_by(Plan.id.desc())
    )
    return None if row is None else MealPlan.model_validate(row.data)


# --- chat and food log ----------------------------------------------------------------------------


def add_chat(
    db: Session,
    user_id: int,
    *,
    key: str,
    question: str,
    answer: str,
    kind: str,
    sources: dict[str, Any],
) -> None:
    db.add(
        ChatMessage(
            user_id=user_id,
            profile_key=key,
            question=question,
            answer=answer,
            kind=kind,
            sources=sources,
        )
    )
    db.commit()


def chat_history(db: Session, user_id: int) -> Sequence[ChatMessage]:
    """The latest messages answered for the profile as it is now, oldest first."""
    key = profile_key(saved_profile(db, user_id))
    rows = db.scalars(
        select(ChatMessage)
        .where(ChatMessage.user_id == user_id, ChatMessage.profile_key == key)
        .order_by(ChatMessage.id.desc())
        .limit(HISTORY_LIMIT)
    ).all()
    return rows[::-1]


def add_food(db: Session, user_id: int, logged_on: date, meal: str, text: str) -> FoodLog:
    row = FoodLog(user_id=user_id, logged_on=logged_on, meal=meal, text=text)
    db.add(row)
    db.commit()
    return row


def food_logs(db: Session, user_id: int) -> Sequence[FoodLog]:
    return db.scalars(
        select(FoodLog)
        .where(FoodLog.user_id == user_id)
        .order_by(FoodLog.logged_on.desc(), FoodLog.id.desc())
        .limit(LOG_LIMIT)
    ).all()


def delete_food(db: Session, user_id: int, entry_id: int) -> bool:
    row = db.scalar(select(FoodLog).where(FoodLog.id == entry_id, FoodLog.user_id == user_id))
    if row is None:
        return False
    db.delete(row)
    db.commit()
    return True
