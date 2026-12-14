COMPOSE = docker compose -f deploy/docker-compose.yml

.PHONY: up down logs lint typecheck test migrate eval fmt observability demo

up:
	$(COMPOSE) up -d --build

observability:
	$(COMPOSE) --profile observability up -d --build

down:
	$(COMPOSE) --profile observability down

logs:
	$(COMPOSE) --profile observability logs -f

lint:
	uv run ruff check .
	uv run ruff format --check .
	cd apps/web && npm run lint

typecheck:
	uv run mypy
	cd apps/web && npm run typecheck

test:
	uv run pytest
	cd apps/web && npm test

migrate:
	uv run --package nexus-core alembic -c packages/nexus_core/alembic.ini upgrade head

eval:
	uv run python -m evals.run_evals

demo:
	uv run python -m nexus_core.demo

fmt:
	uv run ruff format .
