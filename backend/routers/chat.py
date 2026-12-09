"""POST /api/chat: server-sent events. The question is health data: do not log it."""

import logging
from collections.abc import AsyncIterator, Callable, Sequence
from functools import lru_cache
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse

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


def _stream(events: AsyncIterator[ChatEvent]) -> StreamingResponse:
    async def body() -> AsyncIterator[str]:
        async for event in events:
            yield sse(event)

    return StreamingResponse(body(), media_type="text/event-stream", headers=_SSE_HEADERS)


@router.post("/chat")
async def chat(
    request: ChatRequest,
    llm: Annotated[ChatLLM, Depends(get_chat_llm)],
    search: Annotated[SearchFn, Depends(get_search)],
    index_problem: Annotated[Callable[[], str | None], Depends(get_index_problem)],
) -> StreamingResponse:
    # An emergency gets its reply first, with no model and no index.
    emergency = check_emergency(request.message)
    if emergency is not None:
        return _stream(emergency_events(emergency))
    if index_problem() is not None:
        raise HTTPException(status_code=503, detail=INDEX_NEEDS_REBUILD)
    return _stream(chat_events(request, llm=llm, search=search))


__all__ = ["RagIndexError", "get_chat_llm", "get_index_problem", "get_search", "router"]
