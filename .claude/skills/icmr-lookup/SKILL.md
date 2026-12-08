---
name: icmr-lookup
description: Find a nutrition value in the ICMR-NIN PDFs in docs/icmr, quote it, and record the table and page. Use whenever a nutrition number, limit or recommendation is needed or checked.
---

# ICMR lookup

Sources in `docs/icmr/` (read-only; never modify or rename):

| File | Document | Use for |
| --- | --- | --- |
| `feismo.com-rda-2020-full-ver-pr_c42c1a1305f77b0437971bf313e8344f.pdf` | Nutrient Requirements for Indians, RDA and EAR, 2020 | Requirements, allowances, upper limits |
| `Dietary_Guidelines_ICMR_NIN.pdf` | Dietary Guidelines for Indians, 2024 | Food-based guidance, food-group quantities, limits |
| `IFCT2017.pdf` | Indian Food Composition Tables, 2017 | Values for individual foods |

The Guidelines cite the requirements report as "2020 (Updated-2023)"; the copy here is dated 2020. If the two differ, report both and ask.

The Guidelines' composition tables (1.3 to 1.5) are food-group averages: never present one as the value for a specific food. Use IFCT.

If these documents do not contain a value, stop and tell the user. Do not substitute memory, the web or another document.

## Steps

1. Extract searchable text (once, or after the PDFs change):
   `uv run python .claude/skills/icmr-lookup/extract_text.py`
2. Search `docs/icmr_text/*.txt` with Grep. The `=== PDF page N ===` marker above a hit is its page. Try synonyms and units (e.g. "protein", "g/kg/d", "EAR", "RDA").
3. Look at the page itself and confirm the value there. Read with `pages` needs poppler; without it, render images and Read them:
   `uv run python .claude/skills/icmr-lookup/render_pages.py <feismo|dietary|ifct> <pdf page or first-last>` (output in `docs/icmr_text/pages/`). Text extraction scrambles tables and columns, so never take a number from the extracted text alone. If the page cannot be rendered, say the value is unverified.
4. Check footnotes, units, and which group the row applies to (age, sex, activity, physiological state). Distinguish EAR, RDA and TUL.
5. For IFCT values, record the food code, food name and basis (per 100 g edible portion). IFCT energy is in kJ.

## Record

For every value report: exact quote or table row, value and unit, population, document and year, file, table or section, printed page number, and PDF page index. The two page numbers usually differ; give both.

If two sources disagree, report both and ask. If the value is not found, say so; never estimate.
