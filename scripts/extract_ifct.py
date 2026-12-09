"""Extract IFCT 2017 Tables 1-5 into backend/data/ifct_2017.csv.

Run: uv run python scripts/extract_ifct.py

Values are assigned to columns by their position on the page, because IFCT leaves a cell blank
when a value is below the detectable limit. The PDF is only read.

Cell meanings in the CSV:
    a number  the printed mean (the +/- spread is dropped), per 100 g edible portion
    (an NA printed by IFCT is also left empty)
    bdl       the column is printed for this food but the cell is blank
    (empty)   IFCT does not report it for this food, or the row failed (see the failures file)
Nothing is estimated. A row that cannot be read cleanly is left empty and reported.
"""

import csv
import re
from dataclasses import dataclass
from pathlib import Path

import pypdfium2 as pdfium

ROOT = Path(__file__).resolve().parents[1]
PDF = ROOT / "docs" / "icmr" / "IFCT2017.pdf"
OUTPUT = ROOT / "backend" / "data" / "ifct_2017.csv"
FAILURES = ROOT / "backend" / "data" / "ifct_2017_failures.csv"

TABLE_PAGES = range(39, 207)  # PDF pages holding Tables 1 to 5

# CSV column -> column tag printed above the values
COLUMNS = {
    "energy_kj": "ENERC",
    "protein_g": "PROTCNT",
    "fat_g": "FATCE",
    "carbohydrate_g": "CHOAVLDF",
    "fibre_g": "FIBTG",
    "iron_mg": "FE",
    "calcium_mg": "CA",
    "zinc_mg": "ZN",
    "magnesium_mg": "MG",
    "sodium_mg": "NA",
    "folate_ug": "FOLSUM",
    "vitamin_c_mg": "VITC",
    "retinol_ug": "RETOL",
    "beta_carotene_ug": "CARTB",
    "vitamin_d2_ug": "ERGCAL",
    "vitamin_d3_ug": "CHOCAL",
    "vitamin_d_25oh_ug": "25-OH-D3",
    "vitamin_b12_ug": "",  # IFCT 2017 has no B12 column: always empty
}

# A tag line belongs to a table when it holds all of these tags.
SIGNATURES = {
    "1": {"PROTCNT", "ENERC"},
    "2": {"THIA", "FOLSUM"},
    "3": {"TOCPHA", "VITE"},
    "4": {"CARTB", "CARTOID"},
    "5a": {"CA", "FE", "CU"},
    "5b": {"MG", "NA", "ZN"},
}

GROUPS = {
    "A": "Cereals and Millets",
    "B": "Grain Legumes",
    "C": "Green Leafy Vegetables",
    "D": "Other Vegetables",
    "E": "Fruits",
    "F": "Roots and Tubers",
    "G": "Condiments and Spices",
    "H": "Nuts and Oil Seeds",
    "I": "Sugars",
    "J": "Mushrooms",
    "K": "Miscellaneous Foods",
    "L": "Milk and Milk Products",
    "M": "Egg and Egg Products",
    "N": "Poultry",
    "O": "Animal Meat",
    "P": "Marine Fish",
    "Q": "Marine Shellfish",
    "R": "Marine Mollusks",
    "S": "Fresh Water Fish and Shellfish",
}

CODE = re.compile(r"[A-S]\d{3}")
NUMBER = re.compile(r"(\d+(?:\.\d+)?)(?:±\d+(?:\.\d+)?)?")
CODE_COLUMN_RIGHT = 100  # food codes start left of this
COLUMN_TOLERANCE = 18.0  # points; neighbouring columns are 40 or more apart
ROW_TOLERANCE = 2.5


@dataclass
class Word:
    text: str
    left: float
    right: float
    bottom: float

    @property
    def centre(self) -> float:
        return (self.left + self.right) / 2


def join_touching(words: list[Word]) -> list[Word]:
    """Rejoin text stored in touching pieces, e.g. "M" + "002" or "0.04±0." + "01"."""
    joined: list[Word] = []
    for word in sorted(words, key=lambda w: (round(w.bottom), w.left)):
        last = joined[-1] if joined else None
        if last and abs(word.bottom - last.bottom) <= 1 and -1 < word.left - last.right < 1.2:
            joined[-1] = Word(last.text + word.text, last.left, word.right, last.bottom)
        else:
            joined.append(word)
    return joined


def page_words(page: pdfium.PdfPage) -> list[Word]:
    textpage = page.get_textpage()
    words: list[Word] = []
    chars: list[tuple[str, tuple[float, float, float, float]]] = []

    def flush() -> None:
        if chars:
            words.append(
                Word(
                    "".join(c for c, _ in chars),
                    min(box[0] for _, box in chars),
                    max(box[2] for _, box in chars),
                    chars[0][1][1],
                )
            )
            chars.clear()

    for index in range(textpage.count_chars()):
        char = chr(pdfium.raw.FPDFText_GetUnicode(textpage, index))
        if char.isspace() or char == "\x00":
            flush()
            continue
        box = textpage.get_charbox(index, loose=True)
        if chars:
            last = chars[-1][1]
            if abs(box[1] - last[1]) > 3 or box[0] - last[2] > 1.5 or box[0] < last[0] - 1:
                flush()
        chars.append((char, box))
    flush()
    return join_touching(words)


