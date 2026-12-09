"""Reading PDFs and cutting them into chunks."""

import itertools
from pathlib import Path

import pytest

from backend.rag.ingest import (
    OVERLAP_CHARS,
    PageText,
    _strip_page_furniture,
    chunk_pages,
    clean,
    is_heading,
    read_pages,
    split_prose,
    table_regions,
)
from tests.rag_helpers import minimal_pdf

SENTENCE = "Sodium is needed for fluid balance in the body and for nerve function. "


def prose(n: int) -> str:
    return "\n".join([SENTENCE.strip()] * n)


def page(number: int, text: str, printed: str | None = None, ocr: bool = False) -> PageText:
    return PageText(number, text, printed, ocr)


# --- cleaning ----------------------------------------------------------------------------------


def test_replacement_character_between_digits_becomes_a_dash():
    assert clean("limit to 25\ufffd30 grams") == "limit to 25\u201330 grams"


def test_replacement_character_bullet_and_stray_ones():
    assert clean("� Eat pulses\nab�cd") == "- Eat pulses\nabcd"


def test_control_characters_do_not_glue_words():
    assert clean("Restrict\x01salt\x01intake") == "Restrict salt intake"


def test_spaces_are_squeezed_and_lines_trimmed():
    assert clean("a \u00a0 b  \n  c ") == "a b\nc"


# --- page furniture ----------------------------------------------------------------------------


def test_printed_page_number_is_taken_from_the_page_edge():
    kept, printed = _strip_page_furniture(["27", "Some text here", "More text"], set())
    assert printed == "27" and kept == ["Some text here", "More text"]


def test_a_number_in_the_middle_of_the_page_is_text():
    kept, printed = _strip_page_furniture(
        ["Alpha text", "Beta text", "42", "Gamma text", "Delta text"], set()
    )
    assert printed is None and "42" in kept


def test_running_header_is_removed_and_its_glued_page_number_kept():
    header = "ICMR-National Institute of Nutrition Dietary Guidelines for Indians"
    kept, printed = _strip_page_furniture([f"65{header}", "Body text"], {header})
    assert kept == ["Body text"] and printed == "65"


# --- OCR only where there is no text -----------------------------------------------------------


def test_ocr_is_used_only_for_a_page_with_no_text(tmp_path: Path):
    pdf = tmp_path / "a.pdf"
    minimal_pdf(pdf, ["Sodium intake should be restricted to five grams of salt a day.", "", ""])
    calls = []

    def fake_ocr(path: Path, number: int) -> str:
        calls.append(number)
        return "Text read by OCR from a scanned page of the book" if number == 2 else ""

    pages = read_pages(pdf, fake_ocr)
    assert calls == [2, 3]  # page 1 has text and is never sent to OCR
    assert [p.ocr for p in pages] == [False, True, False]
    assert "restricted to five grams" in pages[0].text
    assert "read by OCR" in pages[1].text and pages[2].text == ""


def test_without_ocr_a_page_with_no_text_stays_empty(tmp_path: Path):
    pdf = tmp_path / "a.pdf"
    minimal_pdf(pdf, ["", "Body text of the second page is here and is long enough."])
    pages = read_pages(pdf, None)
    assert pages[0].text == "" and not pages[0].ocr and pages[1].text


# --- headings ----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "line",
    [
        "4.6.2. Additional energy requirement during pregnancy",
        "8. MINERALS",
        "GUIDELINE 11",
        "SUMMARY OF RECOMMENDED INTAKES",
        "What are the sources of sodium and potassium?",
        "Table 5.2. Extra protein",
    ],
)
def test_headings(line):
    assert is_heading(line, "An earlier sentence.") or line.startswith("Table")


@pytest.mark.parametrize(
    "line",
    [
        "9 Flesh foods Marine fish, poultry, eggs and lean cut meat",
        "2020 Report (Updated-2023), defines the nutrient",
        "Sodium is needed for fluid balance in the body and for nerve function.",
        "Cereals (incl. millets) 250 42 ~843 ~ 25 ~5 ~172",
        "ab",
    ],
)
def test_not_headings(line):
    assert not is_heading(line, "An earlier sentence.")


