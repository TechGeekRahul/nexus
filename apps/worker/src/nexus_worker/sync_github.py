"""Sync one GitHub source into Postgres."""

import uuid
from datetime import UTC, datetime
from typing import Any

import httpx
import structlog
from sqlalchemy.ext.asyncio import AsyncSession

from nexus_core.config import Settings
from nexus_core.connectors.github import HttpxGithubTransport
from nexus_core.connectors.github.connector import GITHUB_STREAMS, GithubConnector
from nexus_core.db.models import Source
from nexus_core.db.session import create_db_engine, create_session_factory
from nexus_core.ingestion import PostgresDocumentStore, load_cursors, run_sync

log = structlog.get_logger()


async def sync_github(ctx: dict[str, Any], source_id: str) -> dict[str, int]:
    """Backfill or resume every GitHub stream for one source row."""
    settings = ctx["settings"]
    if not isinstance(settings, Settings):
        raise RuntimeError("worker settings are missing")
    token = settings.github_token.get_secret_value()
    if not token:
        raise RuntimeError("github token is not configured")
    try:
        source_uuid = uuid.UUID(source_id)
    except ValueError:
        raise RuntimeError("github source id is not a uuid") from None

    engine = create_db_engine(settings.database_url)
    try:
        factory = create_session_factory(engine)
        async with factory() as session:
            return await _sync_source(session, settings, source_uuid, token)
    finally:
        await engine.dispose()


async def _sync_source(
    session: AsyncSession,
    settings: Settings,
    source_id: uuid.UUID,
    token: str,
) -> dict[str, int]:
    source = await session.get(Source, source_id)
    if source is None or source.type != "github":
        raise RuntimeError("github source was not found")
    owner = source.config_json.get("owner")
    repo = source.config_json.get("repo")
    if not isinstance(owner, str) or not isinstance(repo, str) or not owner or not repo:
        raise RuntimeError("github source config needs owner and repo")
    cursors = await load_cursors(session, source.id)
    store = PostgresDocumentStore(session, org_id=source.org_id, source_id=source.id)
    async with httpx.AsyncClient(timeout=30.0, follow_redirects=False) as client:
        connector = GithubConnector(
            owner=owner,
            repo=repo,
            token=token,
            webhook_secret=settings.github_webhook_secret.get_secret_value(),
            transport=HttpxGithubTransport(client),
        )
        result = await run_sync(
            connector,
            store,
            streams=GITHUB_STREAMS,
            cursors=cursors,
        )
    source.last_synced_at = datetime.now(UTC)
    await session.commit()
    log.info(
        "github_sync_finished",
        source_id=str(source.id),
        saved=result.saved,
        content_changed=result.content_changed,
    )
    return {"saved": result.saved, "content_changed": result.content_changed}
