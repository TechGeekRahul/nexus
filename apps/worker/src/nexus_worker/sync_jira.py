"""Sync one Jira source into Postgres."""

import uuid
from datetime import UTC, datetime
from typing import Any

import httpx
import structlog
from sqlalchemy.ext.asyncio import AsyncSession

from nexus_core.config import Settings
from nexus_core.connectors.jira import HttpxJiraTransport, JiraConnector
from nexus_core.connectors.jira.connector import JIRA_STREAMS
from nexus_core.db.models import Source
from nexus_core.db.session import create_db_engine, create_session_factory
from nexus_core.ingestion import PostgresDocumentStore, load_cursors, run_sync

log = structlog.get_logger()


async def sync_jira(ctx: dict[str, Any], source_id: str) -> dict[str, int]:
    """Backfill or resume issues and comments for one Jira project."""
    settings = ctx["settings"]
    if not isinstance(settings, Settings):
        raise RuntimeError("worker settings are missing")
    token = settings.jira_api_token.get_secret_value()
    if not token:
        raise RuntimeError("jira token is not configured")
    if not settings.jira_base_url.strip():
        raise RuntimeError("jira base url is not configured")
    try:
        source_uuid = uuid.UUID(source_id)
    except ValueError:
        raise RuntimeError("jira source id is not a uuid") from None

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
    if source is None or source.type != "jira":
        raise RuntimeError("jira source was not found")
    project = source.config_json.get("project")
    if not isinstance(project, str) or not project:
        raise RuntimeError("jira source config needs a project")
    cursors = await load_cursors(session, source.id)
    store = PostgresDocumentStore(session, org_id=source.org_id, source_id=source.id)
    async with httpx.AsyncClient(timeout=30.0, follow_redirects=False) as client:
        try:
            connector = JiraConnector(
                base_url=settings.jira_base_url,
                email=settings.jira_email,
                api_token=token,
                project=project,
                webhook_secret=settings.jira_webhook_secret.get_secret_value(),
                transport=HttpxJiraTransport(client),
            )
        except ValueError:
            raise RuntimeError("jira source config is invalid") from None
        result = await run_sync(connector, store, streams=JIRA_STREAMS, cursors=cursors)
    source.last_synced_at = datetime.now(UTC)
    await session.commit()
    log.info(
        "jira_sync_finished",
        source_id=str(source.id),
        saved=result.saved,
        content_changed=result.content_changed,
    )
    return {"saved": result.saved, "content_changed": result.content_changed}
