"""GitHub webhooks, issue listing, and rate-limit handling."""

import hashlib
import hmac
import json
from collections.abc import Awaitable, Callable, Mapping
from datetime import UTC, datetime

import httpx
import pytest

from nexus_core.connectors import (
    GithubApiError,
    GithubConnector,
    GithubRateLimitError,
    HttpxGithubTransport,
    InvalidWebhookSignature,
    WebhookDelivery,
)
from nexus_core.connectors.github.http import (
    GITHUB_API_VERSION,
    GithubHttpResponse,
    GithubTransport,
)
from nexus_core.db.enums import DocumentKind

SECRET = "test-webhook-secret"
TOKEN = "test-token"
REPO = "acme/billing"


class ScriptedTransport:
    def __init__(self, responses: list[GithubHttpResponse]) -> None:
        self.responses = list(responses)
        self.calls: list[tuple[str, dict[str, str], dict[str, str], str]] = []

    async def request(
        self,
        url: str,
        headers: Mapping[str, str],
        params: Mapping[str, str],
        *,
        method: str = "GET",
        content: bytes | None = None,
    ) -> GithubHttpResponse:
        del content
        self.calls.append((url, dict(headers), dict(params), method))
        if not self.responses:
            raise AssertionError("unexpected github request")
        return self.responses.pop(0)


def _connector(
    transport: GithubTransport,
    *,
    sleep: Callable[[float], Awaitable[None]] | None = None,
    jitter: Callable[[float], float] | None = None,
) -> GithubConnector:
    return GithubConnector(
        owner="acme",
        repo="billing",
        token=TOKEN,
        webhook_secret=SECRET,
        transport=transport,
        sleep=sleep,
        jitter=jitter,
    )


def _delivery(event: str, payload: dict[str, object], *, secret: str = SECRET) -> WebhookDelivery:
    body = json.dumps(payload).encode()
    digest = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return WebhookDelivery(
        body=body,
        headers={
            "X-GitHub-Event": event,
            "X-Hub-Signature-256": f"sha256={digest}",
        },
    )


def _repository(full_name: str = REPO) -> dict[str, str]:
    return {"full_name": full_name}


def _thread(kind: str, number: int) -> dict[str, object]:
    return {
        "id": number,
        "number": number,
        "title": "Retry budget",
        "body": "Cap retries at three.",
        "html_url": f"https://github.com/{REPO}/{kind}/{number}",
        "user": {"id": 7, "login": "ada"},
        "created_at": "2026-03-01T12:00:00Z",
        "updated_at": "2026-03-01T12:05:00Z",
        "state": "open",
    }


def _comment(comment_id: int) -> dict[str, object]:
    return {
        "id": comment_id,
        "body": "Agreed.",
        "html_url": f"https://github.com/{REPO}/issues/1#issuecomment-{comment_id}",
        "user": {"id": 7, "login": "ada"},
        "created_at": "2026-03-01T12:00:00Z",
        "updated_at": "2026-03-01T12:05:00Z",
    }


def _issue_row(issue_id: int, updated: str, *, pull: bool = False) -> dict[str, object]:
    row: dict[str, object] = {
        "id": issue_id,
        "number": issue_id,
        "title": f"Issue {issue_id}",
        "body": "body",
        "html_url": f"https://github.com/{REPO}/issues/{issue_id}",
        "user": {"id": 7, "login": "ada"},
        "created_at": "2026-03-01T12:00:00Z",
        "updated_at": updated,
        "state": "open",
    }
    if pull:
        row["pull_request"] = {"url": f"https://api.github.com/repos/{REPO}/pulls/1"}
    return row


def _listed_commit(sha: str, when: str) -> dict[str, object]:
    return {
        "sha": sha,
        "html_url": f"https://github.com/{REPO}/commit/{sha}",
        "commit": {
            "message": f"Commit {sha}",
            "author": {"email": "ada@example.com", "date": when},
            "committer": {"email": "ada@example.com", "date": when},
        },
        "author": {"id": 7, "login": "ada"},
    }


