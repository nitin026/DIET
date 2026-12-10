.PHONY: dev test test-fast test-slow lint eval index migrate

dev:
	uv run uvicorn backend.main:app --reload

test:
	uv run pytest --cov --cov-report=term-missing

test-slow:
	uv run pytest -m slow -q

# Keep in step with FALLBACK in .claude/hooks/post_edit.py
test-fast:
	uv run pytest tests/unit tests/safety -q -x

lint:
	uv run ruff check .
	uv run ruff format --check .
	uv run mypy backend
	uv run mypy --strict backend/services

index:
	uv run python scripts/build_rag_index.py

eval:
	uv run python -m evals

migrate:
	uv run alembic upgrade head
