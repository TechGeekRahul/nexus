# NEXUS

Decision and change memory for engineering teams. The repository is built in reviewable steps. Each step leaves lint, types, and tests passing.

## Where things stand

| Step | What landed | Status |
| --- | --- | --- |
| 1 | uv workspace: `nexus-core`, `nexus-api`, `nexus-worker`. Ruff, mypy, pytest, pre-commit | Done |
| 2 | `nexus_core.config.Settings` and `.env.example` | Done |
| 3 | FastAPI `/healthz` and `/readyz`, JSON logs, OpenTelemetry off by default | Done |
| 4 | arq worker | Done |
| 5 | Alembic migration for pgvector | Done |
| 6 | Next.js app | Done |
| 7 | Docker Compose and Makefile | Done |
| 8 | GitHub Actions | Done |
| 9 | Postgres tables for documents, chunks, decisions, actions, and the audit log | Done |
| 10 | Connector contract: normalized documents, resume cursors, webhook signatures | Done |
| 11 | GitHub connector: webhook documents and issue sync | Done |
| 12 | Document upserts, full GitHub sync, and the worker job | Done |
| 13 | Slack connector: event webhook, channel history, and thread replies | Done |
| 14 | Chunking, embeddings, and hybrid retrieval | Done |
| 15 | Temporal graph projection for documents | Done |
| 16 | Decision extraction for issues, pull requests, and threads | Done |
| 17 | Cited ask agent over search, the graph, and decisions | Done |
| 18 | Approval-gated change-impact review for a pull request | Done |
| 19 | Incident timeline with an approval-gated GitHub issue | Done |
| 20 | Login and pages for questions, decisions, and approvals | Done |
| 21 | Labelled-question scorecard that fails when quality drops | Done |
| 22 | Safety checks that stop untrusted text from steering a reply | Done |
| 23 | Replayable sample project and Slack export | Done |
| 24 | Jira issues, comments, and signed webhooks | Done |