def _json_response(payload: object, link: str | None = None) -> GithubHttpResponse:
    headers = {} if link is None else {"link": link}
    return GithubHttpResponse(200, json.dumps(payload).encode(), headers)


def test_unsigned_webhook_is_rejected_before_the_body_is_parsed() -> None:
    connector = _connector(ScriptedTransport([]))
    delivery = WebhookDelivery(body=b"not-json", headers={})
    with pytest.raises(InvalidWebhookSignature):
        connector.handle_webhook(delivery)


def test_issue_webhook_maps_the_document_and_a_delete() -> None:
    connector = _connector(ScriptedTransport([]))
    opened = connector.handle_webhook(
        _delivery(
            "issues",
            {"action": "opened", "issue": _thread("issues", 10), "repository": _repository()},
        )
    )
    assert opened[0].external_id == "issue:10"
    assert opened[0].kind is DocumentKind.ISSUE
    assert opened[0].title == "Retry budget"
    assert opened[0].acl_principals == (f"github:repo:{REPO}",)
    assert opened[0].author is not None
    assert opened[0].author.external_id == "7"
    assert opened[0].author.handle == "ada"
    assert opened[0].deleted_at is None
    assert opened[0].metadata == {"number": 10, "state": "open"}

    deleted = connector.handle_webhook(
        _delivery(
            "issues",
            {"action": "deleted", "issue": _thread("issues", 10), "repository": _repository()},
        )
    )
    assert deleted[0].deleted_at == datetime(2026, 3, 1, 12, 5, tzinfo=UTC)


def test_closed_pull_request_stays_in_the_record() -> None:
    connector = _connector(ScriptedTransport([]))
    documents = connector.handle_webhook(
        _delivery(
            "pull_request",
            {
                "action": "closed",
                "pull_request": _thread("pull", 4),
                "repository": _repository("Acme/Billing"),
            },
        )
    )
    assert documents[0].kind is DocumentKind.PR
    assert documents[0].external_id == "pr:4"
    assert documents[0].deleted_at is None
    assert documents[0].acl_principals == (f"github:repo:{REPO}",)


def test_comments_reviews_commits_and_discussions_map_to_their_kinds() -> None:
    connector = _connector(ScriptedTransport([]))
    comment = connector.handle_webhook(
        _delivery(
            "issue_comment",
            {
                "action": "created",
                "issue": _thread("issues", 10),
                "comment": _comment(3),
                "repository": _repository(),
            },
        )
    )
    review = connector.handle_webhook(
        _delivery(
            "pull_request_review",
            {
                "action": "submitted",
                "review": {
                    "id": 8,
                    "body": "Looks right.",
                    "html_url": f"https://github.com/{REPO}/pull/4#pullrequestreview-8",
                    "user": {"id": 7, "login": "ada"},
                    "submitted_at": "2026-03-01T12:06:00Z",
                    "state": "approved",
                },
                "pull_request": _thread("pull", 4),
                "repository": _repository(),
            },
        )
    )
    review_comment = connector.handle_webhook(
        _delivery(
            "pull_request_review_comment",
            {
                "action": "created",
                "comment": _comment(9),
                "pull_request": _thread("pull", 4),
                "repository": _repository(),
            },
        )
    )
    commits = connector.handle_webhook(
        _delivery(
            "push",
            {
                "ref": "refs/heads/main",
                "repository": _repository(),
                "commits": [
                    {
                        "id": "abc123",
                        "message": "Cap retries\n\nUse three.",
                        "timestamp": "2026-03-01T12:07:00Z",
                        "url": f"https://github.com/{REPO}/commit/abc123",
                        "author": {"username": "ada", "email": "ada@example.com"},
                    }
                ],
            },
        )
    )
    discussion = connector.handle_webhook(
        _delivery(
            "discussion",
            {
                "action": "deleted",
                "discussion": {
                    "id": 2,
                    "number": 2,
                    "title": "Retry policy",
                    "body": "Three attempts.",
                    "html_url": f"https://github.com/{REPO}/discussions/2",
                    "user": {"id": 7, "login": "ada"},
                    "created_at": "2026-03-01T12:00:00Z",
                    "updated_at": "2026-03-01T12:08:00Z",
                    "state": "open",
                },
                "repository": _repository(),
            },
        )
    )
    assert comment[0].kind is DocumentKind.ISSUE_COMMENT
    assert comment[0].external_id == "issue_comment:3"
    assert comment[0].metadata == {"issue_number": 10}
    assert review[0].kind is DocumentKind.PR_REVIEW
    assert review[0].metadata == {"pull_number": 4, "state": "approved"}
    assert review_comment[0].kind is DocumentKind.PR_COMMENT
    assert review_comment[0].external_id == "pr_comment:9"
    assert commits[0].kind is DocumentKind.COMMIT
    assert commits[0].external_id == "commit:abc123"
    assert commits[0].title == "Cap retries"
    assert commits[0].body == "Cap retries\n\nUse three."
    assert commits[0].author is not None
    assert commits[0].author.external_id == "ada"
    assert commits[0].metadata == {"ref": "refs/heads/main"}
    assert discussion[0].kind is DocumentKind.DISCUSSION
    assert discussion[0].deleted_at == datetime(2026, 3, 1, 12, 8, tzinfo=UTC)