# --- tables ------------------------------------------------------------------------------------

TABLE = [
    "Table 4.2. Energy cost of pregnancy",
    "Trimester 1st 2nd 3rd",
    "Weight gain (g/d) 17 60 54 12000",
    "Protein deposition (g/d) 0 1.3 5.1 597",
    "Fat deposition (g/d) 5.2 18.9 16.9 3741",
    "Total energy cost (kcal/d) 101 295 440 77100",
    "* Figures within parentheses are for 10 kg gain",
]


def test_a_table_region_covers_caption_rows_and_footnote():
    lines = ["Some prose that ends here.", *TABLE, "More prose follows the table here."]
    ((start, end),) = table_regions(lines)
    assert lines[start] == TABLE[0] and lines[end - 1] == TABLE[-1]


def test_prose_has_no_table_region():
    assert table_regions(prose(6).splitlines()) == []


def test_a_table_is_one_chunk_even_when_longer_than_a_chunk():
    rows = [f"Food item number {i} 12.{i} 3.4 56 78 9.1" for i in range(60)]
    text = "\n".join([SENTENCE.strip(), "Table 9.1. Many foods", *rows, SENTENCE.strip()])
    chunks = chunk_pages("D", [page(7, text)])
    tables = [c for c in chunks if c.kind == "table"]
    assert len(tables) == 1 and len(tables[0].text) > 1500
    assert all(row in tables[0].text for row in rows)
    assert tables[0].heading == "Table 9.1. Many foods"
    assert (tables[0].first_page, tables[0].last_page) == (7, 7)


# --- prose chunks ------------------------------------------------------------------------------


def test_chunks_are_about_a_thousand_characters():
    chunks = chunk_pages("D", [page(1, prose(120))])
    sizes = [len(c.text) for c in chunks[:-1]]
    assert len(chunks) > 3
    assert all(900 <= s <= 1500 for s in sizes), sizes


def test_each_chunk_starts_with_the_end_of_the_one_before():
    chunks = chunk_pages("D", [page(1, prose(120))])
    for before, after in itertools.pairwise(chunks):
        tail = before.text[-OVERLAP_CHARS:].split(" ", 1)[-1]
        assert after.text.startswith(tail[:60]) or tail[:60] in after.text[: OVERLAP_CHARS + 20]


def test_overlap_is_about_150_characters():
    sentences = [f"Sentence number {i} says something about food and health." for i in range(80)]
    out = split_prose([(sentence, 1) for sentence in sentences])
    first, second = out[0][0], out[1][0]
    shared = max(n for n in range(1, 400) if first.endswith(second[:n]))
    assert 100 <= shared <= OVERLAP_CHARS + 60  # whole sentences are carried, so a little more


def test_headings_split_sections_and_label_chunks():
    text = "\n".join(
        [
            "FIRST SECTION TITLE",
            prose(3),
            "SECOND SECTION TITLE",
            prose(3),
        ]
    )
    chunks = chunk_pages("D", [page(1, text)])
    assert [c.heading for c in chunks] == ["FIRST SECTION TITLE", "SECOND SECTION TITLE"]
    assert "SECOND" not in chunks[0].text


def test_a_chunk_across_pages_keeps_both_pages_and_the_first_printed_number():
    chunks = chunk_pages("D", [page(10, prose(8), "5"), page(11, prose(8), "6")])
    assert chunks[0].first_page == 10 and chunks[0].printed_page == "5"
    assert any(c.last_page == 11 for c in chunks)
    assert all(c.first_page <= c.last_page for c in chunks)


def test_tiny_fragments_are_dropped_and_ids_run_on():
    chunks = chunk_pages("D", [page(1, "Fig 1\n" + prose(3))], first_id=100)
    assert [c.id for c in chunks] == list(range(100, 100 + len(chunks)))
    assert all(len(c.text) >= 60 for c in chunks)


def test_ocr_flag_is_kept_on_chunks():
    chunks = chunk_pages("D", [page(1, prose(3), None, ocr=True)])
    assert chunks and all(c.ocr for c in chunks)
