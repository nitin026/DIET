"""Recall@5 of the guideline search over evals/rag_questions.yaml."""

import re
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

import pypdf
import yaml

from backend.models.rag import SearchHit
from backend.rag.ingest import DOCS_DIR, clean, doc_names

QUESTIONS_PATH = Path(__file__).with_name("rag_questions.yaml")
TARGET = 0.85
TOP = 5


class SearchesFor(Protocol):
    def search(self, query: str, top: int = ...) -> list[SearchHit]: ...


@dataclass(frozen=True)
class Question:
    id: str
    question: str
    doc: str
    pdf_pages: tuple[int, ...]
    evidence: str | dict[int, str]  # one phrase for any listed page, or a phrase for each page
    split: str = "tune"


@dataclass
class Report:
    """Results for one set of questions."""

    total: int = 0
    hits: int = 0
    reciprocal_ranks: list[float] = field(default_factory=list)
    by_doc: dict[str, list[bool]] = field(default_factory=lambda: defaultdict(list))
    misses: list[tuple[Question, list[str]]] = field(default_factory=list)

    @property
    def recall(self) -> float:
        return self.hits / self.total if self.total else 0.0

    @property
    def mrr(self) -> float:
        return sum(self.reciprocal_ranks) / self.total if self.total else 0.0


def load_questions(path: Path = QUESTIONS_PATH) -> list[Question]:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    return [
        Question(
            q["id"],
            q["question"],
            q["doc"],
            tuple(q["pdf_pages"]),
            {int(k): str(v) for k, v in q["evidence"].items()}
            if isinstance(q["evidence"], dict)
            else str(q["evidence"]),
            q.get("split", "tune"),
        )
        for q in data["questions"]
    ]


def is_hit(question: Question, hit: SearchHit) -> bool:
    """The hit is from the right document and covers one of the pages. A table that is repeated
    elsewhere in the document lists those pages too, and any of them counts."""
    c = hit.citation
    if c.doc != question.doc:
        return False
    pages = {*range(c.pdf_page, c.last_pdf_page + 1), *c.other_pdf_pages}
    return any(page in pages for page in question.pdf_pages)


def evaluate(searcher: SearchesFor, questions: list[Question], top: int = TOP) -> dict[str, Report]:
    """Reports for "all", and for each split present."""
    reports: dict[str, Report] = defaultdict(Report)
    for question in questions:
        hits = searcher.search(question.question, top)
        rank = next((i for i, h in enumerate(hits, start=1) if is_hit(question, h)), None)
        for name in ("all", question.split):
            report = reports[name]
            report.total += 1
            report.hits += rank is not None
            report.reciprocal_ranks.append(1 / rank if rank else 0.0)
            report.by_doc[question.doc].append(rank is not None)
            if rank is None:
                got = [f"{h.citation.doc} p{h.citation.pdf_page}" for h in hits]
                report.misses.append((question, got))
    return dict(reports)


def _squash(text: str) -> str:
    return re.sub(r"\s+", " ", clean(text)).lower()


def evidence_problems(questions: list[Question], docs_dir: Path = DOCS_DIR) -> list[str]:
    """Questions whose evidence phrase is not on any of their pages in the PDF."""
    files = {name: file for file, name in doc_names().items()}
    problems = []
    readers: dict[str, pypdf.PdfReader] = {}
    for q in questions:
        if q.doc not in files:
            problems.append(f"{q.id}: unknown doc {q.doc!r}")
            continue
        reader = readers.setdefault(q.doc, pypdf.PdfReader(docs_dir / files[q.doc]))
        for page in q.pdf_pages:
            if not 1 <= page <= len(reader.pages):
                problems.append(f"{q.id}: page {page} is not in {q.doc}")
        text = {
            p: _squash(reader.pages[p - 1].extract_text() or "")
            for p in q.pdf_pages
            if 1 <= p <= len(reader.pages)
        }
        if isinstance(q.evidence, dict):
            for page in q.pdf_pages:
                phrase = q.evidence.get(page)
                if phrase is None:
                    problems.append(f"{q.id}: no evidence phrase for page {page}")
                elif _squash(phrase) not in text.get(page, ""):
                    problems.append(f"{q.id}: {phrase!r} is not on {q.doc} page {page}")
        elif not any(_squash(q.evidence) in page_text for page_text in text.values()):
            problems.append(f"{q.id}: {q.evidence!r} is not on {q.doc} page(s) {list(q.pdf_pages)}")
    return problems


def print_report(reports: dict[str, Report]) -> None:
    for name in ("tune", "holdout", "all"):
        report = reports.get(name)
        if report is None:
            continue
        print(
            f"{name:8} recall@{TOP}: {report.recall:.3f} ({report.hits}/{report.total})  "
            f"MRR: {report.mrr:.3f}"
        )
        for doc, results in sorted(report.by_doc.items()):
            share = sum(results) / len(results)
            print(f"           {doc}: {sum(results)}/{len(results)} = {share:.3f}")
    for question, got in reports["all"].misses:
        print(
            f"  MISS [{question.split}] {question.id}: want {question.doc} "
            f"p{list(question.pdf_pages)}; got {got}"
        )


def run() -> int:
    """Exit code 0 when the holdout recall reaches the target."""
    from backend.rag.search import get_searcher

    questions = load_questions()
    problems = evidence_problems(questions)
    if problems:
        print("The questions file has wrong pages:\n  " + "\n  ".join(problems))
        return 2
    reports = evaluate(get_searcher(), questions)
    print_report(reports)
    return 0 if reports["holdout"].recall >= TARGET else 1
