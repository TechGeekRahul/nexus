"""Live ask, decision, and approval callers. Tests replace these on the app."""

import uuid
from typing import Protocol, cast

import structlog
from fastapi import HTTPException, Request

from nexus_api.deps import actor_name
from nexus_api.resources import Resources
from nexus_core.actions.dispatch import GithubDispatcher
from nexus_core.actions.postgres import PostgresActionGate
from nexus_core.actions.read import PendingAction, list_pending_actions, load_held, summary_text
from nexus_core.actions.settle import settle
from nexus_core.agents import AskResult, ask, build_deps
from nexus_core.agents.deps import BoundDecisions, BoundGraph, BoundSearch
from nexus_core.auth import Account
from nexus_core.config import Settings, get_settings
from nexus_core.db.session import create_session_factory
from nexus_core.graph.store import Neo4jGraph
from nexus_core.llm.embeddings import build_embedder
from nexus_core.llm.rerank import build_reranker
from nexus_core.retrieval.decisions import DecisionHit, list_visible_decisions

log = structlog.get_logger()


class Answerer(Protocol):
    async def answer(self, question: str, account: Account) -> AskResult: ...


class DecisionLister(Protocol):
    async def visible(self, account: Account) -> list[DecisionHit]: ...


class Decider(Protocol):
    async def pending(self, account: Account) -> list[PendingAction]: ...

    async def decide(
        self,
        account: Account,
        action_id: uuid.UUID,
        approved: bool,
    ) -> PendingAction: ...


class LiveAnswerer:
    def __init__(self, resources: Resources, settings: Settings) -> None:
        self._resources = resources
        self._settings = settings

    async def answer(self, question: str, account: Account) -> AskResult:
        try:
            return await self._answer(question, account)
        except Exception as exc:
            log.info("ask_unavailable", error_type=type(exc).__name__)
            raise RuntimeError("ask is unavailable") from None

    async def _answer(self, question: str, account: Account) -> AskResult:
        factory = create_session_factory(self._resources.engine)
        graph = Neo4jGraph(self._resources.neo4j)
        async with factory() as session:
            deps = build_deps(
                self._settings,
                searcher=BoundSearch(
                    session,
                    build_embedder(self._settings),
                    build_reranker(self._settings),
                    org_id=account.org_id,
                    principals=account.principals,
                ),
                decisions=BoundDecisions(
                    session,
                    org_id=account.org_id,
                    principals=account.principals,
                ),
                graph=BoundGraph(
                    graph,
                    org_id=account.org_id,
                    principals=account.principals,
                ),
            )
            return await ask(question, deps)


class LiveDecisions:
    def __init__(self, resources: Resources) -> None:
        self._engine = resources.engine

    async def visible(self, account: Account) -> list[DecisionHit]:
        try:
            factory = create_session_factory(self._engine)
            async with factory() as session:
                return await list_visible_decisions(
                    session,
                    org_id=account.org_id,
                    principals=account.principals,
                )
        except Exception as exc:
            log.info("decisions_unavailable", error_type=type(exc).__name__)
            raise RuntimeError("decisions are unavailable") from None


class LiveDecider:
    def __init__(self, resources: Resources, settings: Settings) -> None:
        self._resources = resources
        self._settings = settings

    async def pending(self, account: Account) -> list[PendingAction]:
        try:
            factory = create_session_factory(self._resources.engine)
            async with factory() as session:
                return await list_pending_actions(session, org_id=account.org_id)
        except Exception as exc:
            log.info("actions_unavailable", error_type=type(exc).__name__)
            raise RuntimeError("actions are unavailable") from None

    async def decide(
        self,
        account: Account,
        action_id: uuid.UUID,
        approved: bool,
    ) -> PendingAction:
        try:
            return await self._decide(account, action_id, approved)
        except (LookupError, ValueError):
            raise
        except Exception as exc:
            log.info("actions_unavailable", error_type=type(exc).__name__)
            raise RuntimeError("actions are unavailable") from None

    async def _decide(
        self,
        account: Account,
        action_id: uuid.UUID,
        approved: bool,
    ) -> PendingAction:
        factory = create_session_factory(self._resources.engine)
        poster = GithubDispatcher(self._settings.github_token.get_secret_value())
        async with factory() as session:
            held = await load_held(session, action_id=action_id, org_id=account.org_id)
            if held is None:
                raise LookupError
            status = await settle(
                PostgresActionGate(session),
                poster,
                held,
                approved=approved,
                actor=actor_name(account.email),
            )
        return PendingAction(
            action_id=held.action_id,
            action_type=held.action_type,
            target=held.target,
            status=status,
            summary=summary_text(held.payload),
        )


def answerer_for(request: Request) -> Answerer:
    override = getattr(request.app.state, "answerer", None)
    if override is not None:
        return cast(Answerer, override)
    return LiveAnswerer(_resources(request), get_settings())


def decisions_for(request: Request) -> DecisionLister:
    override = getattr(request.app.state, "decisions", None)
    if override is not None:
        return cast(DecisionLister, override)
    return LiveDecisions(_resources(request))


def decider_for(request: Request) -> Decider:
    override = getattr(request.app.state, "decider", None)
    if override is not None:
        return cast(Decider, override)
    return LiveDecider(_resources(request), get_settings())


def _resources(request: Request) -> Resources:
    resources = request.app.state.resources
    if not isinstance(resources, Resources):
        raise HTTPException(status_code=503, detail="workspace is unavailable")
    return resources
