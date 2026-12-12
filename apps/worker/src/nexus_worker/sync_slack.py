"""Sync one Slack source into Postgres."""

import uuid
from datetime import UTC, datetime
from typing import Any

import httpx
import structlog
from sqlalchemy.ext.asyncio import AsyncSession

from nexus_core.config import Settings
from nexus_core.connectors.slack import HttpxSlackTransport, SlackConnector
from nexus_core.db.models import Source
from nexus_core.db.session import create_db_engine, create_session_factory
from nexus_core.ingestion import PostgresDocumentStore, load_cursors, run_sync

log = structlog.get_logger()


async def sync_slack(ctx: dict[str, Any], source_id: str) -> dict[str, int]:
    """Backfill or resume every configured Slack channel for one source row."""
    settings = ctx["settings"]
    if not isinstance(settings, Settings):
        raise RuntimeError("worker settings are missing")
    token = settings.slack_bot_token.get_secret_value()
    if not token:
        raise RuntimeError("slack token is not configured")
    try:
        source_uuid = uuid.UUID(source_id)
    except ValueError:
        raise RuntimeError("slack source id is not a uuid") from None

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
    if source is None or source.type != "slack":
        raise RuntimeError("slack source was not found")
    team_id = source.config_json.get("team_id")
    if not isinstance(team_id, str) or not team_id:
        raise RuntimeError("slack source config needs a team id")
    channels = _configured_channels(source.config_json.get("channels"))
    cursors = await load_cursors(session, source.id)
    store = PostgresDocumentStore(session, org_id=source.org_id, source_id=source.id)
    async with httpx.AsyncClient(timeout=30.0, follow_redirects=False) as client:
        try:
            connector = SlackConnector(
                token=token,
                signing_secret=settings.slack_signing_secret.get_secret_value(),
                transport=HttpxSlackTransport(client),
                channels=channels or (),
            )
        except ValueError:
            raise RuntimeError("slack channel id is invalid") from None
        if channels is None:
            channel_ids = await connector.list_channels()
        else:
            channel_ids = list(channels)
        result = await run_sync(
            connector,
            store,
            streams=[f"channel:{channel}" for channel in channel_ids],
            cursors=cursors,
        )
    source.last_synced_at = datetime.now(UTC)
    await session.commit()
    log.info(
        "slack_sync_finished",
        source_id=str(source.id),
        saved=result.saved,
        content_changed=result.content_changed,
    )
    return {"saved": result.saved, "content_changed": result.content_changed}


def _configured_channels(value: object) -> tuple[str, ...] | None:
    """Return configured channel ids. ``None`` means the token should list them."""
    if value is None:
        return None
    if not isinstance(value, list) or not all(isinstance(item, str) and item for item in value):
        raise RuntimeError("slack source channels must be a list of ids")
    return tuple(value)
