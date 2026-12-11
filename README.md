# NEXUS

Decision and change memory for engineering teams. The repository is built in small steps. Each step leaves lint, types, and tests passing.

## Where things stand

| Step | What landed | Status |
| --- | --- | --- |
| 1 | uv workspace: `nexus-core`, `nexus-api`, `nexus-worker`. Ruff, mypy, pytest, pre-commit | Done |
| 2 | `nexus_core.config.Settings` and `.env.example` | Done |
| 3 | FastAPI `/healthz` and `/readyz`, JSON logs, OpenTelemetry off by default | Next |
| 4 | arq worker | Not started |
| 5 | Alembic migration for pgvector | Not started |
| 6 | Next.js app | Not started |
| 7 | Docker Compose and Makefile | Not started |
| 8 | GitHub Actions | Not started |

`apps/api` and `apps/worker` are installable packages with no service code yet. Shared configuration lives in `packages/nexus_core`.

## Layout

```
apps/api                 FastAPI service (package only)
apps/worker              arq worker (package only)
packages/nexus_core      Shared library
  config/                pydantic-settings
pyproject.toml           Workspace, ruff, mypy, pytest
.env.example             Every NEXUS_ variable
```

## Workflow

Python 3.12 and [uv](https://docs.astral.sh/uv/) are required.

```bash
uv sync --group dev
cp .env.example .env
uv run ruff check .
uv run ruff format --check .
uv run mypy
uv run pytest
```

`uv run ruff format .` rewrites formatting. `uv run pre-commit install` runs the same checks on commit.

Settings read `NEXUS_` variables, then `.env`. A missing `.env` is fine: the defaults in `Settings` match `.env.example`. Secret fields use `SecretStr`, so their values do not appear in `repr`. OpenTelemetry and Langfuse default to off.

Copy `.env.example` when you need a local override. Do not commit `.env`.
