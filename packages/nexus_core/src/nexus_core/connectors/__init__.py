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
from nexus_core.connectors.signatures import verify_github_signature, verify_slack_signature

__all__ = [
    "BaseConnector",
    "GithubApiError",
    "GithubConnector",
    "GithubRateLimitError",
    "HttpxGithubTransport",
    "InvalidWebhookSignature",
    "SourceAuthor",
    "SourceDocument",
    "SyncedDocument",
    "WebhookDelivery",
    "content_hash",
    "verify_github_signature",
    "verify_slack_signature",
]
