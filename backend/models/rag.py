"""Models for the guideline search: chunks of the ICMR documents and their citations."""

from typing import Literal

from pydantic import BaseModel, ConfigDict


class Chunk(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: int
    doc: str  # display name, for example "ICMR-NIN RDA 2020"
    first_page: int  # PDF page numbers (1-based), not the page numbers printed on the page
    last_page: int
    printed_page: str | None  # the number printed on the first page, when one was found
    heading: str | None
    other_pdf_pages: tuple[int, ...] = ()  # where the same table is repeated in the document
    kind: Literal["text", "table", "row", "verified_fact"]
    # a "row" is one table row written as a sentence; a "verified_fact" is one checked entry of
    # icmr_constants.yaml written as a sentence
    text: str
    constant_key: str | None = None  # for a verified fact: the key in icmr_constants.yaml
    constant_index: int | None = None  # ... and the entry's position in that file's list
    table_id: int | None = None  # for a row: the id of the whole-table chunk it came from
    searchable: bool = True  # False for a whole table that is shown with its rows, not searched
    ocr: bool = False  # text came from OCR, not from the PDF


class Citation(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    doc: str
    pdf_page: int
    last_pdf_page: int
    printed_page: str | None
    heading: str | None
    other_pdf_pages: tuple[int, ...] = ()


class SearchHit(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    text: str
    kind: Literal["text", "table", "row", "verified_fact"]
    constant_key: str | None = None
    table_text: str | None = None  # for a row: the whole table it belongs to, for display
    citation: Citation
    score: float  # cross-encoder score: higher is better, only comparable within one search
    dense_rank: int | None  # 1-based rank in the embedding search, None if not in its top 10
    bm25_rank: int | None
