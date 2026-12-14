"""Passwords, sessions, and the queries the pages read."""

import uuid
from datetime import UTC, datetime, timedelta
from typing import cast

import pytest
from sqlalchemy.dialects import postgresql
from sqlalchemy.ext.asyncio import AsyncSession

from nexus_core.actions.read import _pending, pending_actions_statement
from nexus_core.actions.targets import comment_payload
from nexus_core.auth import (
    COOKIE_MAX_AGE,
    hash_password,
    issue_token,
    parse_principals,
    read_token,
    verify_password,
)
from nexus_core.auth.passwords import dummy_hash
from nexus_core.retrieval.decisions import list_visible_decisions, visible_decisions_statement


def test_password_hash_hides_the_password() -> None:
    password = "correct horse"
    stored = hash_password(password)
    assert password not in stored
    assert verify_password(password, stored)
    assert not verify_password("wrong password", stored)
    assert not verify_password(password, "not-a-hash")
    assert not verify_password(password, dummy_hash())


def test_session_token_rejects_tampering_and_expiry() -> None:
    person_id = uuid.uuid4()
    now = datetime(2026, 12, 14, tzinfo=UTC)
    token = issue_token(person_id, "secret", now=now)
    assert read_token(token, "secret", now=now) == person_id
    assert read_token(token + "a", "secret", now=now) is None
    assert read_token(token, "other", now=now) is None
    later = now + timedelta(seconds=COOKIE_MAX_AGE + 1)
    assert read_token(token, "secret", now=later) is None
    with pytest.raises(ValueError, match="session secret is not configured"):
        issue_token(person_id, "", now=now)


def test_principals_drop_blanks_and_duplicates() -> None:
    assert parse_principals(" org:* , github:repo:acme/billing, org:* ") == (
        "org:*",
        "github:repo:acme/billing",
    )
    assert parse_principals("bad\nprincipal") == ()


async def test_empty_acl_lists_no_decisions() -> None:
    session = cast(AsyncSession, _Boom())
    found = await list_visible_decisions(session, org_id=uuid.uuid4(), principals=[" "])
    assert found == []


def test_visible_decisions_keep_the_acl_in_the_query() -> None:
    dialect = postgresql.dialect()  # type: ignore[no-untyped-call]
    sql = str(
        visible_decisions_statement().compile(
            dialect=dialect,
        )
    )
    assert "acl_principals" in sql
    assert "&&" in sql
    assert "deleted_at" in sql
    assert "UNIQUEBODY" not in sql


def test_pending_actions_do_not_inline_the_comment() -> None:
    dialect = postgresql.dialect()  # type: ignore[no-untyped-call]
    sql = str(pending_actions_statement().compile(dialect=dialect))
    marker = comment_payload("acme", "billing", 4, "UNIQUEBODY")["body"]
    assert isinstance(marker, str)
    assert marker not in sql
    assert "org_id" in sql


def test_bad_action_row_does_not_echo_the_payload() -> None:
    with pytest.raises(ValueError, match="action row is invalid") as caught:
        _pending("UNIQUEBODY")
    assert "UNIQUEBODY" not in str(caught.value)


class _Boom:
    async def execute(self, *_args: object, **_kwargs: object) -> None:
        raise AssertionError("query")