def tag_lines(words: list[Word]) -> list[tuple[float, str, dict[str, float]]]:
    """(height, table, {tag: column centre}) for each column header on the page."""
    found = []
    for anchor in words:
        # Rotated margin text shares these heights: keep only upper-case tags right of it.
        line = {
            w.text: w.centre
            for w in words
            if abs(w.bottom - anchor.bottom) <= 1.5 and w.left > 150 and w.text.isupper()
        }
        for table, signature in SIGNATURES.items():
            if signature <= line.keys() and not any(
                t == table and abs(y - anchor.bottom) <= 3 for y, t, _ in found
            ):
                if table == "3" and "CHOCAL" in line:
                    # The 25-OH-D3 column has no tag, only a heading higher up.
                    for word in words:
                        if word.text == "25-OH-D3" and word.bottom > anchor.bottom:
                            line["25-OH-D3"] = word.centre
                found.append((anchor.bottom, table, line))
    return found


def read_values(row: list[Word], columns: dict[str, float]) -> tuple[dict[str, str] | None, str]:
    """Assign a row's numbers to columns. Returns (None, reason) if anything is ambiguous."""
    start = min(columns.values()) - COLUMN_TOLERANCE - 12
    values: dict[str, str] = {}
    for word in sorted(row, key=lambda w: w.left):
        if word.centre < start:
            continue
        tag, centre = min(columns.items(), key=lambda item: abs(item[1] - word.centre))
        if word.text == "NA" and abs(centre - word.centre) <= COLUMN_TOLERANCE:
            values[tag] = ""  # printed as not available
            continue
        match = NUMBER.fullmatch(word.text)
        if match is None:
            return None, f"unreadable text {word.text!r} in the value area"
        if abs(centre - word.centre) > COLUMN_TOLERANCE:
            return None, f"value {word.text!r} does not sit under any column"
        if tag in values:
            return None, f"two values under column {tag}"
        values[tag] = match.group(1)
    if not values:
        return None, "no values found on the row"
    return values, ""


def food_name(words: list[Word], code: Word, first_column: float) -> str:
    parts = [
        w
        for w in words
        if w.left > code.right + 2
        and w.right < first_column - 55
        and abs(w.bottom - code.bottom) <= 8
        # the "No. of Regions" count sits on the value row, after the name
        and not (w.text in "123456" and abs(w.bottom - code.bottom) <= ROW_TOLERANCE)
    ]
    # Group into printed lines first: upright and italic text differ slightly in height.
    lines: list[list[Word]] = []
    for word in sorted(parts, key=lambda w: -w.bottom):
        if lines and lines[-1][0].bottom - word.bottom <= 3:
            lines[-1].append(word)
        else:
            lines.append([word])
    return " ".join(w.text for line in lines for w in sorted(line, key=lambda w: w.left))


def extract() -> tuple[dict[str, dict[str, str]], list[dict[str, str]]]:
    document = pdfium.PdfDocument(PDF)
    foods: dict[str, dict[str, str]] = {}
    seen: dict[str, set[str]] = {table: set() for table in SIGNATURES}
    failures: list[dict[str, str]] = []

    def fail(code: str, table: str, page: object, reason: str) -> None:
        failures.append({"code": code, "table": table, "pdf_page": str(page), "reason": reason})

    for number in TABLE_PAGES:
        words = page_words(document[number - 1])
        headers = tag_lines(words)
        for code_word in words:
            if not (CODE.fullmatch(code_word.text) and code_word.left < CODE_COLUMN_RIGHT):
                continue
            code = code_word.text
            above = [h for h in headers if h[0] > code_word.bottom]
            if not above:
                fail(code, "?", number, "no column header found above the row")
                continue
            _, table, columns = min(above, key=lambda h: h[0])
            if code in seen[table]:
                fail(code, table, number, "food code appears twice in this table")
                continue
            seen[table].add(code)
            food = foods.setdefault(code, {column: "" for column in COLUMNS})
            if table == "1":
                food["name"] = food_name(words, code_word, min(columns.values()))
                food["pdf_page"] = str(number)
            row = [
                w
                for w in words
                if w is not code_word and abs(w.bottom - code_word.bottom) <= ROW_TOLERANCE
            ]
            values, reason = read_values(row, columns)
            if values is None:
                fail(code, table, number, reason)
                continue
            for column, tag in COLUMNS.items():
                if tag in columns:
                    food[column] = values.get(tag, "bdl")

    for code in sorted(foods):
        if code not in seen["1"]:
            fail(code, "1", "", "listed in another table but not found in Table 1")
    # A food group that a table covers must be covered completely.
    for table, codes in seen.items():
        groups = {c[0] for c in codes}
        for code in sorted(seen["1"] - codes):
            if code[0] in groups:
                fail(code, table, "", "not found in a table that covers its food group")
    return foods, failures


def main() -> None:
    if not PDF.is_file():
        raise SystemExit(f"Missing source PDF: {PDF}")
    foods, failures = extract()
    header = ["code", "name", "food_group", "pdf_page", *COLUMNS]
    with OUTPUT.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, header, lineterminator="\n")
        writer.writeheader()
        for code in sorted(foods):
            food = foods[code]
            writer.writerow(
                {
                    **food,
                    "code": code,
                    "name": food.get("name", ""),
                    "food_group": GROUPS[code[0]],
                }
            )
    with FAILURES.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(
            handle, ["code", "table", "pdf_page", "reason"], lineterminator="\n"
        )
        writer.writeheader()
        writer.writerows(failures)
    print(f"{len(foods)} foods written to {OUTPUT.relative_to(ROOT)}")
    print(f"{len(failures)} rows failed to parse, listed in {FAILURES.relative_to(ROOT)}")
    for failure in failures:
        print("  {code} table {table} page {pdf_page}: {reason}".format(**failure))


if __name__ == "__main__":
    main()