The API serves liveness and readiness. The worker runs background jobs through arq. The web app signs in and then asks questions, reads decisions, and approves pending comments. Shared configuration, logging, and migrations live in `packages/nexus_core`. Redis stays below 6 because that is what arq 0.28 supports. Migrations create the `vector` extension and the relational tables. Docker Compose runs that stack. Langfuse is a separate profile and does not start with `make up`. GitHub Actions runs the Python and web checks on every pull request and on pushes to `main`. The second migration creates the relational tables. `chunks.embedding` is `vector(768)`, matching the default local embedding model. Neo4j is not in that migration. Connectors yield `SourceDocument` values and a cursor to store after each one is saved. `content_hash` covers kind, title, and body, so an unchanged document can skip re-embedding. GitHub and Slack webhook signatures are checked before the body is read as content. The GitHub connector maps issues, pull requests, reviews, comments, commits, and discussions from verified webhooks. A full sync also lists those streams and writes each document before saving its cursor. Pull requests inside the issues list are skipped, and their reviews are read from the pull itself. A `Retry-After` shorter than a minute is waited out; a longer one stops the job after the last committed cursor. `NEXUS_GITHUB_TOKEN` is the token that sync uses. A source row's `config_json` carries `owner` and `repo`. The worker job is `sync_github`. The Slack connector reads public and private channels, then the replies on each thread. History is newest first, and the cursor stays on the current page until that page and its replies are saved. `NEXUS_SLACK_BOT_TOKEN` is the token that sync uses. `NEXUS_SLACK_SIGNING_SECRET` checks Events API deliveries at `POST /webhooks/slack` before the body is parsed. A Slack source row's `config_json` carries `team_id` and, optionally, `channels`. The worker job is `sync_slack`. Changed documents are split into chunks and embedded with the `nexus-embed` model. Unchanged text is not embedded again, and a deleted document loses its chunks. Hybrid search reads pgvector and full text inside the caller's ACL, fuses the two lists with reciprocal rank fusion, then reranks with `nexus-rerank`. The worker job is `index_source`. Text sent to a non-Ollama model is redacted first. Documents also project onto the temporal graph: people, repositories, issues, pull requests, commits, and threads. Each edge keeps a validity interval and the document ids that support it. A deleted document closes an edge only when it is the last evidence. The worker job is `project_source`. See `docs/adr/0002-temporal-graph.md`. Issues, pull requests, discussions, and Slack threads are then read for decisions. A cheap model decides whether a conversation contains one. A smart model returns a schema, and a decision is stored only when its quote appears in the conversation. The same statement is not inserted twice. A newer decision can mark an older one superseded. The worker job is `extract_decisions`. See `docs/adr/0003-decision-extraction.md`. A question is answered by the ask agent. It chooses search, the temporal graph, and decision lookup, then keeps a reply only when each quote is copied from evidence the caller is allowed to read. If that check fails, it retrieves once more and otherwise says the evidence is insufficient. A signed-in person posts that question to `POST /ask`. See `docs/adr/0004-ask-agent.md`. A pull request can be reviewed by `review_pull_request`. The comment lists graph neighbours the caller can read and does not copy the pull request text. It stays `pending_approval` until `resume_pull_request` is approved, and only then is it posted to GitHub. See `docs/adr/0005-change-impact.md`. An incident window is reported by the timeline agent. Events stay inside the caller's ACL, and a hypothesis is kept only when its quotes are copied from those events. The search text is not copied into the report. A GitHub issue for that report stays `pending_approval` until it is resumed. The worker job `incident_timeline` returns counts only. See `docs/adr/0006-incident-timeline.md`. Sign-in is an email and password for the deployment administrator. The session cookie is httpOnly, and each request loads that account so questions and decisions stay inside its principals. Approval sends only the decision, and the posted text is the text already stored. See `docs/adr/0007-login.md`. Labelled questions in `evals/datasets/qa.jsonl` are graded by the ask agent. Citation accuracy and abstention must stay at or above `evals/thresholds.yaml`, and the command exits 1 when they do not. See `docs/adr/0008-question-scorecard.md`. Untrusted text is sealed so it cannot close its own data block. A reply that follows an instruction from that text is dropped unless the cited quote already contains the instruction. Private keys, Slack webhook URLs, and passwords in URLs are redacted with emails and tokens before an external model sees them. See `docs/adr/0009-untrusted-text.md`. `deploy/demo` is a frozen sample project and a Slack export that cites its issue and pull request, so `make demo` replays the same documents without a token. See `docs/adr/0010-demo-corpus.md`. Jira projects sync through `POST /rest/api/3/search/jql`, and a webhook is stored only after `X-Hub-Signature` matches. See `docs/adr/0011-jira.md`.

## Layout

