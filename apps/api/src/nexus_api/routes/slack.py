"""Slack Events API webhook."""

from collections.abc import Sequence
from datetime import UTC, datetime

import structlog
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from nexus_api.resources import Resources
from nexus_core.config import get_settings
from nexus_core.connectors.base import InvalidWebhookSignature, WebhookDelivery
from nexus_core.connectors.documents import SourceDocument
from nexus_core.connectors.slack import read_slack_webhook
from nexus_core.db.models import Source
from nexus_core.db.session import create_session_factory
from nexus_core.ingestion import PostgresDocumentStore

router = APIRouter()
log = structlog.get_logger()


def select_slack_source(sources: Sequence[Source], team_id: str | None) -> Source | None:
    """Pick the Slack source for this workspace. An ambiguous match is ignored."""
    if team_id:
        matched = [source for source in sources if source.config_json.get("team_id") == team_id]
        if len(matched) == 1:
            return matched[0]
        return None
    if len(sources) == 1:
        return sources[0]
    return None


@router.post("/webhooks/slack")
async def slack_webhook(request: Request) -> Response:
    """Verify the signature, answer URL verification, and store message events."""
    body = await request.body()
    headers = {key: value for key, value in request.headers.items()}
    delivery = WebhookDelivery(body=body, headers=headers)
    secret = get_settings().slack_signing_secret.get_secret_value()
    try:
        event = read_slack_webhook(delivery, secret, now=datetime.now(UTC))
    except InvalidWebhookSignature:
        return Response(status_code=401)
    except ValueError:
        return Response(status_code=400)
    if event.challenge is not None:
        return JSONResponse({"challenge": event.challenge})
    resources = request.app.state.resources
    if event.documents and isinstance(resources, Resources):
        await _persist(resources.engine, event.team_id, event.documents)
    log.info("slack_webhook", documents=len(event.documents))
    return Response(status_code=200)


async def _persist(
    engine: AsyncEngine,
    team_id: str | None,
    documents: tuple[SourceDocument, ...],
) -> None:
    factory = create_session_factory(engine)
    async with factory() as session:
        await _store_documents(session, team_id, documents)


async def _store_documents(
    session: AsyncSession,
    team_id: str | None,
    documents: Sequence[SourceDocument],
) -> None:
    found = await session.scalars(select(Source).where(Source.type == "slack"))
    source = select_slack_source(list(found.all()), team_id)
    if source is None:
        return
    store = PostgresDocumentStore(session, org_id=source.org_id, source_id=source.id)
    for document in documents:
        await store.upsert(document)
    await session.commit()
