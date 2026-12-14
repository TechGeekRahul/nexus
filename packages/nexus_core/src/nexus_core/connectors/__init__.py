"""Source connectors and the documents they yield."""

from nexus_core.connectors.base import BaseConnector, InvalidWebhookSignature, WebhookDelivery
from nexus_core.connectors.documents import (
    SourceAuthor,
    SourceDocument,
    SyncedDocument,
    content_hash,
)
from nexus_core.connectors.github import (
    GithubApiError,
    GithubConnector,
    GithubRateLimitError,
    HttpxGithubTransport,
)
from nexus_core.connectors.signatures import (
    verify_github_signature,
    verify_jira_signature,
    verify_slack_signature,
)
from nexus_core.connectors.slack import (
    HttpxSlackTransport,
    SlackApiError,
    SlackConnector,
    SlackRateLimitError,
    read_slack_webhook,
)

__all__ = [
    "BaseConnector",
    "GithubApiError",
    "GithubConnector",
    "GithubRateLimitError",
    "HttpxGithubTransport",
    "HttpxSlackTransport",
    "InvalidWebhookSignature",
    "SlackApiError",
    "SlackConnector",
    "SlackRateLimitError",
    "SourceAuthor",
    "SourceDocument",
    "SyncedDocument",
    "WebhookDelivery",
    "content_hash",
    "read_slack_webhook",
    "verify_github_signature",
    "verify_jira_signature",
    "verify_slack_signature",
]
