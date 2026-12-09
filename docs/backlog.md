# Backlog

Medium and Low findings. Only High findings block a phase (see `CLAUDE.md`).
"YAML" means `backend/data/icmr_constants.yaml`.

| Date | Source | Severity | Item | Suggested fix |
| --- | --- | --- | --- | --- |
| 2026-12-08 | nutrition-auditor, Phase 1 final (M1) | Medium | RDA 2020 page 132 says restrict free sugars to 5-7% of energy; YAML records only DGI's "below 5%". Not used by code yet. | Record the RDA figure and the conflict before any code uses added sugar. |
| 2026-12-08 | Phase 1, owner decision (finding 4) | Medium | Vitamin A is labelled both RAE and RE in RDA 2020 (pages 23, 274-275). | Settle in Phase 2a, before computing intake from foods. Include the 12:1 factor on page 23 (L7). |
| 2026-12-08 | nutrition-auditor, earlier Phase 1 rounds | Medium | KDOQI 2020 ranges have not been checked against an official copy; KDOQI is not in `docs/icmr/`. | Obtain the guideline and verify before release. |
| 2026-12-08 | nutrition-auditor, Phase 1 final (L2) | Low | A rounded value can seem to contradict a threshold: 4000.04 kcal shows 4000.0 but warns; protein 15.03% reads "15.0%, above the 15%". | Show one more decimal near a boundary. |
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
| 2026-12-09 | safety-reviewer, food database (M1) | Medium | A food code with no allergen or diet mapping is treated as allergen-free, vegan and Jain. | Make every stand-in declare its properties; fail loading on unclassified codes. |
| 2026-12-09 | safety-reviewer, food database (M2) | Medium | Dhokla (curd with besan) is tagged Jain; fermented batters are also avoided by stricter Jains. | Owner to set the Jain rules; apply them in derive_tags. |
| 2026-12-09 | safety-reviewer, food database (M3) | Medium | Bhel puri (sev, papdi), fish fry (rava coating) and chicken biryani (nuts, coated onions) often contain gluten or tree nuts not flagged. | Add may_contain entries after a cook confirms. |
| 2026-12-09 | safety-reviewer, food database (M4) | Medium | Safety tests have no sesame, soy or mollusc ingredient cases and no check over every CSV code. | Test derive_tags across all food codes. |
| 2026-12-09 | safety-reviewer, food database (L1) | Low | Toddy (K001, alcoholic) and fig (E020) count as Jain. | Exclude them. |
| 2026-12-09 | safety-reviewer, food database (L2) | Low | No sulphite or coconut exclusion. | Consider adding both allergens. |
| 2026-12-09 | safety-reviewer, food database (L3) | Low | No way to exclude beef or pork. | Add before any such dish. |
| 2026-12-09 | safety-reviewer, food database (L4) | Low | Filters are optional; HealthProfile has no allergy field. | Before any endpoint: one function that re-checks every suggested dish against the profile. |
| 2026-12-09 | safety-reviewer, food database (L5) | Low | Optional extras (cashew paste, cream, sesame) are not flagged. | Show a 'recipes vary, check ingredients' warning. |
| 2026-12-09 | safety-reviewer, food database (L6) | Low | Dish data carries no disclaimer or cross-contamination caveat. | Add to any endpoint that returns dishes. |
| 2026-12-09 | developer, food database | Medium | Sodium, iron, calcium and other totals are incomplete lower bounds for most dishes (salt sodium and oil micronutrients unknown). | Get sourced values before using these totals in any target or limit. |
| 2026-12-09 | developer, food database | Medium | IFCT prints 1605 kJ for chicken leg (N001), about twice what its protein and fat give. Blocked from recipes. | Check against another copy of IFCT. |
| 2026-12-09 | developer, exclusions | Medium | The per-meal sodium shares (breakfast 25%, lunch 35%, snack 10%, dinner 30%) in `exclusion_rules.yaml` have no ICMR source. With the 1500 mg/day cap only 15 of 80 dishes pass for hypertension. | Dietitian to confirm or replace the shares. |
| 2026-12-09 | developer, exclusions | Medium | Diet, fasting and allergen lists in `exclusion_rules.yaml` are project rules, not ICMR. Jain, sattvic and fasting practice varies by household. | Owner or dietitian to review before users see results. |
| 2026-12-09 | developer, exclusions | Low | Navratri does not exclude pulses (the spec lists grains and salt only) and vrat seeds (kuttu, rajgira, sama) are not modelled, so amaranth, quinoa and little millet count as grains. No rock-salt (sendha namak) food exists. | Owner to decide; add vrat foods when dishes use them. |
| 2026-12-09 | developer, exclusions | Low | `ExclusionProfile` is separate from `HealthProfile`: HealthProfile has no allergy, fasting, halal, sattvic or pescatarian field. | Merge the two before any endpoint takes a profile. |
| 2026-12-09 | developer, exclusions | Low | Pescatarian allows eggs and dairy; halal cannot check slaughter method (warning only); coconut is not treated as a tree nut. | Owner to confirm. |
| 2026-12-09 | safety-reviewer, exclusions (M1) | Medium | A hypertension user is allowed a dish with an ingredient that has no sodium value; only a "lower bound" warning is added. Matters once salty foods (pickle, papad) are added. | Reject, or require the caller to acknowledge the warning. |
| 2026-12-09 | safety-reviewer, exclusions (M2) | Medium | `ExclusionProfile` has no pregnancy, lactation, child, older-adult or eating-disorder handling. | Merge with `HealthProfile` and route high-risk users to a professional. |
| 2026-12-09 | safety-reviewer, exclusions (L1) | Low | Hing (G019) passes Navratri, Ekadashi, Jain and sattvic although it is often compounded with wheat. Only a gluten allergy catches it. | Owner to decide. |
| 2026-12-09 | safety-reviewer, exclusions (L2) | Low | `meal_slot` is not checked against the dish's own slots, so a wrong slot silently picks the wrong cap. A non-UTF-8 rules file raises `UnicodeDecodeError`, not `RulesError`. | Validate the slot; catch `UnicodeDecodeError`. |
| 2026-12-09 | safety-reviewer, planner (M2) | Medium | The two snack slots each get the 10% sodium share, so per-meal caps add up to 110% of 1500 mg a day. No day-total sodium check. | Split the snack share across both snacks, or add a day check in `finish_day`. |
| 2026-12-09 | safety-reviewer, planner (M3) | Medium | No day-level energy warning: fallback dishes that scale badly give per-meal flags only; a day can total under the 1200/1500 kcal floor. | Warn or fail when the day is over 10% from target or under the floor. |
| 2026-12-09 | safety-reviewer, planner (M4) | Medium | `/api/plan` has no authentication or rate limit; the concurrency limit is per request; one request can make up to 42 sequential Groq calls with no overall deadline. | Real auth, rate limit, `asyncio.timeout` per request, global semaphore. |
| 2026-12-09 | developer, planner | Medium | Peanut, sesame, mustard or soy allergy leaves some slot menus empty (dishes use unspecified oil), and hypertension often leaves no snack (150 mg cap); plans then use poorly scaled dishes or return 422. | Add dishes with a named oil; revisit the snack cap. |
| 2026-12-09 | developer, planner | Medium | Not verified against real Groq: JSON mode and `reasoning_effort` with gpt-oss-120b. The slow test needs `GROQ_API_KEY` exported. | Run `make test-slow` with the key. |
| 2026-12-09 | safety-reviewer, planner (L1-L6) | Low | Unknown sodium passes with a warning; incomplete energy values are treated as exact; no eating-disorder screening; allergen coverage and cross-contamination not stated; vrat flours missing. | Review before launch. |
| 2026-12-09 | developer, retrieval | Medium | Holdout is 10 questions, so one question moves recall@5 by 0.10 (0.80 to 0.90 when IFCT was removed). Tune recall@5 is 0.667 and 7 of 10 RDA tune questions still miss. | Add the owner's 10 holdout questions; run steps 3-5 (row chunks, repeated tables, heading prefix) before relying on the 0.90. |
| 2026-12-09 | developer, retrieval | Medium | The cross-encoder `ms-marco-MiniLM-L-6-v2` is English-only and takes about 800 ms of each search; e5 embeddings are multilingual but the re-rank is not. | Phase 6 (Hindi): choose a multilingual re-ranker and re-run the eval. |
| 2026-12-09 | developer, retrieval | Low | Eval questions were written by the assistant and the holdout was picked by position, but the assistant had already seen the earlier misses. | Owner's own holdout questions replace this. |