def test_commit_author_falls_back_to_email() -> None:
    connector = _connector(ScriptedTransport([]))
    documents = connector.handle_webhook(
        _delivery(
            "push",
            {
                "repository": _repository(),
                "commits": [
                    {
                        "id": "def456",
                        "message": "Note",
                        "timestamp": "2026-03-01T12:07:00Z",
                        "author": {"email": "ada@example.com"},
                    }
                ],
            },
        )
    )
    assert documents[0].author is not None
    assert documents[0].author.external_id == "ada@example.com"
    assert documents[0].author.handle is None


def test_other_repositories_and_ignored_events_yield_nothing() -> None:
    connector = _connector(ScriptedTransport([]))
    other = connector.handle_webhook(
        _delivery(
            "issues",
            {
                "action": "opened",
                "issue": _thread("issues", 1),
                "repository": _repository("other/repo"),
            },
        )
    )
    ping = connector.handle_webhook(_delivery("ping", {"zen": "keep it small"}))
    comment = connector.handle_webhook(
        _delivery("discussion_comment", {"comment": "not a document kind"})
    )
    assert other == ()
    assert ping == ()
    assert comment == ()


def test_malformed_webhook_does_not_echo_the_body() -> None:
    connector = _connector(ScriptedTransport([]))
    delivery = _delivery(
        "issues",
        {"action": "opened", "title": "secret-title", "repository": _repository()},
    )
    with pytest.raises(ValueError, match="missing required fields") as caught:
        connector.handle_webhook(delivery)
    assert "secret-title" not in str(caught.value)


async def test_backfill_pages_issues_and_skips_pull_requests() -> None:
    next_url = "https://api.github.com/repos/acme/billing/issues?page=2"
    transport = ScriptedTransport(
        [
            _json_response(
                [
                    _issue_row(1, "2026-03-01T12:00:01Z"),
                    _issue_row(2, "2026-03-01T12:00:02Z", pull=True),
                ],
                link=f'<{next_url}>; rel="next"',
            ),
            _json_response([_issue_row(3, "2026-03-01T12:00:03Z")]),
        ]
    )
    connector = _connector(transport)
    synced = [item async for item in connector.backfill()]
    assert [item.document.external_id for item in synced] == ["issue:1", "issue:3"]
    assert [item.cursor for item in synced] == ["2026-03-01T12:00:01Z", "2026-03-01T12:00:03Z"]
    assert transport.calls[0][0].endswith("/repos/acme/billing/issues")
    assert transport.calls[0][1]["Authorization"] == f"Bearer {TOKEN}"
    assert transport.calls[0][1]["X-GitHub-Api-Version"] == GITHUB_API_VERSION
    assert transport.calls[0][2]["state"] == "all"
    assert transport.calls[0][2]["sort"] == "updated"
    assert transport.calls[0][2]["per_page"] == "100"
    assert "since" not in transport.calls[0][2]
    assert transport.calls[1][0] == next_url
    assert transport.calls[1][2] == {}


