"""Read the ICMR PDFs and cut them into chunks that keep document, page and heading.

Text comes from pypdf. OCR is used only for a page that has no text at all. Prose is cut by
section heading into chunks of about 1000 characters with 150 characters of overlap. A table is one
chunk and is never split (a table that runs over several pages gives one chunk for each page).
"""

import logging
import re
from collections import Counter
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import pypdf
import yaml

from backend.models.rag import Chunk

logger = logging.getLogger(__name__)

DOCS_DIR = Path(__file__).resolve().parents[2] / "docs" / "icmr"
DOCS_NAMES_PATH = Path(__file__).resolve().parents[1] / "data" / "rag_docs.yaml"

TARGET_CHARS = 1000
OVERLAP_CHARS = 150
MIN_CHUNK_CHARS = 60  # shorter chunks are page furniture, not content
MIN_PAGE_CHARS = 20  # less text than this on a page counts as "no text"
OcrFn = Callable[[Path, int], str]  # (pdf, 1-based page) -> text


@dataclass(frozen=True)
class PageText:
    number: int
    text: str
    printed: str | None
    ocr: bool


# --- reading pages -----------------------------------------------------------------------------

_PRINTED = re.compile(r"^(\d{1,3}|[ivxlcdm]{1,7}|[IVXLCDM]{1,7})$")
_HEADER_PAGE_SHARE = 0.25  # a line on more than this share of pages is a running header or footer


def clean(text: str) -> str:
    """Repair what pypdf gets wrong: replacement characters, odd spaces, trailing blanks."""
    text = re.sub(r"[\x00-\x08\x0b-\x1f\u00a0]", " ", text)  # control characters glue words
    text = re.sub(
        r"(?<=\d)\ufffd(?=\d)", "\u2013", text
    )  # a dash that came out as a replacement character
    text = re.sub(r"(?m)^\s*\ufffd\s*", "- ", text)  # a bullet
    text = text.replace("\ufffd", "")
    return "\n".join(re.sub(r"[ \t]+", " ", line).strip() for line in text.splitlines())


def _lines(text: str) -> list[str]:
    return [line for line in clean(text).splitlines() if line]


def _header_keys(pages: Sequence[list[str]]) -> set[str]:
    counts: Counter[str] = Counter()
    for lines in pages:
        counts.update({_header_key(line) for line in lines if len(line) < 120})
    limit = max(3, _HEADER_PAGE_SHARE * len(pages))
    return {key for key, n in counts.items() if n > limit and not key.isdigit()}


def _header_key(line: str) -> str:
    return re.sub(r"^\d+\s*", "", line)


def _strip_page_furniture(lines: list[str], headers: set[str]) -> tuple[list[str], str | None]:
    """Drop running headers and a lone page number; return the lines and the printed page."""
    printed: str | None = None
    kept = []
    for i, line in enumerate(lines):
        near_edge = i < 2 or i >= len(lines) - 2
        if near_edge and _PRINTED.match(line) and printed is None:
            printed = line
        elif _header_key(line) in headers:
            glued = re.match(r"^(\d{1,3})\s*\S", line)
            if glued and printed is None:
                printed = glued.group(1)
        else:
            kept.append(line)
    return kept, printed


def read_pages(pdf: Path, ocr: OcrFn | None = None) -> list[PageText]:
    reader = pypdf.PdfReader(pdf)
    raw = [_lines(page.extract_text() or "") for page in reader.pages]
    headers = _header_keys(raw)
    pages = []
    for number, lines in enumerate(raw, start=1):
        used_ocr = False
        if sum(len(line) for line in lines) < MIN_PAGE_CHARS:
            lines = _lines(ocr(pdf, number)) if ocr else []
            used_ocr = bool(lines)
            if not lines:
                logger.warning("%s page %d has no text and no OCR text", pdf.name, number)
        kept, printed = _strip_page_furniture(lines, headers)
        pages.append(PageText(number, "\n".join(kept), printed, used_ocr))
    return pages


