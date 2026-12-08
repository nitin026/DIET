"""Write the text of each PDF in docs/icmr to docs/icmr_text, with page markers.

The PDFs are only read, never changed.
"""

from pathlib import Path

from pypdf import PdfReader

ROOT = Path(__file__).resolve().parents[3]
SOURCE = ROOT / "docs" / "icmr"
OUTPUT = ROOT / "docs" / "icmr_text"


def main() -> None:
    pdfs = sorted(SOURCE.glob("*.pdf"))
    if not pdfs:
        raise SystemExit(f"No PDFs found in {SOURCE}")
    OUTPUT.mkdir(exist_ok=True)
    for pdf in pdfs:
        pages = PdfReader(pdf).pages
        text = "".join(
            f"\n=== PDF page {number} ===\n{page.extract_text() or ''}\n"
            for number, page in enumerate(pages, start=1)
        )
        (OUTPUT / f"{pdf.stem}.txt").write_text(text, encoding="utf-8", errors="replace")
        print(f"{pdf.name}: {len(pages)} pages")


if __name__ == "__main__":
    main()