async def test_incremental_requests_one_second_before_the_cursor() -> None:
    transport = ScriptedTransport([_json_response([])])
    connector = _connector(transport)
    assert [item async for item in connector.incremental("2026-03-01T12:00:00Z")] == []
    assert transport.calls[0][2]["since"] == "2026-03-01T11:59:59Z"


async def test_bad_cursor_is_rejected_before_a_request() -> None:
    transport = ScriptedTransport([])
    connector = _connector(transport)
    with pytest.raises(ValueError, match="timestamp"):
        _ = [item async for item in connector.incremental("yesterday")]
    assert transport.calls == []


async def test_next_page_on_another_host_is_not_requested() -> None:
    transport = ScriptedTransport(
        [
            _json_response(
                [_issue_row(1, "2026-03-01T12:00:01Z")],
                link='<https://evil.example/issues>; rel="next"',
            )
        ]
    )
    connector = _connector(transport)
    collected: list[str] = []
    with pytest.raises(ValueError, match="api host") as caught:
        async for item in connector.backfill():
            collected.append(item.document.external_id)
    assert collected == ["issue:1"]
    assert len(transport.calls) == 1
    assert "evil.example" not in str(caught.value)


async def test_retry_after_is_waited_and_a_long_wait_is_returned() -> None:
    sleeps: list[float] = []

    async def sleep(seconds: float) -> None:
        sleeps.append(seconds)

    transport = ScriptedTransport(
        [
            GithubHttpResponse(429, b"", {"retry-after": "2"}),
            _json_response([_issue_row(1, "2026-03-01T12:00:01Z")]),
        ]
    )
    connector = _connector(transport, sleep=sleep, jitter=lambda delay: delay)
    synced = [item async for item in connector.backfill()]
    assert sleeps == [2.0]
    assert synced[0].document.external_id == "issue:1"

    blocked = ScriptedTransport([GithubHttpResponse(429, b"slow down", {"retry-after": "120"})])
    connector = _connector(blocked, sleep=sleep, jitter=lambda delay: delay)
    with pytest.raises(GithubRateLimitError) as caught:
        _ = [item async for item in connector.backfill()]
    assert caught.value.retry_after == 120
    assert sleeps == [2.0]
    assert TOKEN not in str(caught.value)
    assert "slow down" not in str(caught.value)


async def test_permission_denied_is_not_retried() -> None:
    sleeps: list[float] = []

    async def sleep(seconds: float) -> None:
        sleeps.append(seconds)

    transport = ScriptedTransport([GithubHttpResponse(403, b"", {})])
    connector = _connector(transport, sleep=sleep)
    with pytest.raises(GithubApiError) as caught:
        _ = [item async for item in connector.backfill()]
    assert caught.value.status_code == 403
    assert sleeps == []


async def test_server_error_backs_off_then_succeeds() -> None:
    sleeps: list[float] = []

    async def sleep(seconds: float) -> None:
        sleeps.append(seconds)

    transport = ScriptedTransport(
        [GithubHttpResponse(503, b"", {}), _json_response([])],
    )
    connector = _connector(transport, sleep=sleep)
    assert [item async for item in connector.backfill()] == []
    assert len(sleeps) == 1
    assert 0.5 <= sleeps[0] <= 1.0


async def test_issue_comments_use_since_and_the_parent_number() -> None:
    comment = _comment(3)
    comment["issue_url"] = "https://api.github.com/repos/acme/billing/issues/10"
    transport = ScriptedTransport([_json_response([comment])])
    connector = _connector(transport)
    synced = [
        item async for item in connector.iter_stream("issue_comments", "2026-03-01T12:00:00Z")
    ]
    assert synced[0].document.external_id == "issue_comment:3"
    assert synced[0].document.metadata == {"issue_number": 10}
    assert transport.calls[0][2]["since"] == "2026-03-01T11:59:59Z"
    assert transport.calls[0][0].endswith("/issues/comments")


