"""Fakes and builders for the chat tests. No test here touches the network or a model file."""

import json
from collections.abc import AsyncIterator, Callable, Sequence
from typing import Any

from fastapi.testclient import TestClient

from backend.agents.meal_planner import LLMUnavailable
from backend.main import create_app
from backend.models.rag import Citation, SearchHit
from backend.routers.chat import get_chat_llm, get_search
from tests.auth_helpers import sign_in
from tests.targets_helpers import payload

SAFE_VERDICT = "0.0001"
BLOCK_VERDICT = "0.9987"


class FakeChat:
    """Stands in for Groq. `answer` is exactly what the "model" writes; the guard model's verdict
    is `verdict`. Records every call so tests can check what was (not) sent."""

    def __init__(
        self,
        answer: str | Callable[[str], str] = "Dal is a good source of protein.",
        verdict: str = SAFE_VERDICT,
        *,
        screen_down: bool = False,
        chat_down: bool = False,
    ) -> None:
        self.answer = answer
        self.verdict = verdict
        self.screen_down = screen_down
        self.chat_down = chat_down
        self.screened: list[str] = []
        self.prompts: list[tuple[str, str]] = []  # (system, user) for each chat call

    async def screen(self, *, model: str, text: str) -> str:
        self.screened.append(text)
        if self.screen_down:
            raise LLMUnavailable("Groq returned HTTP 429")
        return self.verdict

    async def stream_answer(self, *, model: str, system: str, user: str) -> AsyncIterator[str]:
        self.prompts.append((system, user))
        if self.chat_down:
            raise LLMUnavailable("Groq returned HTTP 503")
        text = self.answer(user) if callable(self.answer) else self.answer
        for i in range(0, len(text), 7):  # arrives in small pieces
            yield text[i : i + 7]

    @property
    def calls(self) -> int:
        return len(self.screened) + len(self.prompts)


def hit(
    text: str,
    *,
    doc: str = "ICMR-NIN RDA 2020",
    page: int = 25,
    kind: str = "text",
    key: str | None = None,
    score: float = 1.0,
) -> SearchHit:
    return SearchHit(
        text=text,
        kind=kind,  # type: ignore[arg-type]
        constant_key=key,
        citation=Citation(
            doc=doc, pdf_page=page, last_pdf_page=page, printed_page=None, heading="H"
        ),
        score=score,
        dense_rank=1,
        bm25_rank=1,
    )


class FakeSearch:
    def __init__(self, hits: Sequence[SearchHit] = ()) -> None:
        self.hits = list(hits)
        self.queries: list[str] = []

    def __call__(self, query: str, top: int) -> list[SearchHit]:
        self.queries.append(query)
        return self.hits[:top]


DEFAULT_HITS = (
    hit("Adults need protein from pulses, milk and eggs. Pulses are a good source.", page=31),
)


def body(message: str, **changes: Any) -> dict[str, Any]:
    profile = changes.pop("profile", None)
    out: dict[str, Any] = {"message": message} | changes
    if profile is not None:
        out["profile"] = payload(**profile)
    return out


def make_client(
    llm: FakeChat | None = None,
    search: FakeSearch | None = None,
    index_check: Callable[[], str | None] | None = None,
) -> TestClient:
    app = create_app(startup_check=lambda: None, index_check=index_check)
    app.dependency_overrides[get_chat_llm] = lambda: llm or FakeChat()
    app.dependency_overrides[get_search] = lambda: search or FakeSearch(DEFAULT_HITS)
    return sign_in(TestClient(app, raise_server_exceptions=False))


def parse_sse(text: str) -> list[tuple[str, dict[str, Any]]]:
    events = []
    for block in text.strip().split("\n\n"):
        lines = block.split("\n")
        name = lines[0].removeprefix("event: ")
        data = json.loads(lines[1].removeprefix("data: "))
        events.append((name, data))
    return events


def answer_text(response_text: str) -> str:
    return "".join(d["text"] for name, d in parse_sse(response_text) if name == "token")


def done_event(response_text: str) -> dict[str, Any]:
    done = [d for name, d in parse_sse(response_text) if name == "done"]
    assert len(done) == 1, "expected exactly one done event"
    return done[0]


def ask(client: TestClient, message: str, **changes: Any) -> tuple[str, dict[str, Any]]:
    """Post a question; return the streamed text and the done event."""
    response = client.post("/api/chat", json=body(message, **changes))
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("text/event-stream")
    return answer_text(response.text), done_event(response.text)