def make_ocr() -> OcrFn | None:
    """OCR with rapidocr, drawing the page with pypdfium2. None if they are not installed."""
    try:
        import pypdfium2
        from rapidocr_onnxruntime import RapidOCR
    except ImportError:
        logger.warning("OCR is not installed: pages without text are skipped")
        return None
    engine = RapidOCR()

    def run(pdf: Path, page: int) -> str:
        document = pypdfium2.PdfDocument(str(pdf))
        try:
            image = document[page - 1].render(scale=2).to_numpy()
        finally:
            document.close()
        found, _ = engine(image)
        return "\n".join(item[1] for item in (found or []))

    return run


# --- finding tables and headings ----------------------------------------------------------------

_NUMBER = re.compile(r"^[~±<>≥≤(\[]*[-\u2013]?\d[\d.,]*(?:±[\d.]+)?[)\]%*]*[a-z]{0,2}$")
_CAPTION = re.compile(r"^(Table|Figure)\s+\d", re.IGNORECASE)
_NOTE = re.compile(r"^(\*|#|Note|Source|[a-d]\s)", re.IGNORECASE)
_HEADING_START = re.compile(r"^(Chapter|Section|Guideline|GUIDELINE|Annex|Appendix)\s*\d*\b")
# "4.6.2 Energy", "4.6.2. Energy" or "8. MINERALS", but not "9 Flesh foods" or "2020 Report".
_NUMBERED = re.compile(r"^(\d{1,2}(\.\d{1,2}){1,3}\.?|\d{1,2}\.)\s+[A-Z][^.]{2,80}$")


def _tabular(line: str) -> bool:
    tokens = line.split()
    numeric = sum(bool(_NUMBER.match(t)) for t in tokens)
    return len(tokens) >= 2 and numeric >= 2 and numeric / len(tokens) >= 0.4


def _short(line: str) -> bool:
    return len(line) <= 60


def table_regions(lines: Sequence[str]) -> list[tuple[int, int]]:
    """Half-open line ranges that hold a table: its caption, header, rows and footnotes."""
    flags = [_tabular(line) for line in lines]
    runs: list[list[int]] = []
    for i, flag in enumerate(flags):
        if not flag:
            continue
        gap = range(runs[-1][-1] + 1, i) if runs else range(0)
        if runs and i - runs[-1][-1] <= 4 and all(_short(lines[j]) for j in gap):
            runs[-1].append(i)
        else:
            runs.append([i])
    regions: list[tuple[int, int]] = []
    for run in runs:
        if len(run) < 3:
            continue
        start, end = run[0], run[-1] + 1
        back = start
        while back > 0 and start - back < 14 and _headerish(lines[back - 1]):
            back -= 1
            if _CAPTION.match(lines[back]):
                break
        start = back
        while end < len(lines) and end - run[-1] <= 4 and _NOTE.match(lines[end]):
            end += 1
        if regions and start <= regions[-1][1]:
            regions[-1] = (regions[-1][0], end)
        else:
            regions.append((start, end))
    return regions


def _headerish(line: str) -> bool:
    return _short(line) and not line.endswith(".")


def is_heading(line: str, previous: str | None) -> bool:
    if not 3 <= len(line) <= 110 or _tabular(line):
        return False
    if _HEADING_START.match(line) or _NUMBERED.match(line):
        return not line.endswith((",", ";"))
    letters = [c for c in line if c.isalpha()]
    if len(letters) >= 4 and line.upper() == line and sum(c.isdigit() for c in line) < 4:
        return True
    if line.endswith("?") and line[0].isupper():
        return True
    words = line.split()
    title = (
        2 <= len(words) <= 7
        and line[0].isupper()
        and not line.endswith((".", ",", ";", ":", "-"))
        and all(w[0].isupper() or w.lower() in _SMALL for w in words if w[0].isalpha())
        and (previous is None or previous.endswith((".", "?", ":")))
    )
    return title


_SMALL = {"and", "of", "the", "for", "in", "to", "a", "an", "on", "with", "by", "or", "at", "from"}


# --- chunks ------------------------------------------------------------------------------------


def _tail(text: str, size: int) -> str:
    if len(text) <= size:
        return text
    cut = text[-size:]
    space = cut.find(" ")
    return cut[space + 1 :] if 0 <= space < size // 2 else cut