async def test_pulls_skip_older_rows_and_include_reviews() -> None:
    old = _thread("pull", 3)
    old["updated_at"] = "2026-03-01T11:00:00Z"
    current = _thread("pull", 4)
    current["updated_at"] = "2026-03-01T12:05:00Z"
    review = {
        "id": 8,
        "body": "Looks right.",
        "html_url": "https://github.com/acme/billing/pull/4#pullrequestreview-8",
        "user": {"id": 7, "login": "ada"},
        "submitted_at": "2026-03-01T12:06:00Z",
        "state": "APPROVED",
    }
    transport = ScriptedTransport([_json_response([old, current]), _json_response([review])])
    connector = _connector(transport)
    synced = [item async for item in connector.iter_stream("pulls", "2026-03-01T12:00:00Z")]
    assert [item.document.external_id for item in synced] == ["pr:4", "pr_review:8"]
    assert synced[1].document.metadata["state"] == "approved"
    assert transport.calls[1][0].endswith("/pulls/4/reviews")
    assert len(transport.calls) == 2


async def test_commit_cursor_stays_on_the_page_until_the_walk_finishes() -> None:
    first = "https://api.github.com/repositories/1/commits?page=2"
    transport = ScriptedTransport(
        [
            _json_response(
                [
                    _listed_commit("aaa", "2026-03-01T12:00:03Z"),
                    _listed_commit("bbb", "2026-03-01T12:00:02Z"),
                ],
                link=f'<{first}>; rel="next"',
            ),
            _json_response([_listed_commit("ccc", "2026-03-01T12:00:01Z")]),
        ]
    )
    connector = _connector(transport)
    synced = [item async for item in connector.iter_stream("commits", None)]
    pending = json.loads(synced[0].cursor)
    finished = json.loads(synced[-1].cursor)
    assert pending["mode"] == "pending"
    assert pending["time"] == "2026-03-01T12:00:03Z"
    assert pending["url"].endswith("/commits")
    assert finished == {"mode": "time", "time": "2026-03-01T12:00:03Z"}
    assert [item.document.external_id for item in synced] == [
        "commit:aaa",
        "commit:bbb",
        "commit:ccc",
    ]


async def test_discussions_come_from_graphql() -> None:
    payload = {
        "data": {
            "repository": {
                "discussions": {
                    "pageInfo": {"hasNextPage": False, "endCursor": None},
                    "nodes": [
                        {
                            "databaseId": 2,
                            "number": 2,
                            "title": "Retry policy",
                            "body": "Three attempts.",
                            "url": "https://github.com/acme/billing/discussions/2",
                            "createdAt": "2026-03-01T12:00:00Z",
                            "updatedAt": "2026-03-01T12:08:00Z",
                            "author": {"login": "ada", "databaseId": 7},
                        }
                    ],
                }
            }
        }
    }
    transport = ScriptedTransport([_json_response(payload)])
    connector = _connector(transport)
    synced = [item async for item in connector.iter_stream("discussions", None)]
    assert synced[0].document.kind is DocumentKind.DISCUSSION
    assert synced[0].document.external_id == "discussion:2"
    assert synced[0].document.author is not None
    assert synced[0].document.author.external_id == "7"
    assert transport.calls[0][3] == "POST"
    assert transport.calls[0][0].endswith("/graphql")


def test_unknown_stream_is_rejected() -> None:
    connector = _connector(ScriptedTransport([]))
    with pytest.raises(ValueError, match="unknown github stream"):
        connector.iter_stream("stars", None)


async def test_httpx_transport_reads_the_response_without_following_away() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/repos/acme/billing/issues"
        assert request.headers["Authorization"] == f"Bearer {TOKEN}"
        return httpx.Response(200, json=[], headers={"X-RateLimit-Remaining": "50"})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    try:
        connector = _connector(HttpxGithubTransport(client))
        assert [item async for item in connector.backfill()] == []
    finally:
        await client.aclose()
