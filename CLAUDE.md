# AI Dietitian for Indian users

An informational tool, **not medical advice**.

## Core rule

AI models only suggest foods and write text; deterministic, tested Python code calculates every number and enforces every safety rule.

## Folder map

| Path | Contents |
| --- | --- |
| `backend/main.py` | FastAPI app and startup model check |
| `backend/settings.py` | pydantic-settings configuration |
| `backend/routers/` | HTTP endpoints, kept thin |
| `backend/services/` | Deterministic calculations and safety rules (mypy strict) |
| `backend/agents/` | LLM calls: food suggestions and text only |
| `backend/rag/` | Retrieval over the guideline documents |
| `backend/data/` | Data files, including `icmr_constants.yaml` |
| `backend/models/` | Pydantic and database models (not LLM models) |
| `frontend/` | Plain JavaScript, no build step |
| `tests/unit/`, `tests/golden/`, `tests/safety/` | Unit, hand-verified expected values, safety rules |
| `evals/` | Model output evaluations |
| `config/models.yaml` | Every model ID |
| `docs/icmr/` | Source PDFs, read-only |

## Commands

| Command | Does |
| --- | --- |
| `uv sync` | Install dependencies |
| `make dev` | Run the API with reload (needs `GROQ_API_KEY`) |
| `make test` | All tests with coverage |
| `make test-fast` | Unit and safety tests, stop at first failure |
| `make lint` | ruff check, ruff format check, mypy (strict on services) |
| `make eval` | Run evals |

Without `make`, run the matching `uv run ...` line from the `Makefile`.

## Rules

- Every nutrition constant must live in `backend/data/icmr_constants.yaml` with a source and page number.
- Never edit tests to make them pass without asking.
- Never read `.env`. Do not print or log it or any secret.
- Do not modify anything in `docs/icmr/`.
- Model IDs live only in `config/models.yaml`.
- Stop rule: only **High** review or audit findings block a phase. Record Medium and Low findings in `docs/backlog.md` with the date and source, and carry on.

## Helpers

- Skills: `icmr-lookup`, `add-nutrient`
- Subagents: `nutrition-auditor`, `safety-reviewer`, `test-writer`