def split_prose(lines: Sequence[tuple[str, int]]) -> list[tuple[str, int, int]]:
    """Cut (line, page) pairs into (text, first_page, last_page) chunks with overlap."""
    out: list[tuple[str, int, int]] = []
    current: list[tuple[str, int]] = []
    size = 0
    carry = ""

    def emit() -> None:
        nonlocal current, size, carry
        body = " ".join(text for text, _ in current)
        pages = [page for _, page in current]
        out.append(((carry + " " + body).strip(), min(pages), max(pages)))
        carry = _tail(body, OVERLAP_CHARS)
        current, size = [], 0

    for text, page in lines:
        current.append((text, page))
        size += len(text) + 1
        if size >= TARGET_CHARS + 200 or (size >= TARGET_CHARS and text.endswith((".", "?", "!"))):
            emit()
    if current:
        body = " ".join(text for text, _ in current)
        if len(body) < MIN_CHUNK_CHARS and out:
            last = out[-1]
            out[-1] = (last[0] + " " + body, last[1], max(last[2], current[-1][1]))
        elif len(body) >= MIN_CHUNK_CHARS or not out:
            emit()
    return out


def table_rows(block: Sequence[str], doc: str, caption: str | None, page: int) -> list[str]:
    """One sentence per table row: document, caption, column headers, row label, values, page.

    The PDF text has no cell borders, so the column headers are the short lines before the first
    numeric row, and a row is a line of numbers with the words before them as its label."""
    first = next((i for i, line in enumerate(block) if _tabular(line)), None)
    if first is None:
        return []
    columns = [line for line in block[:first] if not _CAPTION.match(line)]
    title = caption or "table"
    head = f"{doc}, {title}."
    if columns:
        head += " Columns: " + "; ".join(columns) + "."
    rows: list[str] = []
    for line in block[first:]:
        if _NOTE.match(line):
            continue
        words = line.split()
        if not _tabular(line):
            if rows:  # the rest of a row label that wrapped onto the next line
                rows[-1] += " " + line
            continue
        cut = next((i for i, w in enumerate(words) if _NUMBER.match(w)), 0)
        label = " ".join(words[:cut]) or "(row)"
        values = " ".join(words[cut:])
        rows.append(f"Row {label}: {values}.")
    return [f"{head} {row} (PDF page {page})" for row in rows]


def chunk_pages(doc: str, pages: Iterable[PageText], first_id: int = 0) -> list[Chunk]:
    """All chunks of one document, in reading order."""
    chunks: list[Chunk] = []
    heading: str | None = None
    buffer: list[tuple[str, int]] = []
    printed_by_page: dict[int, str | None] = {}
    ocr_by_page: dict[int, bool] = {}

    def add(
        text: str,
        first: int,
        last: int,
        kind: Literal["text", "table", "row"],
        head: str | None,
        table_id: int | None = None,
        searchable: bool = True,
    ) -> int | None:
        if len(text) < MIN_CHUNK_CHARS:
            return None
        chunks.append(
            Chunk(
                id=first_id + len(chunks),
                doc=doc,
                first_page=first,
                last_page=last,
                printed_page=printed_by_page.get(first),
                heading=head,
                kind=kind,
                text=text,
                table_id=table_id,
                searchable=searchable,
                ocr=any(ocr_by_page.get(n, False) for n in range(first, last + 1)),
            )
        )
        return first_id + len(chunks) - 1

    def flush() -> None:
        nonlocal buffer
        for text, first, last in split_prose(buffer):
            add(text, first, last, "text", heading)
        buffer = []

    for page in pages:
        printed_by_page[page.number] = page.printed
        ocr_by_page[page.number] = page.ocr
        lines = page.text.splitlines()
        regions = table_regions(lines)
        index = 0
        while index < len(lines):
            region = next((r for r in regions if r[0] == index), None)
            if region:
                flush()
                block = lines[region[0] : region[1]]
                caption = next((b for b in block[:4] if _CAPTION.match(b)), None)
                head = caption or heading
                rows = table_rows(block, doc, caption or heading, page.number)
                whole = add(
                    "\n".join(block), page.number, page.number, "table", head,
                    searchable=not rows,
                )  # fmt: skip
                for row in rows if whole is not None else []:
                    add(row, page.number, page.number, "row", head, table_id=whole)
                index = region[1]
                continue
            line = lines[index]
            previous = lines[index - 1] if index else None
            if is_heading(line, previous):
                flush()
                heading = line
            else:
                buffer.append((line, page.number))
            index += 1
    flush()
    return chunks


