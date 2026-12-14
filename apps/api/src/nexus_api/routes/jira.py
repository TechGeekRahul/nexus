"""Jira webhook. The signature is checked before the body is parsed."""

from collections.abc import Sequence

import structlog
from fastapi import APIRouter, Request
from fastapi.responses import Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from nexus_api.resources import Resources
from nexus_core.config import get_settings
from nexus_core.connectors.base import InvalidWebhookSignature, WebhookDelivery
from nexus_core.connectors.documents import SourceDocument
from nexus_core.connectors.jira import read_jira_webhook
from nexus_core.db.models import Source
from nexus_core.db.session import create_session_factory
from nexus_core.ingestion import PostgresDocumentStore

router = APIRouter()
log = structlog.get_logger()


def select_jira_source(sources: Sequence[Source], project: str | None) -> Source | None:
    """Pick the Jira source for this project. An ambiguous match is ignored."""
    if project:
        matched = [source for source in sources if source.config_json.get("project") == project]
        if len(matched) == 1:
            return matched[0]
        return None
    if len(sources) == 1:
        return sources[0]
    return None


@router.post("/webhooks/jira")
async def jira_webhook(request: Request) -> Response:
    """Verify the signature, then store the issue or comment."""
    body = await request.body()
    headers = {key: value for key, value in request.headers.items()}
    delivery = WebhookDelivery(body=body, headers=headers)
    secret = get_settings().jira_webhook_secret.get_secret_value()
    try:
        documents = read_jira_webhook(delivery, secret)
    except InvalidWebhookSignature:
        return Response(status_code=401)
    except ValueError:
        return Response(status_code=400)
    resources = request.app.state.resources
    if documents and isinstance(resources, Resources):
        await _persist(resources.engine, documents)
    log.info("jira_webhook", documents=len(documents))
    return Response(status_code=200)


async def _persist(engine: AsyncEngine, documents: tuple[SourceDocument, ...]) -> None:
    factory = create_session_factory(engine)
    async with factory() as session:
        await _store_documents(session, documents)


async def _store_documents(session: AsyncSession, documents: Sequence[SourceDocument]) -> None:
    project = documents[0].metadata.get("project")
    project_key = project if isinstance(project, str) else None
    found = await session.scalars(select(Source).where(Source.type == "jira"))
    source = select_jira_source(list(found.all()), project_key)
    if source is None:
        return
    store = PostgresDocumentStore(session, org_id=source.org_id, source_id=source.id)
    for document in documents:
        await store.upsert(document)
    await session.commit()
