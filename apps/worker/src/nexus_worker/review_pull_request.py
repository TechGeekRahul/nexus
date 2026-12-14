"""Draft a pull-request comment and, after approval, post that same comment."""

import uuid
from datetime import UTC, datetime
from typing import Any

import structlog

from nexus_core.actions.github_comment import GithubCommentPoster
from nexus_core.actions.postgres import PostgresActionGate
from nexus_core.agents.checkpoint import open_checkpointer
from nexus_core.agents.impact import (
    ChangeRequest,
    GraphNeighbours,
    ImpactDeps,
    resume_change,
    review_change,
)
from nexus_core.config import Settings
from nexus_core.db.models import Source
from nexus_core.db.session import create_db_engine, create_session_factory
from nexus_core.graph import Neo4jGraph
from nexus_core.graph.model import GraphNeighbor, GraphNode

log = structlog.get_logger()


async def review_pull_request(
    ctx: dict[str, Any],
    source_id: str,
    pull_number: int,
    paths: list[str] | None = None,
) -> dict[str, str]:
    """Create a pending comment for one GitHub source. Nothing is posted."""
    settings = _settings(ctx)
    files = _paths(paths)
    number = _pull_number(pull_number)
    source_uuid = _source_id(source_id)
    return await _review(settings, source_uuid, number, files)


async def resume_pull_request(
    ctx: dict[str, Any],
    thread_id: str,
    approved: bool,
    actor: str,
) -> dict[str, str]:
    """Approve or reject a pending comment. A rejection does not call GitHub."""
    settings = _settings(ctx)
    if not isinstance(approved, bool):
        raise RuntimeError("approval is invalid")
    if not isinstance(actor, str):
        raise RuntimeError("actor is invalid")
    if approved and not settings.github_token.get_secret_value():
        raise RuntimeError("github token is not configured")
    thread = _thread_id(thread_id)
    return await _resume(settings, thread, approved, actor)


async def _review(
    settings: Settings,
    source_id: uuid.UUID,
    pull_number: int,
    paths: list[str],
) -> dict[str, str]:
    engine = create_db_engine(settings.database_url)
    graph: Neo4jGraph | None = None
    try:
        factory = create_session_factory(engine)
        async with factory() as session:
            source = await session.get(Source, source_id)
            org_id, owner, repo = _repository(source)
            await session.commit()
            graph = Neo4jGraph.connect(settings)
            moment = datetime.now(UTC)
            deps = ImpactDeps(
                neighbours=GraphNeighbours(graph, org_id, moment),
                gate=PostgresActionGate(session),
                poster=_HeldPoster(),
                as_of=moment,
            )
            async with open_checkpointer(settings.database_url) as saver:
                result = await review_change(
                    ChangeRequest(
                        org_id=org_id,
                        principals=(f"github:repo:{owner}/{repo}",),
                        owner=owner,
                        repo=repo,
                        pull_number=pull_number,
                        paths=tuple(paths),
                    ),
                    deps,
                    checkpointer=saver,
                    thread_id=str(uuid.uuid4()),
                )
        log.info(
            "pull_review_pending",
            source_id=str(source_id),
            action_id=str(result.action_id or ""),
            status=result.status,
        )
        return _public(result.action_id, result.thread_id, result.status)
    finally:
        if graph is not None:
            await graph.close()
        await engine.dispose()


async def _resume(
    settings: Settings,
    thread_id: str,
    approved: bool,
    actor: str,
) -> dict[str, str]:
    engine = create_db_engine(settings.database_url)
    try:
        factory = create_session_factory(engine)
        async with factory() as session:
            deps = ImpactDeps(
                neighbours=_SilentReader(),
                gate=PostgresActionGate(session),
                poster=GithubCommentPoster(settings.github_token.get_secret_value()),
                as_of=datetime.now(UTC),
            )
            async with open_checkpointer(settings.database_url) as saver:
                result = await resume_change(
                    deps,
                    checkpointer=saver,
                    thread_id=thread_id,
                    approved=approved,
                    actor=actor,
                )
        log.info(
            "pull_review_decided",
            action_id=str(result.action_id or ""),
            status=result.status,
            posted=result.posted,
        )
        return _public(result.action_id, result.thread_id, result.status)
    finally:
        await engine.dispose()


def _settings(ctx: dict[str, Any]) -> Settings:
    settings = ctx["settings"]
    if not isinstance(settings, Settings):
        raise RuntimeError("worker settings are missing")
    return settings


def _paths(paths: list[str] | None) -> list[str]:
    if paths is None:
        return []
    if not isinstance(paths, list) or any(not isinstance(item, str) for item in paths):
        raise RuntimeError("pull paths are invalid")
    return paths


def _pull_number(pull_number: int) -> int:
    if isinstance(pull_number, bool) or not isinstance(pull_number, int) or pull_number < 1:
        raise RuntimeError("pull number is invalid")
    return pull_number


def _source_id(source_id: str) -> uuid.UUID:
    try:
        return uuid.UUID(source_id)
    except ValueError:
        raise RuntimeError("source id is not a uuid") from None


def _thread_id(thread_id: str) -> str:
    try:
        uuid.UUID(thread_id)
    except ValueError:
        raise RuntimeError("thread id is not a uuid") from None
    return thread_id


def _repository(source: Source | None) -> tuple[uuid.UUID, str, str]:
    if source is None or source.type != "github":
        raise RuntimeError("github source was not found")
    owner = source.config_json.get("owner")
    repo = source.config_json.get("repo")
    if not isinstance(owner, str) or not isinstance(repo, str) or not owner or not repo:
        raise RuntimeError("github source config needs owner and repo")
    return source.org_id, owner, repo


def _public(action_id: uuid.UUID | None, thread_id: str, status: str) -> dict[str, str]:
    return {
        "action_id": "" if action_id is None else str(action_id),
        "thread_id": thread_id,
        "status": status,
    }


class _HeldPoster:
    """The draft job has no approval, so it cannot post."""

    async def post(self, *, owner: str, repo: str, pull_number: int, body: str) -> None:
        raise RuntimeError("github comment was not approved")


class _SilentReader:
    """Resume does not read the graph again. The drafted comment is already stored."""

    async def read(self, node: GraphNode, principals: tuple[str, ...]) -> list[GraphNeighbor]:
        return []
