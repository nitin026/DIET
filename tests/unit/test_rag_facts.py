"""Verified-fact chunks made from icmr_constants.yaml, and what keeps them in step with it."""

from pathlib import Path

import pytest
import yaml

from backend.models.rag import Chunk
from backend.rag.facts import (
    CONSTANTS_PATH,
    FactError,
    add_facts,
    fact_chunks,
)
from backend.rag.index import RagIndexError, build_index, load_index
from backend.rag.search import Searcher
from tests.rag_helpers import FakeEmbedder, FakeReranker

REAL = yaml.safe_load(CONSTANTS_PATH.read_text(encoding="utf-8"))
INDEXED = {"ICMR-NIN RDA 2020", "DGI 2024"}
MODELS = {"embedder": "fake", "reranker": "fake"}


def verified(entry: dict) -> bool:
    source = entry.get("source")
    return (
        not entry.get("status")
        and isinstance(source, dict)
        and source.get("document") in INDEXED
        and entry.get("value") is not None
    )


# --- which entries become facts ----------------------------------------------------------------


def test_every_verified_entry_has_a_fact_and_nothing_else_does():
    chunks = fact_chunks()
    expected = [i for i, e in enumerate(REAL["constants"]) if verified(e)]
    assert [c.constant_index for c in chunks] == expected
    assert len(chunks) > 200
    assert all(c.kind == "verified_fact" and c.searchable for c in chunks)


def test_conflicts_not_found_ifct_and_project_defaults_are_left_out():
    chunks = fact_chunks()
    used = {c.constant_index for c in chunks}
    for i, entry in enumerate(REAL["constants"]):
        source = entry.get("source")
        document = source.get("document") if isinstance(source, dict) else source
        if entry.get("status") == "conflict" or document in ("NOT FOUND", "IFCT 2017"):
            assert i not in used, entry["key"]
    assert not any("project" in c.text.lower() for c in chunks)
    texts = " ".join(c.text for c in chunks)
    for default in REAL["project_defaults"]:
        assert str(default) not in {c.constant_key for c in chunks}
        assert "IFCT 2017" not in texts


def test_a_fact_points_back_to_its_constant():
    for c in fact_chunks():
        entry = REAL["constants"][c.constant_index]
        assert entry["key"] == c.constant_key
        assert entry["source"]["pdf_page"] == c.first_page == c.last_page
        assert entry["source"]["document"] == c.doc


def test_a_fact_sentence_names_document_section_nutrient_population_value_unit_and_page():
    entry = next(
        e for e in REAL["constants"]
        if e["key"] == "iron_rda" and e["applies_to"]["sex"] == "female" and verified(e)
    )  # fmt: skip
    chunk = next(c for c in fact_chunks() if REAL["constants"][c.constant_index] is entry)
    source = entry["source"]
    assert chunk.text == (
        f"ICMR-NIN RDA 2020, {source['section']}: the recommended dietary allowance (RDA) of iron "
        f"for adult women is {entry['value']} mg/day (PDF page {source['pdf_page']})."
    )


def test_pages_where_the_same_value_is_repeated_are_kept():
    chunk = next(
        c for c in fact_chunks()
        if REAL["constants"][c.constant_index].get("also_on_pdf_page") is not None
    )  # fmt: skip
    assert chunk.other_pdf_pages == (REAL["constants"][chunk.constant_index]["also_on_pdf_page"],)


# --- rebuilding from a changed constants file --------------------------------------------------


def write_constants(path: Path, value: float = 19, extra: list[dict] | None = None) -> Path:
    entry = {
        "key": "iron_rda", "value": value, "unit": "mg/day",
        "applies_to": {"sex": "male", "age_band": "adult", "physiological_state": "none"},
        "source": {"document": "DGI 2024", "section": "Table X", "page": 1, "pdf_page": 1},
    }  # fmt: skip
    path.write_text(yaml.safe_dump({"constants": [entry, *(extra or [])]}), encoding="utf-8")
    return path


def test_facts_follow_the_constants_file(tmp_path: Path):
    path = write_constants(tmp_path / "c.yaml", value=19)
    assert "is 19 mg/day" in fact_chunks(constants_path=path)[0].text
    write_constants(path, value=21)
    assert "is 21 mg/day" in fact_chunks(constants_path=path)[0].text


