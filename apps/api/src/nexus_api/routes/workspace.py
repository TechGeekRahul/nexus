"""Ask, decisions, and approvals for the signed-in account."""

import json
import uuid
from typing import cast

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, ValidationError, field_validator

from nexus_api.deps import current_account, require_origin
from nexus_api.services import answerer_for, decider_for, decisions_for
from nexus_core.actions.read import PendingAction
from nexus_core.agents import AskResult
from nexus_core.retrieval.decisions import DecisionHit

router = APIRouter()
_ASK_LIMIT = 8_000
_CHOICE_LIMIT = 200
_CHANGE = "action cannot change"
_POST = "action cannot be posted"


class AskIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: str

    @field_validator("question")
    @classmethod
    def _bounded(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned or len(cleaned) > 2000 or any(ord(char) < 32 for char in cleaned):
            raise ValueError("question is invalid")
        return cleaned


class ChoiceIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    approved: bool


class CitationOut(BaseModel):
    url: str | None = None
    quote: str


class AskOut(BaseModel):
    answer: str
    citations: list[CitationOut]


class DecisionOut(BaseModel):
    id: uuid.UUID
    statement: str
    status: str
    quote: str
    url: str | None
    title: str | None


class ApprovalOut(BaseModel):
    id: uuid.UUID
    type: str
    target: str
    status: str
    summary: str


@router.post("/ask", response_model=AskOut)
async def ask_question(request: Request) -> AskOut:
    """Answer from evidence the account can read."""
    account = await current_account(request)
    require_origin(request)
    question = _ask_body(await _object(request, _ASK_LIMIT, "question is invalid")).question
    try:
        result = await answerer_for(request).answer(question, account)
    except RuntimeError:
        raise HTTPException(status_code=503, detail="ask is unavailable") from None
    return _ask_out(result)


@router.get("/decisions", response_model=list[DecisionOut])
async def decisions(request: Request) -> list[DecisionOut]:
    account = await current_account(request)
    try:
        found = await decisions_for(request).visible(account)
    except RuntimeError:
        raise HTTPException(status_code=503, detail="decisions are unavailable") from None
    return [_decision_out(hit) for hit in found]


@router.get("/actions", response_model=list[ApprovalOut])
async def actions(request: Request) -> list[ApprovalOut]:
    account = await current_account(request)
    try:
        found = await decider_for(request).pending(account)
    except RuntimeError:
        raise HTTPException(status_code=503, detail="actions are unavailable") from None
    return [_approval_out(item) for item in found]


@router.post("/actions/{action_id}/decision", response_model=ApprovalOut)
async def decide(action_id: uuid.UUID, request: Request) -> ApprovalOut:
    """Approve or reject the stored action. The body cannot replace that text."""
    account = await current_account(request)
    require_origin(request)
    choice = _choice_body(await _object(request, _CHOICE_LIMIT, "decision is invalid"))
    try:
        updated = await decider_for(request).decide(account, action_id, choice.approved)
    except LookupError:
        raise HTTPException(status_code=404, detail="action was not found") from None
    except ValueError as exc:
        detail = str(exc) if str(exc) in {_CHANGE, _POST} else _CHANGE
        raise HTTPException(status_code=409, detail=detail) from None
    except RuntimeError:
        raise HTTPException(status_code=503, detail="actions are unavailable") from None
    return _approval_out(updated)


def _ask_out(result: AskResult) -> AskOut:
    return AskOut(
        answer=result.answer,
        citations=[CitationOut(url=item.url, quote=item.quote) for item in result.citations],
    )


def _decision_out(hit: DecisionHit) -> DecisionOut:
    return DecisionOut(
        id=hit.decision_id,
        statement=hit.statement,
        status=hit.status,
        quote=hit.quote,
        url=hit.url,
        title=hit.title,
    )


def _approval_out(item: PendingAction) -> ApprovalOut:
    return ApprovalOut(
        id=item.action_id,
        type=item.action_type,
        target=item.target,
        status=item.status,
        summary=item.summary,
    )


async def _object(request: Request, limit: int, detail: str) -> object:
    raw = await request.body()
    if len(raw) > limit:
        raise HTTPException(status_code=422, detail=detail)
    try:
        return cast(object, json.loads(raw))
    except json.JSONDecodeError:
        raise HTTPException(status_code=422, detail=detail) from None


def _ask_body(payload: object) -> AskIn:
    try:
        return AskIn.model_validate(payload)
    except ValidationError:
        raise HTTPException(status_code=422, detail="question is invalid") from None


def _choice_body(payload: object) -> ChoiceIn:
    try:
        return ChoiceIn.model_validate(payload)
    except ValidationError:
        raise HTTPException(status_code=422, detail="decision is invalid") from None
