# NEXUS

Your organization's memory. Your team's intelligence.

NEXUS keeps the decisions, discussions, and code changes a team has already made, then answers questions with a citation. Nothing is posted to GitHub until a person approves it.

## Run the app

You need [Docker Desktop](https://www.docker.com/products/docker-desktop/). The first start also needs [uv](https://docs.astral.sh/uv/) on the host, because migrations run from there. Python 3.12 comes with uv.

### 1. Set an administrator

From the repository root:

```bash
cp .env.example .env
```

On PowerShell:

```powershell
Copy-Item .env.example .env
```

Edit `.env` and set:

- `NEXUS_ADMIN_EMAIL`
- `NEXUS_ADMIN_PASSWORD`
- `NEXUS_ADMIN_PRINCIPALS`, for example `github:repo:owner/name`

`org:*` only matches documents that literally carry that principal. It does not mean "everything".

Docker Compose reads those three values from the shell, not from the `.env` file. In the same terminal, before you start the stack:

```powershell
$env:NEXUS_ADMIN_EMAIL = "you@example.com"
$env:NEXUS_ADMIN_PASSWORD = "choose-a-long-password"
$env:NEXUS_ADMIN_PRINCIPALS = "github:repo:owner/name"
```

```bash
export NEXUS_ADMIN_EMAIL=you@example.com
export NEXUS_ADMIN_PASSWORD=choose-a-long-password
export NEXUS_ADMIN_PRINCIPALS=github:repo:owner/name
```



### 2. Start the stack

```bash
make up
make migrate
```

Without Make:

```bash
docker compose -f deploy/docker-compose.yml up -d --build
uv run --package nexus-core alembic -c packages/nexus_core/alembic.ini upgrade head
```

`make up` starts Postgres, Neo4j, Redis, the API, the worker, and the web app. It does not start Langfuse.

### 3. Open it


| What          | Where                                                          |
| ------------- | -------------------------------------------------------------- |
| Web app       | [http://localhost:3000](http://localhost:3000)                 |
| API liveness  | [http://localhost:8000/healthz](http://localhost:8000/healthz) |
| API readiness | [http://localhost:8000/readyz](http://localhost:8000/readyz)   |
| Neo4j browser | [http://localhost:7474](http://localhost:7474)                 |


Sign in at [http://localhost:3000/login](http://localhost:3000/login) with the administrator email and password. Then use Ask, Decisions, and Approvals.

`/healthz` means the API process is up. `/readyz` returns 200 only when Postgres, Neo4j, and Redis all answer.

### 4. Stop it

```bash
make down
```

Logs:

```bash
make logs
```



### Answers need a local model

The default models are Ollama on the host, at [http://localhost:11434](http://localhost:11434):

- `llama3.2` for fast steps
- `llama3.1` for answers and extraction
- `nomic-embed-text` for embeddings
- `bge-reranker-v2-m3` for reranking

Inside Docker, the API and worker call the host at `host.docker.internal:11434`. Pull those models in Ollama before you ask a question. The pages still load without Ollama. An answer fails until a model is reachable.

Connector tokens stay empty until you fill them in. Export `NEXUS_GITHUB_TOKEN`, `NEXUS_SLACK_BOT_TOKEN`, or the `NEXUS_JIRA_*` values in the same shell you use for `make up`.

## What you can run without Docker

These commands do not start the website. They check the code and the frozen demo.

```bash
uv sync --group dev
uv run python -m nexus_core.demo
uv run pytest
uv run python -m evals.run_evals
```

`make demo` prints how many sample documents loaded. It should look like `repo=nexus-demo/billing github=3 slack=2`.

`make eval` grades the labelled questions and writes `evals/reports/<timestamp>.md`. It exits 1 when a score is below `evals/thresholds.yaml`.

## Using the app

```mermaid
flowchart LR
  signIn[Sign in] --> ask[Ask a question]
  signIn --> decisions[Read decisions]
  signIn --> approvals[Open approvals]
  ask --> cited[Cited answer, or insufficient evidence]
  approvals --> choice[Approve or reject]
  choice --> posted[GitHub comment or issue is posted]
```



The approve button sends only "approved" or "rejected". The text that gets posted is the text already stored. A reject does not call GitHub.

## How a source becomes an answer

```mermaid
flowchart TD
  sources[GitHub, Slack, and Jira] --> sync[Sync and webhooks]
  sync --> documents[Documents]
  documents --> search[Chunks, search, and rerank]
  documents --> temporal[Temporal graph]
  documents --> extracted[Decisions with quotes]
  search --> answer[Ask agent]
  temporal --> answer
  extracted --> answer
  answer --> cited[Reply with citations]
```



Search, the graph, and decisions are filtered by the signed-in person's principals before any text reaches the model. A quote is kept only when it was copied from that evidence.

## Approval before a post

```mermaid
flowchart LR
  draft[Change-impact comment or incident issue] --> held[pending approval]
  held --> person[A person decides]
  person --> posted[Posted with the stored text]
```



A pull-request webhook does not start this draft by itself. Run the review job, then approve it in the app. An incident report can hold a GitHub issue the same way.

## Pages and routes


| Page      | Route        | What it does                              |
| --------- | ------------ | ----------------------------------------- |
| Sign in   | `/login`     | Email and password for the administrator  |
| Ask       | `/ask`       | Question in, cited answer out             |
| Decisions | `/decisions` | Decisions that account is allowed to read |
| Approvals | `/approvals` | Pending GitHub comments and issues        |


The matching API routes are `POST /auth/login`, `POST /ask`, `GET /decisions`, and `GET /actions`. Webhooks are `POST /webhooks/slack` and `POST /webhooks/jira`.

Worker jobs: `sync_github`, `sync_slack`, `sync_jira`, `index_source`, `project_source`, `extract_decisions`, `review_pull_request`, `resume_pull_request`, and `incident_timeline`.

## Checks

```bash
make lint
make typecheck
make test
```

GitHub Actions runs the same Python and web checks, plus the question scorecard. It does not start Docker.

Langfuse is optional:

```bash
make observability
```

That UI is [http://localhost:3001](http://localhost:3001). It is a separate database from NEXUS.

## Layout

```
apps/api                 FastAPI service
apps/web                 Next.js login, ask, decisions, and approvals
apps/worker              arq background jobs
packages/nexus_core      Shared library: sync, search, graph, agents
evals/                   Labelled questions and the scorecard
deploy/                  Docker Compose, Dockerfiles, and the demo corpus
docs/adr/                Short design notes
```

Design notes:

- [0002](docs/adr/0002-temporal-graph.md) graph projection
- [0003](docs/adr/0003-decision-extraction.md) decision extraction
- [0004](docs/adr/0004-ask-agent.md) cited answers
- [0005](docs/adr/0005-change-impact.md) change-impact review
- [0006](docs/adr/0006-incident-timeline.md) incident timeline
- [0007](docs/adr/0007-login.md) login and pages
- [0008](docs/adr/0008-question-scorecard.md) scorecard
- [0009](docs/adr/0009-untrusted-text.md) untrusted text
- [0010](docs/adr/0010-demo-corpus.md) demo corpus
- [0011](docs/adr/0011-jira.md) Jira



## What has been built


| Step | What landed                                       | Status |
| ---- | ------------------------------------------------- | ------ |
| 1    | uv workspace, ruff, mypy, pytest                  | Done   |
| 2    | Settings and `.env.example`                       | Done   |
| 3    | `/healthz`, `/readyz`, JSON logs                  | Done   |
| 4    | arq worker                                        | Done   |
| 5    | Alembic migration for pgvector                    | Done   |
| 6    | Next.js app                                       | Done   |
| 7    | Docker Compose and Makefile                       | Done   |
| 8    | GitHub Actions                                    | Done   |
| 9    | Postgres tables                                   | Done   |
| 10   | Connector contract and webhook signatures         | Done   |
| 11   | GitHub connector                                  | Done   |
| 12   | Document upserts and GitHub sync                  | Done   |
| 13   | Slack connector                                   | Done   |
| 14   | Chunking, embeddings, and hybrid retrieval        | Done   |
| 15   | Temporal graph                                    | Done   |
| 16   | Decision extraction                               | Done   |
| 17   | Cited ask agent                                   | Done   |
| 18   | Approval-gated change-impact review               | Done   |
| 19   | Incident timeline and approval-gated issue        | Done   |
| 20   | Login and the ask, decisions, and approvals pages | Done   |
| 21   | Labelled-question scorecard                       | Done   |
| 22   | Safety checks on untrusted text                   | Done   |
| 23   | Replayable sample project and Slack export        | Done   |
| 24   | Jira issues, comments, and signed webhooks        | Done   |


