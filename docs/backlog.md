# Backlog

Medium and Low findings. Only High findings block a phase (see `CLAUDE.md`).
"YAML" means `backend/data/icmr_constants.yaml`.

| Date | Source | Severity | Item | Suggested fix |
| --- | --- | --- | --- | --- |
| 2026-12-08 | nutrition-auditor, Phase 1 final (M1) | Medium | RDA 2020 page 132 says restrict free sugars to 5-7% of energy; YAML records only DGI's "below 5%". Not used by code yet. | Record the RDA figure and the conflict before any code uses added sugar. |
| 2026-12-08 | nutrition-auditor, Phase 1 final (M2) | Medium | General adult sodium: 2000 mg is used (RDA page 27, DGI page 73) against 2300 mg (DGI page 74) and 2.3 g (RDA page 166). Chosen by the developer. | Owner to confirm. |
| 2026-12-08 | Phase 1, owner decision (finding 4) | Medium | Vitamin A is labelled both RAE and RE in RDA 2020 (pages 23, 274-275). | Settle in Phase 2a, before computing intake from foods. Include the 12:1 factor on page 23 (L7). |
| 2026-12-08 | nutrition-auditor, earlier Phase 1 rounds | Medium | KDOQI 2020 ranges have not been checked against an official copy; KDOQI is not in `docs/icmr/`. | Obtain the guideline and verify before release. |
| 2026-12-08 | test-writer, Phase 1 final; audit L2 | Low | The rounded value shown can seem to contradict a cut-off: BMI 15.96 shows 16.0 but is blocked "below 16"; 34.96 shows 35.0 and is allowed. Same at 4000 kcal and 15% protein. | Show one more decimal near a boundary, or say so in the text. |
| 2026-12-08 | test-writer, Phase 1 final | Low | The 4000 kcal block reaches fairly ordinary heavy workers (a 25-year-old man from about 82 kg). | Owner to confirm the intended reach. |
| 2026-12-08 | nutrition-auditor, Phase 1 final (L1) | Low | Protein page string can read "X, DGI 64, Y" where Y is an RDA page; `source` omits DGI. | Label each page with its document. |
| 2026-12-08 | nutrition-auditor, Phase 1 final (L3) | Low | `protein_information.values` holds the unrounded share; `protein_percent_energy` is rounded. | Round both the same way. |
| 2026-12-08 | nutrition-auditor, Phase 1 final (L4) | Low | Some project defaults are true/false notes that no code reads, but say "enforced_in". | Mark them as documentation only. |
| 2026-12-08 | nutrition-auditor, Phase 1 final (L5) | Low | Document facts tagged "project default": ages 16-18, trimesters "2 and 3", the 10-12 kg label. | Give them a document and page. |
| 2026-12-08 | nutrition-auditor, Phase 1 final (L6) | Low | `added_sugar_maximum_g` note mixes PDF and printed page numbers. | Use printed numbers. |
| 2026-12-08 | nutrition-auditor, Phase 1 final (L8) | Low | "sodium 2000 mg" in the information line can read as an amount to reach. | Word it as a maximum, with the source's wording. |
| 2026-12-08 | nutrition-auditor, earlier Phase 1 rounds | Low | The 130 g carbohydrate and 20 g fat warnings never fire for valid inputs. | Keep as a guard, or remove. |
| 2026-12-08 | nutrition-auditor, earlier Phase 1 rounds | Low | No menopause input; iron for older women relies on a warning. | Consider a profile field. |
| 2026-12-08 | nutrition-auditor, earlier Phase 1 rounds | Low | RDA 2020 "Updated-2023" edition is not held. | Obtain and compare. |
| 2026-12-08 | nutrition-auditor, earlier Phase 1 rounds | Low | YAML has gaps for ages 60 and over (inputs stop at 59). | Fill before widening the age range. |
| 2026-12-08 | nutrition-auditor, earlier Phase 1 rounds | Low | DGI weight-loss limits (1000 kcal, 40% deficit, 0.5 kg a week) are not in YAML. | Add with pages. |
| 2026-12-08 | developer | Low | The after-edit hook runs the unit and safety tests on every edit, including documentation. | Run it only for code and data files. |
