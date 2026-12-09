"""Index build and load, reciprocal rank fusion, and the search pipeline, with fake models."""

import json
from pathlib import Path

import pytest

from backend.models.rag import Chunk
from backend.rag.index import (
    RagIndexError,
    build_index,
    embed_text,
    load_index,
    table_labels,
    tokens,
)
from backend.rag.search import RESULTS, Searcher, reciprocal_rank_fusion
from tests.rag_helpers import FakeEmbedder, FakeReranker

MODELS = {"embedder": "fake-embedder", "reranker": "fake-reranker"}


def chunk(i: int, text: str, *, kind="text", heading=None, doc="DGI 2024", page=None) -> Chunk:
    page = page or i + 1
    return Chunk(
        id=i, doc=doc, first_page=page, last_page=page, printed_page=str(page - 17),
        heading=heading, kind=kind, text=text,
    )  # fmt: skip


CHUNKS = [
    chunk(0, "Salt intake should be restricted to a maximum of 5 g per day.", heading="Salt"),
    chunk(1, "Iron deficiency causes anaemia in women and adolescent girls.", heading="Iron"),
    chunk(2, "Dietary fibre protects against constipation and heart disease.", heading="Fibre"),
    chunk(3, "Sodium 2000 mg\nPotassium 3500 mg\nCopper 1.7 mg", kind="table", heading="Minerals"),
    chunk(4, "Steaming vegetables keeps vitamin C better than boiling them.", heading="Cooking"),
    chunk(5, "Breastfeeding should start within an hour of birth.", heading="Infants"),
]


@pytest.fixture
def index_dir(tmp_path: Path) -> Path:
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "a.pdf").write_bytes(b"%PDF fake")
    out = tmp_path / "index"
    build_index(CHUNKS, FakeEmbedder(), MODELS, docs, out)
    return out


@pytest.fixture
def searcher(index_dir: Path) -> Searcher:
    return Searcher(load_index(index_dir, MODELS), FakeEmbedder(), FakeReranker())


# --- tokens and text for the models ------------------------------------------------------------


def test_tokens_split_numbers_from_units_and_make_plurals_alike():
    assert tokens("400g of Vegetables") == ["400", "g", "vegetable"]
    assert tokens("5 grams") == tokens("5 g")
    assert tokens("1,500 milligrams") == ["1,500", "mg"]
    assert tokens("kilocalories") == ["kcal"]


def test_question_words_are_dropped():
    assert tokens("How many grams of salt should I eat?") == ["g", "salt"]


def test_table_labels_drop_the_numbers():
    assert table_labels("Cereals (incl. millets) 250 42 ~843\n2 Sodium 2000 mg") == (
        "Cereals (incl. millets) | Sodium mg"
    )


def test_a_table_is_embedded_by_its_labels_and_prose_with_where_it_comes_from():
    assert embed_text(CHUNKS[3]) == "Minerals\nSodium mg | Potassium mg | Copper mg"
    assert embed_text(CHUNKS[0]).startswith("DGI 2024 > Salt\nSalt intake")


# --- reciprocal rank fusion --------------------------------------------------------------------


def test_rrf_scores_are_sums_of_one_over_k_plus_rank():
    fused = dict(reciprocal_rank_fusion([[1, 2, 3], [3, 1]], k=60))
    assert fused[1] == pytest.approx(1 / 61 + 1 / 62)
    assert fused[3] == pytest.approx(1 / 63 + 1 / 61)
    assert fused[2] == pytest.approx(1 / 62)


def test_rrf_puts_items_both_lists_like_first():
    order = [i for i, _ in reciprocal_rank_fusion([[9, 1, 2], [8, 1, 3]])]
    assert order[0] == 1 and set(order) == {1, 2, 3, 8, 9}


def test_rrf_ties_are_broken_by_id_and_empty_input_is_empty():
    assert [i for i, _ in reciprocal_rank_fusion([[5], [4]])] == [4, 5]
    assert reciprocal_rank_fusion([]) == [] and reciprocal_rank_fusion([[], []]) == []


# --- saving and loading ------------------------------------------------------------------------


def test_the_index_round_trips(index_dir: Path):
    loaded = load_index(index_dir, MODELS)
    assert loaded.chunks == CHUNKS
    assert loaded.faiss.ntotal == len(CHUNKS)
    meta = json.loads((index_dir / "meta.json").read_text())
    assert meta["chunks"] == 6 and meta["models"] == MODELS
    assert meta["sources"]["a.pdf"]["sha256"]
    assert {p.name for p in index_dir.iterdir()} == {"chunks.jsonl", "faiss.index", "meta.json"}


def test_an_index_built_with_other_models_is_refused(index_dir: Path):
    with pytest.raises(RagIndexError, match="other models"):
        load_index(index_dir, {"embedder": "other", "reranker": "fake-reranker"})


def test_a_missing_index_says_how_to_build_it(tmp_path: Path):
    with pytest.raises(RagIndexError, match="build_rag_index"):
        load_index(tmp_path / "nothing")


def test_files_that_disagree_are_refused(index_dir: Path):
    lines = (index_dir / "chunks.jsonl").read_text().splitlines()
    (index_dir / "chunks.jsonl").write_text("\n".join(lines[:-1]) + "\n")
    with pytest.raises(RagIndexError, match="do not match"):
        load_index(index_dir, MODELS)


def test_nothing_to_index_is_an_error(tmp_path: Path):
    with pytest.raises(RagIndexError):
        build_index([], FakeEmbedder(), MODELS, tmp_path, tmp_path / "i")


# --- search ------------------------------------------------------------------------------------


def test_search_finds_the_matching_chunk_first_with_its_citation(searcher: Searcher):
    hits = searcher.search("how much salt per day")
    assert hits[0].text.startswith("Salt intake")
    citation = hits[0].citation
    assert (citation.doc, citation.pdf_page, citation.printed_page) == ("DGI 2024", 1, "-16")
    assert citation.heading == "Salt"


def test_a_table_is_found_by_its_labels_and_returned_whole(searcher: Searcher):
    hit = searcher.search("sodium mg")[0]
    assert hit.kind == "table" and hit.text == CHUNKS[3].text


def test_at_most_five_hits_best_first(searcher: Searcher):
    hits = searcher.search("salt iron fibre sodium steaming breastfeeding vegetables women")
    assert len(hits) <= RESULTS == 5
    assert [h.score for h in hits] == sorted((h.score for h in hits), reverse=True)


def test_hits_say_where_each_search_ranked_them(searcher: Searcher):
    hit = searcher.search("salt maximum")[0]
    assert hit.dense_rank is not None and hit.bm25_rank == 1


def test_the_reranker_sees_the_merged_candidates_once(index_dir: Path):
    reranker = FakeReranker()
    Searcher(load_index(index_dir, MODELS), FakeEmbedder(), reranker).search("salt")
    assert len(reranker.calls) == 1 and reranker.calls[0][0] == "salt"
    assert 1 <= reranker.calls[0][1] <= 20  # up to 10 from each search


@pytest.mark.parametrize("query", ["", "   ", "\n"])
def test_blank_query_gives_nothing(searcher: Searcher, query: str):
    assert searcher.search(query) == []


def test_a_query_of_unknown_words_still_returns_by_meaning_not_an_error(searcher: Searcher):
    assert isinstance(searcher.search("zzzzqqq"), list)