```
apps/api                 FastAPI service
  /healthz               process is up
  /readyz                Postgres, Neo4j, and Redis
  /auth/login            session cookie
  /ask                   cited answer for the signed-in account
  /decisions             decisions that account can read
  /actions               pending comments and issues
apps/web                 Next.js login, ask, decisions, and approvals
apps/worker              arq worker
  queue                  NEXUS_REDIS_QUEUE_NAME (default nexus:arq)
  health key             {queue}:health-check, refreshed every 10 seconds
packages/nexus_core      Shared library
  config/                pydantic-settings
  observability/         JSON logs and optional OTLP export
  db/                    Relational models and Alembic revisions
  connectors/            Document contract, webhook signatures, GitHub, Slack, and Jira
  ingestion/             Upserts, cursors, chunking, and indexing
  retrieval/             Hybrid search with ACL filters
  graph/                 Temporal projection and the Neo4j writer
  extraction/            Decision candidates, schema extraction, and supersession
  actions/               Approval gate before an external post
  auth/                  Passwords, sessions, and the administrator account
  agents/                Ask, change impact, and incident timeline
  llm/                   Embeddings, reranking, and versioned prompts
  guardrails/            Redaction, untrusted fences, and output checks
evals/                   Labelled questions, thresholds, and the scorecard
docs/adr/                Schema, graph, and extraction notes
deploy/                  Docker Compose, Dockerfiles, and the demo corpus
.github/workflows/ci.yml Lint, types, and tests
Makefile                 up, down, lint, test, migrate, eval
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

Run the API with the dependencies from `.env`:

```bash
uv run --package nexus-api uvicorn nexus_api.main:app --host 127.0.0.1 --port 8000
```

`/healthz` returns `{"status":"ok"}` when the process is up. `/readyz` returns 200 only when Postgres, Neo4j, and Redis all answer. A failed check reports the exception type, not the exception text. Logs are JSON on stderr. Set `NEXUS_OTEL_ENABLED=true` to export traces and metrics to `NEXUS_OTEL_EXPORTER_OTLP_ENDPOINT`.

Run the worker against the same Redis URL:

```bash
uv run --package nexus-worker arq nexus_worker.settings.WorkerSettings
```

The worker writes `{queue}:health-check` every 10 seconds. That key expires one second later, so a missing key means the process is not running. Check it with:

```bash
uv run --package nexus-worker python -m nexus_worker.healthcheck
```

The command exits 0 when the key is present and 1 when it is not. Redis has to be running for both commands. The included jobs are `ping`, which returns `pong`, plus `sync_github`, `sync_slack`, `index_source`, `project_source`, `extract_decisions`, `review_pull_request`, `resume_pull_request`, and `incident_timeline`.

Apply migrations with the database URL from settings:

```bash
uv run --package nexus-core alembic -c packages/nexus_core/alembic.ini upgrade head
```

Postgres has to be running, and the database role needs permission to create extensions. The image used later is `pgvector/pgvector:pg16`, which provides the `vector` extension. The same command creates the application tables. Preview the SQL without a database connection:

```bash
uv run --package nexus-core alembic -c packages/nexus_core/alembic.ini upgrade head --sql
```

Run the web app:

```bash
cd apps/web
npm install
npm run dev
```

It serves http://localhost:3000. Sign in at `/login`. Set `NEXUS_ADMIN_EMAIL`, `NEXUS_ADMIN_PASSWORD`, and `NEXUS_ADMIN_PRINCIPALS` before starting the API. The API creates that account on startup when the database is up. `NEXUS_ADMIN_PRINCIPALS` is the ACL the account can read, for example `github:repo:owner/name`. The page calls the API at `NEXT_PUBLIC_API_URL`, or `http://localhost:8000` when that variable is unset. Set the variable in `apps/web/.env.local`. Web checks are separate from the Python workspace:

```bash
cd apps/web
npm run lint
npm run typecheck
npm test
```

Docker and GNU Make run the full stack. `make up` builds and starts Postgres with pgvector, Neo4j, Redis, the API, the worker, and the web app. It does not start Langfuse.

```bash
make up
make logs
make migrate
make down
```

Published ports are 5432, 7474, 7687, 6379, 8000, and 3000. Inside the containers, the API and worker use the service hostnames `postgres`, `neo4j`, and `redis`. The web page still calls `http://localhost:8000`, because the browser runs on the host. Ollama on the host is reached at `host.docker.internal`.

`make lint`, `make typecheck`, and `make test` run the Python checks and the web checks. `make eval` grades the labelled questions and writes `evals/reports/<timestamp>.md`. It exits 1 when a score is below `evals/thresholds.yaml`. `make demo` loads the frozen sample and prints how many documents it contains.

Langfuse uses its own Postgres, Redis, ClickHouse, and MinIO. The UI is at http://localhost:3001. MinIO is at http://127.0.0.1:9090. Those ports do not overlap the NEXUS services, and the Langfuse database is not the NEXUS database.

```bash
make observability
```

GitHub Actions runs `.github/workflows/ci.yml` on pull requests and on pushes to `main`. The Python job uses uv 0.11.16 and Python 3.12. The web job uses Node 22. Both jobs run the same checks as `make lint`, `make typecheck`, and `make test`. The workflow does not start Docker. The Python job also runs the labelled-question scorecard.
