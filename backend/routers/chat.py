"""POST /api/chat: server-sent events. The question is health data: do not log it.

When the person has a saved profile it is used, whatever the request says: their allergies and
fasts are added to any sent, and the plan is the saved one."""

import logging
from collections.abc import AsyncIterator, Callable, Sequence
from functools import lru_cache
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from backend import store
from backend.agents.chat import (
    ChatEvent,
    ChatLLM,
    GroqChat,
    SearchFn,
    chat_events,
    emergency_events,
    sse,
)
from backend.models.chat import ChatRequest
from backend.models.rag import SearchHit
from backend.rag.index import RagIndexError
from backend.rag.status import INDEX_NEEDS_REBUILD, current_searcher
from backend.routers.deps import CurrentUser, Db, limit
from backend.services.emergency import check_emergency
from backend.settings import get_settings

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api")

_SSE_HEADERS = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}


@lru_cache
def _groq_chat(api_key: str) -> GroqChat:
    return GroqChat(api_key)


def get_chat_llm() -> ChatLLM:
    """Replaceable in tests with `app.dependency_overrides`."""
    return _groq_chat(get_settings().groq_api_key.get_secret_value())


def get_search() -> SearchFn:
    """The guideline search. Replaceable in tests. Loads the index when first used."""

    def search(query: str, top: int) -> Sequence[SearchHit]:
        return current_searcher().search(query, top)

    return search


def get_index_problem(request: Request) -> Callable[[], str | None]:
    """How to ask whether the search index is usable; set up in create_app."""
    check: Callable[[], str | None] | None = request.app.state.index_check
    return check or (lambda: None)


def _with_saved_profile(request: ChatRequest, db: Session, user_id: int) -> tuple[ChatRequest, str]:
    """The request as it is answered, and the key of the saved profile ("" if there is none)."""
    saved = store.saved_profile(db, user_id)
    if saved is None:
        return request, ""
    merged = request.model_copy(
        update={
            "profile": saved.profile,
            "diet": saved.diet,
            "allergens": saved.allergens | request.allergens,
            "fasting": saved.fasting | request.fasting,
            "plan": store.current_plan(db, user_id),
        }
    )
    return merged, store.profile_key(saved)


def _stream(
    events: AsyncIterator[ChatEvent], keep: Callable[[str, str, dict[str, str]], None]
) -> StreamingResponse:
    """Send the events, then `keep` what was shown: also when the person leaves halfway."""

    async def body() -> AsyncIterator[str]:
        answer: list[str] = []
        kind = "answer"
        sources: dict[str, str] = {}
        try:
            async for event in events:
                if event.event == "token":
                    answer.append(str(event.data["text"]))
                    kind = str(event.data.get("kind", kind))
                elif event.event == "done":
                    kind = str(event.data["kind"])
                    sources = event.data.get("sources", {})  # type: ignore[assignment]
                yield sse(event)
        finally:
            if answer:
                keep("".join(answer), kind, sources)

    return StreamingResponse(body(), media_type="text/event-stream", headers=_SSE_HEADERS)


@router.post("/chat")
def chat(
    request: ChatRequest,
    http: Request,
    user: CurrentUser,
    db: Db,
    llm: Annotated[ChatLLM, Depends(get_chat_llm)],
    search: Annotated[SearchFn, Depends(get_search)],
    index_problem: Annotated[Callable[[], str | None], Depends(get_index_problem)],
) -> StreamingResponse:
    request, key = _with_saved_profile(request, db, user.id)
    database, user_id, question = http.app.state.database, user.id, request.message
    db.close()  # no database connection is held while the answer streams

    def keep(answer: str, kind: str, sources: dict[str, str]) -> None:
        with database.session() as session:
            store.add_chat(
                session,
                user_id,
                key=key,
                question=question,
                answer=answer,
                kind=kind,
                sources=sources,
            )

    # An emergency gets its reply first: no limit, no model and no index may stand in its way.
    emergency = check_emergency(request.message)
    if emergency is not None:
        return _stream(emergency_events(emergency), keep)
    if index_problem() is not None:
        raise HTTPException(status_code=503, detail=INDEX_NEEDS_REBUILD)
    limit(http, "chat", user.id, "You can ask 20 questions a minute.")
    return _stream(chat_events(request, llm=llm, search=search), keep)


__all__ = ["RagIndexError", "get_chat_llm", "get_index_problem", "get_search", "router"]