def test_a_constant_with_no_name_stops_the_build(tmp_path: Path):
    extra = [{
        "key": "mystery_constant", "value": 1, "unit": "g",
        "applies_to": {}, "source": {"document": "DGI 2024", "section": "S", "pdf_page": 2},
    }]  # fmt: skip
    path = write_constants(tmp_path / "c.yaml", extra=extra)
    with pytest.raises(FactError, match="mystery_constant"):
        fact_chunks(constants_path=path)


def test_a_conflict_is_skipped(tmp_path: Path):
    extra = [{
        "key": "iron_ear", "value": 5, "unit": "mg/day", "status": "conflict",
        "applies_to": {}, "source": {"document": "DGI 2024", "section": "S", "pdf_page": 2},
    }]  # fmt: skip
    path = write_constants(tmp_path / "c.yaml", extra=extra)
    assert [c.constant_key for c in fact_chunks(constants_path=path)] == ["iron_rda"]


def test_add_facts_carries_the_ids_on(tmp_path: Path):
    prose = Chunk(
        id=0, doc="D", first_page=1, last_page=1, printed_page=None, heading=None,
        kind="text", text="Some prose about iron intake.",
    )  # fmt: skip
    path = write_constants(tmp_path / "c.yaml")
    out = add_facts([prose], constants_path=path)
    assert [c.id for c in out] == [0, 1] and out[1].kind == "verified_fact"


def test_an_index_built_before_the_constants_changed_is_refused(tmp_path: Path):
    docs = tmp_path / "docs"
    docs.mkdir()
    constants = write_constants(tmp_path / "c.yaml", value=19)
    chunks = add_facts([], constants_path=constants)
    out = tmp_path / "index"
    build_index(chunks, FakeEmbedder(), MODELS, docs, out, constants_path=constants)
    assert load_index(out, MODELS, constants_path=constants).chunks == chunks
    write_constants(constants, value=21)
    with pytest.raises(RagIndexError, match="make index"):
        load_index(out, MODELS, constants_path=constants)


def test_make_index_rebuilds_the_facts():
    assert "scripts/build_rag_index.py" in Path("Makefile").read_text(encoding="utf-8")
    script = Path("scripts/build_rag_index.py").read_text(encoding="utf-8")
    assert "add_facts(chunks)" in script


# --- ranking -----------------------------------------------------------------------------------


def _chunk(i: int, kind: str, text: str) -> Chunk:
    return Chunk(
        id=i, doc="D", first_page=i + 1, last_page=i + 1, printed_page=None, heading=None,
        kind=kind, text=text,
    )  # type: ignore[arg-type]  # fmt: skip


def test_a_verified_fact_ranks_above_a_raw_table_row(tmp_path: Path):
    chunks = [
        _chunk(0, "row", "iron adult women mg day recommended allowance table row"),
        _chunk(1, "text", "iron adult women mg day recommended allowance prose"),
        _chunk(2, "verified_fact", "iron women"),
        _chunk(3, "text", "unrelated words about vegetables"),
    ]
    docs = tmp_path / "docs"
    docs.mkdir()
    constants = write_constants(tmp_path / "c.yaml")
    build_index(chunks, FakeEmbedder(), MODELS, docs, tmp_path / "i", constants_path=constants)
    searcher = Searcher(
        load_index(tmp_path / "i", MODELS, constants_path=constants), FakeEmbedder(), FakeReranker()
    )
    kinds = [h.kind for h in searcher.search("iron adult women mg day recommended allowance")]
    assert kinds.index("verified_fact") < kinds.index("row")
    # the fact takes the place the row earned; the prose chunk between them stays where it was
    assert kinds[:3] == ["verified_fact", "text", "row"]


def test_a_hit_on_a_fact_carries_its_constant_key(tmp_path: Path):
    docs = tmp_path / "docs"
    docs.mkdir()
    constants = write_constants(tmp_path / "c.yaml")
    chunks = add_facts([], constants_path=constants)
    build_index(chunks, FakeEmbedder(), MODELS, docs, tmp_path / "i", constants_path=constants)
    searcher = Searcher(
        load_index(tmp_path / "i", MODELS, constants_path=constants), FakeEmbedder(), FakeReranker()
    )
    hit = searcher.search("recommended dietary allowance of iron")[0]
    assert hit.kind == "verified_fact" and hit.constant_key == "iron_rda"
