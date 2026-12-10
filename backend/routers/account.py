"""The signed-in person's saved profile and food log. The profile is health data: do not log it."""

from collections.abc import Sequence
from datetime import date, datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Header, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator

from backend import store
from backend.models.plan import PlanRequest
from backend.routers.deps import CurrentUser, Db, limit

router = APIRouter(prefix="/api")

Meal = Literal["breakfast", "lunch", "snack", "dinner", "other"]


class FoodEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")

    logged_on: date
    meal: Meal
    text: str = Field(min_length=1, max_length=200)

    @field_validator("text")
    @classmethod
    def not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("write what you ate")
        return value.strip()


class SavedFood(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    logged_on: date
    meal: Meal
    text: str


class ChatRecord(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    question: str
    answer: str
    kind: str
    sources: dict[str, str]
    created_at: datetime


@router.get("/profile")
def read_profile(response: Response, user: CurrentUser, db: Db) -> PlanRequest:
    saved = store.saved_profile(db, user.id)
    if saved is None:
        raise HTTPException(404, "No profile has been saved yet.")
    response.headers["ETag"] = store.profile_key(saved)
    return saved


@router.put("/profile")
def write_profile(
    body: PlanRequest,
    response: Response,
    user: CurrentUser,
    db: Db,
    if_match: Annotated[str, Header()] = "",
) -> PlanRequest:
    # An edit of an old copy would undo what was saved since, an allergy for instance.
    if not store.is_current(db, user.id, if_match):
        raise HTTPException(409, store.PROFILE_CHANGED)
    store.save_profile(db, user.id, body)
    response.headers["ETag"] = store.profile_key(body)
    return body


@router.get("/chat/history")
def history(user: CurrentUser, db: Db) -> Sequence[ChatRecord]:
    return [ChatRecord.model_validate(row) for row in store.chat_history(db, user.id)]


@router.get("/food-log")
def read_log(user: CurrentUser, db: Db) -> Sequence[SavedFood]:
    return [SavedFood.model_validate(row) for row in store.food_logs(db, user.id)]


@router.post("/food-log", status_code=201)
def add_to_log(body: FoodEntry, request: Request, user: CurrentUser, db: Db) -> SavedFood:
    limit(request, "food_log", user.id, "That is a lot of entries at once.")
    row = store.add_food(db, user.id, body.logged_on, body.meal, body.text)
    return SavedFood.model_validate(row)


@router.delete("/food-log/{entry_id}", status_code=204)
def remove_from_log(entry_id: int, user: CurrentUser, db: Db) -> Response:
    # Someone else's entry is "not found": it is not even confirmed to exist.
    if not store.delete_food(db, user.id, entry_id):
        raise HTTPException(404, "No such entry.")
    return Response(status_code=204)
