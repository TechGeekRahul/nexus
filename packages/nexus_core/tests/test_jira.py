"""Jira search, comments, and signed webhooks. Tests never call Jira."""

import json
from collections.abc import Mapping
from datetime import UTC, datetime

import pytest

from nexus_core.connectors.base import InvalidWebhookSignature, WebhookDelivery
from nexus_core.connectors.jira import JiraConnector, read_jira_webhook
from nexus_core.connectors.jira.http import JiraHttpResponse, JiraRateLimitError
from nexus_core.connectors.signatures import verify_jira_signature
from nexus_core.db.enums import DocumentKind

BASE = "https://acme.atlassian.net"
SECRET = "It's a Secret to Everybody"
WHEN = "2026-03-01T15:00:00.000+0000"
LATER = "2026-03-01T15:10:00.000+0000"


def test_jira_signs_the_documented_payload() -> None:
    body = b"Hello World!"
    header = "sha256=a4771c39fbe90f317c7824e83ddef3caae9cb3d976c214ace1f2937e133263c9"
    assert verify_jira_signature(body, header, SECRET)
    assert not verify_jira_signature(body, header, "")
    assert not verify_jira_signature(body, "sha1=abc", SECRET)


def test_a_bad_signature_is_rejected_before_the_body_is_parsed() -> None:
    delivery = WebhookDelivery(body=b"UNIQUEBODY", headers={"x-hub-signature": "sha256=nope"})
    with pytest.raises(InvalidWebhookSignature):
        read_jira_webhook(delivery, SECRET)
    with pytest.raises(InvalidWebhookSignature) as exc_info:
        _connector().handle_webhook(delivery)
    assert "UNIQUEBODY" not in str(exc_info.value)


def test_a_webhook_keeps_the_quote_and_drops_another_project() -> None:
    body = json.dumps(
        {
            "webhookEvent": "comment_created",
            "issue": _issue(),
            "comment": {
                "id": "20002",
                "created": WHEN,
                "updated": LATER,
                "author": {"accountId": "abc", "displayName": "Ada"},
                "body": {
                    "type": "doc",
                    "content": [
                        {
                            "type": "paragraph",
                            "content": [{"type": "text", "text": "Cap retries at three."}],
                        }
                    ],
                },
            },
        }
    ).encode()
    digest_delivery = _signed(body)
    documents = read_jira_webhook(digest_delivery, SECRET)
    assert documents[0].kind is DocumentKind.JIRA_COMMENT
    assert documents[0].body == "Cap retries at three."
    assert documents[0].metadata["issue_external_id"] == "jira:10001"
    assert documents[0].acl_principals == ("jira:project:BILL",)
    other = json.dumps(
        {"webhookEvent": "jira:issue_created", "issue": _issue(project="OTHER")}
    ).encode()
    assert _connector().handle_webhook(_signed(other)) == ()


def test_a_deleted_issue_is_marked_deleted() -> None:
    body = json.dumps({"webhookEvent": "jira:issue_deleted", "issue": _issue()}).encode()
    documents = _connector().handle_webhook(_signed(body))
    assert documents[0].deleted_at is not None
    assert documents[0].external_id == "jira:10001"


async def test_search_pages_with_the_next_token_and_then_comments() -> None:
    first = {"issues": [_issue()], "nextPageToken": "page-2"}
    second = {"issues": [], "isLast": True}
    comments = {"comments": [_comment()], "startAt": 0, "maxResults": 50, "total": 1}
    transport = _Scripted(
        [
            (200, first),
            (200, second),
            (200, {"issues": [_issue()], "isLast": True}),
            (200, comments),
        ]
    )
    connector = _connector(transport)
    issues = [item async for item in connector.iter_stream("issues", None)]
    assert len(issues) == 1
    assert issues[0].document.kind is DocumentKind.JIRA_TICKET
    sent = json.loads(transport.bodies[0])
    assert sent["jql"] == 'project = "BILL" ORDER BY updated ASC'
    assert "nextPageToken" not in sent
    assert json.loads(transport.bodies[1])["nextPageToken"] == "page-2"
    found = [item async for item in connector.iter_stream("comments", issues[0].cursor)]
    assert found[0].document.external_id == "jira_comment:20002"
    assert found[0].document.body == "Cap retries at three."
    assert "/issue/BILL-4/comment?startAt=0" in transport.urls[-1]


