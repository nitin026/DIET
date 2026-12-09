from collections.abc import Callable

from fastapi import APIRouter, Request

router = APIRouter()


@router.get("/health")
def health(request: Request) -> dict[str, str]:
    """ "degraded" (still HTTP 200) while the search index needs rebuilding: /api/chat is off."""
    check: Callable[[], str | None] | None = request.app.state.index_check
    if check is None:
        return {"status": "ok"}
    problem = check()
    if problem is None:
        return {"status": "ok", "search_index": "ok"}
    return {"status": "degraded", "search_index": problem}
