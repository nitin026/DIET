"""Render PDF pages from docs/icmr to PNG so table values can be checked by eye.

Usage: render_pages.py <part of file name> <pdf page or first-last> [...]
Output goes to docs/icmr_text/pages. The PDFs are only read, never changed.
"""

import sys
from pathlib import Path

import pypdfium2

ROOT = Path(__file__).resolve().parents[3]
OUTPUT = ROOT / "docs" / "icmr_text" / "pages"


def page_numbers(specs: list[str]) -> list[int]:
    numbers: list[int] = []
    for spec in specs:
        first, _, last = spec.partition("-")
        numbers.extend(range(int(first), int(last or first) + 1))
    return numbers


def main() -> None:
    if len(sys.argv) < 3:
        raise SystemExit(__doc__)
    name, specs = sys.argv[1], sys.argv[2:]
    matches = [p for p in (ROOT / "docs" / "icmr").glob("*.pdf") if name.lower() in p.name.lower()]
    if len(matches) != 1:
        raise SystemExit(f"`{name}` matches {len(matches)} PDFs, need exactly one.")
    OUTPUT.mkdir(parents=True, exist_ok=True)
    document = pypdfium2.PdfDocument(matches[0])
    short = name.lower()
    for number in page_numbers(specs):
        if not 1 <= number <= len(document):
            raise SystemExit(f"Page {number} is outside 1-{len(document)}.")
        target = OUTPUT / f"{short}_p{number:03d}.png"
        document[number - 1].render(scale=2).to_pil().save(target)
        print(target.relative_to(ROOT))


if __name__ == "__main__":
    main()
