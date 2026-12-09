"""Whether the search index is usable, and what the app does when it is not."""

import shutil
from pathlib import Path

import pytest

from backend.models.rag import Chunk
from backend.rag.facts import CONSTANTS_PATH
from backend.rag.index import RagIndexError, build_index, rag_models
from backend.rag.status import INDEX_NEEDS_REBUILD, current_searcher, index_problem
from tests.rag_helpers import FakeEmbedder


@pytest.fixture
def built(tmp_path: Path) -> tuple[Path, Path]:
    constants = tmp_path / "constants.yaml"
    shutil.copy(CONSTANTS_PATH, constants)
    docs = tmp_path / "docs"
    docs.mkdir()
    chunk = Chunk(
        id=0, doc="D", first_page=1, last_page=1, printed_page=None, heading="H", kind="text",
        text="Pulses are a good source of protein.",
    )  # fmt: skip
    out = tmp_path / "index"
    build_index([chunk], FakeEmbedder(), rag_models(), docs, out, constants_path=constants)
    return out, constants


def test_a_fresh_index_is_usable(built):
    out, constants = built
    assert index_problem(out, constants) is None


def test_a_missing_index_needs_rebuilding(tmp_path):
    assert index_problem(tmp_path / "nothing") == INDEX_NEEDS_REBUILD


def test_a_changed_constants_file_makes_the_index_stale(built):
    out, constants = built
    constants.write_text(constants.read_text(encoding="utf-8") + "\n# changed\n", encoding="utf-8")
    assert index_problem(out, constants) == INDEX_NEEDS_REBUILD


def test_an_index_built_with_other_models_is_stale(built):
    out, constants = built
    meta = (out / "meta.json").read_text(encoding="utf-8").replace("reranker", "other")
    (out / "meta.json").write_text(meta, encoding="utf-8")
    assert index_problem(out, constants) == INDEX_NEEDS_REBUILD


def test_a_missing_file_or_broken_meta_is_stale(built):
    out, constants = built
    (out / "faiss.index").unlink()
    assert index_problem(out, constants) == INDEX_NEEDS_REBUILD
    (out / "meta.json").write_text("{not json", encoding="utf-8")
    assert index_problem(out, constants) == INDEX_NEEDS_REBUILD


def test_asking_for_a_searcher_without_an_index_gives_the_clear_message(tmp_path):
    with pytest.raises(RagIndexError, match="make index"):
        current_searcher(tmp_path / "nothing")
