"""The eval harness, the embedding cache, and the questions file itself."""

from pathlib import Path

import pytest

from backend.models.rag import Citation, SearchHit
from backend.rag.index import embed_cached
from evals.rag_eval import (
    Question,
    evaluate,
    evidence_problems,
    is_hit,
    load_questions,
)
from tests.rag_helpers import FakeEmbedder

MODELS = {"embedder": "fake", "reranker": "fake"}


def hit(doc: str, page: int, last: int | None = None, other: tuple[int, ...] = ()) -> SearchHit:
    citation = Citation(
        doc=doc, pdf_page=page, last_pdf_page=last or page, printed_page=None, heading=None,
        other_pdf_pages=other,
    )  # fmt: skip
    return SearchHit(
        text="t", kind="text", citation=citation, score=1.0, dense_rank=1, bm25_rank=None
    )


def question(split: str = "tune", pages: tuple[int, ...] = (10,)) -> Question:
    return Question("q", "text?", "DGI 2024", pages, "x", split)


# --- hits --------------------------------------------------------------------------------------


def test_a_hit_needs_the_right_document_and_a_covered_page():
    q = question(pages=(10,))
    assert is_hit(q, hit("DGI 2024", 10))
    assert is_hit(q, hit("DGI 2024", 9, last=11))
    assert not is_hit(q, hit("DGI 2024", 11))
    assert not is_hit(q, hit("ICMR-NIN RDA 2020", 10))


def test_a_repeated_table_counts_on_any_of_its_pages():
    assert is_hit(question(pages=(42,)), hit("DGI 2024", 24, other=(42, 90)))


class Canned:
    """Returns the same hits for every question."""

    def __init__(self, hits: list[SearchHit]) -> None:
        self.hits = hits

    def search(self, query: str, top: int = 5) -> list[SearchHit]:
        return self.hits[:top]


def test_scores_are_reported_per_split_and_overall():
    questions = [question("tune"), question("tune", (99,)), question("holdout")]
    reports = evaluate(Canned([hit("DGI 2024", 10)]), questions)
    assert (reports["tune"].hits, reports["tune"].total) == (1, 2)
    assert (reports["holdout"].hits, reports["holdout"].total) == (1, 1)
    assert reports["all"].recall == pytest.approx(2 / 3)
    assert [q.pdf_pages for q, _ in reports["all"].misses] == [(99,)]


def test_only_the_top_five_count():
    hits = [hit("DGI 2024", p) for p in (1, 2, 3, 4, 5, 10)]
    assert evaluate(Canned(hits), [question()])["all"].hits == 0


# --- the embedding cache -----------------------------------------------------------------------


class Counting(FakeEmbedder):
    def __init__(self) -> None:
        self.seen: list[str] = []

    def embed_passages(self, texts: list[str]):
        self.seen += texts
        return super().embed_passages(texts)


def test_the_cache_embeds_only_new_text(tmp_path: Path):
    first = Counting()
    a = embed_cached(first, ["salt intake", "iron intake"], MODELS, tmp_path)
    second = Counting()
    b = embed_cached(second, ["iron intake", "fibre intake", "salt intake"], MODELS, tmp_path)
    assert second.seen == ["fibre intake"]
    assert (b[0] == a[1]).all() and (b[2] == a[0]).all() and b.shape == (3, FakeEmbedder.dim)


def test_the_cache_is_per_model_and_optional(tmp_path: Path):
    embed_cached(Counting(), ["salt"], MODELS, tmp_path)
    other = Counting()
    embed_cached(other, ["salt"], {**MODELS, "embedder": "other"}, tmp_path)
    assert other.seen == ["salt"]
    none = Counting()
    embed_cached(none, ["salt", "salt"], MODELS, None)
    assert none.seen == ["salt", "salt"]


# --- the questions file ------------------------------------------------------------------------


def test_ten_holdout_questions_and_only_indexed_documents():
    questions = load_questions()
    assert sum(q.split == "holdout" for q in questions) == 10
    assert {q.split for q in questions} <= {"tune", "holdout"}
    assert len({q.id for q in questions}) == len(questions)
    assert {q.doc for q in questions} <= {"DGI 2024", "ICMR-NIN RDA 2020"}  # no IFCT: see rag_docs


def test_every_question_page_has_its_evidence_phrase_in_the_pdf():
    assert evidence_problems(load_questions()) == []
