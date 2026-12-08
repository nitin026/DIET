---
name: add-nutrient
description: Checklist for adding a new nutrient, nutrition constant or nutrition calculation to the backend. Use for any new number or formula.
---

# Add a nutrient

Do these in order and do not skip any.

- [ ] **Source**: find the value with the `icmr-lookup` skill. No source, no constant.
- [ ] **Constant**: add it to `backend/data/icmr_constants.yaml` with unit, population and source (document, file, table, printed page, PDF page, quote).
- [ ] **Function**: pure, typed, deterministic function in `backend/services/` that loads the constant from the YAML. No numeric nutrition literals in code, and no model calls. Put units in names (`protein_g_per_day`). Reject out-of-range or unsupported inputs explicitly.
- [ ] **Unit test**: in `tests/unit/`, covering normal, boundary and invalid inputs.
- [ ] **Golden test**: in `tests/golden/`, with the expected value worked out by hand from the PDF (cite the page in a comment), not copied from the code's output.
- [ ] **Safety**: if it has a limit or affects what is suggested, add a test in `tests/safety/`.
- [ ] **Audit**: run the `nutrition-auditor` subagent and resolve every mismatch.
- [ ] **Verify**: `make test` and `make lint` pass.

Never change an existing test to make it pass without asking the user.
