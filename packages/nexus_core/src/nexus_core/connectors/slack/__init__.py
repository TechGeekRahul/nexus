"""Slack channels, threads, and Events API deliveries."""

from nexus_core.connectors.slack.connector import (
    SlackConnector,
    SlackWebhookResult,
    read_slack_webhook,
)
from nexus_core.connectors.slack.http import (
    HttpxSlackTransport,
    SlackApiError,
    SlackRateLimitError,
    SlackTransport,
)

__all__ = [
    "HttpxSlackTransport",
    "SlackApiError",
    "SlackConnector",
    "SlackRateLimitError",
    "SlackTransport",
    "SlackWebhookResult",
    "read_slack_webhook",
]