# --- repeated tables --------------------------------------------------------------------------

DUPLICATE_SIMILARITY = 0.9  # share of words two tables have in common to count as the same table


def _words(text: str) -> frozenset[str]:
    return frozenset(re.findall(r"[a-z0-9]+(?:[.,][0-9]+)*", text.lower()))


def _similar(a: frozenset[str], b: frozenset[str]) -> bool:
    return bool(a and b) and len(a & b) / len(a | b) >= DUPLICATE_SIMILARITY


def dedupe_tables(chunks: list[Chunk]) -> list[Chunk]:
    """Keep one copy of a table that the document repeats (a summary table and its chapter).

    The kept copy lists the other copies' pages in `other_pdf_pages`; the repeated copy and its
    rows are dropped. Chunk ids are renumbered from 0 and `table_id` follows."""
    kept: list[tuple[Chunk, frozenset[str]]] = []
    merged: dict[int, int] = {}  # id of a dropped whole table -> id of the copy that stays
    extra_pages: dict[int, set[int]] = {}
    for chunk in chunks:
        if chunk.kind != "table":
            continue
        words = _words(chunk.text)
        twin = next((k for k, w in kept if k.doc == chunk.doc and _similar(words, w)), None)
        if twin is None:
            kept.append((chunk, words))
        else:
            merged[chunk.id] = twin.id
            pages = {*range(chunk.first_page, chunk.last_page + 1), *chunk.other_pdf_pages}
            extra_pages.setdefault(twin.id, set()).update(pages)
    out: list[Chunk] = []
    for chunk in chunks:
        if chunk.id in merged or (chunk.table_id is not None and chunk.table_id in merged):
            continue
        extra = set(extra_pages.get(chunk.id, set()))
        if chunk.kind == "row" and chunk.table_id is not None:
            extra |= extra_pages.get(chunk.table_id, set())
        own = {*range(chunk.first_page, chunk.last_page + 1)}
        repeated = sorted({*chunk.other_pdf_pages, *extra} - own)
        out.append(
            chunk.model_copy(update={"other_pdf_pages": tuple(repeated)}) if repeated else chunk
        )
    new_id = {chunk.id: i for i, chunk in enumerate(out)}
    return [
        c.model_copy(
            update={
                "id": new_id[c.id],
                "table_id": new_id[c.table_id] if c.table_id is not None else None,
            }
        )
        for c in out
    ]


# --- whole corpus ------------------------------------------------------------------------------


def doc_names() -> dict[str, str]:
    data = yaml.safe_load(DOCS_NAMES_PATH.read_text(encoding="utf-8"))
    return {str(k): str(v) for k, v in data["documents"].items()}


def ingest_all(
    docs_dir: Path = DOCS_DIR, ocr: OcrFn | None = None
) -> tuple[list[Chunk], dict[str, dict[str, int]]]:
    """Chunks of every listed PDF (rag_docs.yaml), and per-document counts for the build report."""
    names = doc_names()
    chunks: list[Chunk] = []
    report: dict[str, dict[str, int]] = {}
    for file_name, name in names.items():
        pdf = docs_dir / file_name
        pages = read_pages(pdf, ocr)
        made = chunk_pages(name, pages, first_id=0)
        before = len(made)
        made = dedupe_tables(made)
        made = [
            c.model_copy(
                update={
                    "id": c.id + len(chunks),
                    "table_id": None if c.table_id is None else c.table_id + len(chunks),
                }
            )
            for c in made
        ]
        chunks += made
        report[name] = {
            "pages": len(pages),
            "ocr_pages": sum(p.ocr for p in pages),
            "empty_pages": sum(1 for p in pages if len(p.text) < MIN_PAGE_CHARS),
            "chunks": len(made),
            "table_chunks": sum(c.kind == "table" for c in made),
            "row_chunks": sum(c.kind == "row" for c in made),
            "repeated_chunks_dropped": before - len(made),
        }
    return chunks, report
