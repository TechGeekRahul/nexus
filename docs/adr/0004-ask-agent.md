# ADR 0004: Ask agent

The ask agent is a LangGraph graph. It classifies the question, retrieves, drafts claims, and checks that every quote is copied from a source the caller was allowed to read. A failed check retrieves once more with every tool and without the time filter. The reply is then `insufficient evidence`.

There is no HTTP route. The API has no authenticated caller yet, and an open route would return document text.

Checkpoints use `AsyncPostgresSaver`. That driver speaks psycopg, so a `postgresql+asyncpg` SQLAlchemy URL is rewritten to `postgresql` before the saver opens. Tests use `InMemorySaver` and do not open Postgres. The checkpointer stores the thread. It does not choose which documents the retrievers may read.