async def test_a_long_rate_limit_stops_without_the_response_body() -> None:
    transport = _Scripted([(429, {"error": "UNIQUEBODY"}, {"retry-after": "90"})])
    sleeps: list[float] = []
    with pytest.raises(JiraRateLimitError) as exc_info:
        _ = [item async for item in _connector(transport, sleeps=sleeps).backfill()]
    assert "UNIQUEBODY" not in str(exc_info.value)
    assert sleeps == []


async def test_a_transient_status_is_retried() -> None:
    transport = _Scripted([(503, {}), (200, {"issues": [_issue()], "isLast": True})])
    sleeps: list[float] = []
    connector = _connector(transport, jitter=lambda delay: delay, sleeps=sleeps)
    issues = [item async for item in connector.backfill()]
    assert len(issues) == 1
    assert sleeps == [1.0]


def test_the_base_url_must_stay_on_https() -> None:
    with pytest.raises(ValueError, match="base url"):
        _connector(base_url="http://acme.atlassian.net")
    with pytest.raises(ValueError, match="project"):
        _connector(project='BILL" OR project = "EVIL')


def _issue(*, project: str = "BILL") -> dict[str, object]:
    return {
        "id": "10001",
        "key": f"{project}-4",
        "fields": {
            "summary": "Retry cap",
            "description": "Cap retries at three.",
            "created": WHEN,
            "updated": LATER,
            "project": {"key": project},
            "reporter": {"accountId": "abc", "displayName": "Ada"},
        },
    }


def _comment() -> dict[str, object]:
    return {
        "id": "20002",
        "created": WHEN,
        "updated": LATER,
        "author": {"accountId": "abc", "displayName": "Ada"},
        "body": "Cap retries at three.",
    }


def _signed(body: bytes) -> WebhookDelivery:
    import hashlib
    import hmac

    digest = hmac.new(SECRET.encode(), body, hashlib.sha256).hexdigest()
    return WebhookDelivery(body=body, headers={"x-hub-signature": f"sha256={digest}"})


def _connector(
    transport: "_Scripted | None" = None,
    *,
    base_url: str = BASE,
    project: str = "BILL",
    jitter: object | None = None,
    sleeps: list[float] | None = None,
) -> JiraConnector:
    recorded = [] if sleeps is None else sleeps

    async def _sleep(delay: float) -> None:
        recorded.append(delay)

    return JiraConnector(
        base_url=base_url,
        email="ada@example.com",
        api_token="jira-token",
        project=project,
        webhook_secret=SECRET,
        transport=transport or _Scripted([]),
        sleep=_sleep,
        jitter=jitter,  # type: ignore[arg-type]
        now=lambda: datetime(2026, 3, 2, tzinfo=UTC),
    )


class _Scripted:
    def __init__(
        self, responses: list[tuple[int, object] | tuple[int, object, dict[str, str]]]
    ) -> None:
        self._responses = responses
        self.urls: list[str] = []
        self.bodies: list[str] = []
        self.sleeps: list[float] = []

    async def request(
        self,
        url: str,
        headers: Mapping[str, str],
        *,
        method: str = "GET",
        content: bytes | None = None,
    ) -> JiraHttpResponse:
        del headers, method
        self.urls.append(url)
        self.bodies.append("" if content is None else content.decode())
        item = self._responses.pop(0)
        status = item[0]
        body = item[1]
        response_headers = item[2] if len(item) == 3 else {}
        return JiraHttpResponse(status, json.dumps(body).encode(), response_headers)
