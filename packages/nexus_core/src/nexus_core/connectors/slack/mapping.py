"""Map Slack messages onto source documents."""

from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from nexus_core.connectors.documents import SourceAuthor, SourceDocument
from nexus_core.db.enums import DocumentKind

_SKIPPED_SUBTYPES = frozenset(
    {
        "bot_add",
        "bot_remove",
        "channel_archive",
        "channel_join",
        "channel_leave",
        "channel_name",
        "channel_purpose",
        "channel_topic",
        "channel_unarchive",
        "group_archive",
        "group_join",
        "group_leave",
        "group_name",
        "group_purpose",
        "group_topic",
        "group_unarchive",
        "pinned_item",
        "unpinned_item",
    }
)


def documents_from_event(payload: dict[str, Any]) -> tuple[SourceDocument, ...]:
    """Map one verified Events API body. URL verification yields nothing."""
    if payload.get("type") != "event_callback":
        return ()
    event = payload.get("event")
    if not isinstance(event, dict) or event.get("type") != "message":
        return ()
    channel = event.get("channel")
    if not isinstance(channel, str):
        return ()
    document = document_from_slack_message(event, channel=channel)
    if document is None:
        return ()
    return (document,)


def document_from_slack_message(item: dict[str, Any], *, channel: str) -> SourceDocument | None:
    """Map one message. Membership and topic events are skipped."""
    subtype = item.get("subtype")
    if subtype == "message_changed":
        nested = item.get("message")
        if not isinstance(nested, dict):
            raise ValueError("slack message is missing required fields")
        return document_from_slack_message(nested, channel=channel)
    if isinstance(subtype, str) and subtype in _SKIPPED_SUBTYPES:
        return None
    deleted = subtype == "message_deleted"
    identity_ts = item.get("deleted_ts") if deleted else item.get("ts")
    if not isinstance(identity_ts, str):
        raise ValueError("slack message is missing required fields")
    text = _text(item)
    if deleted:
        previous = item.get("previous_message")
        if isinstance(previous, dict):
            text = _text(previous)
    created_at = _ts_to_datetime(identity_ts)
    updated_at = created_at
    if deleted:
        event_ts = item.get("ts")
        if isinstance(event_ts, str):
            updated_at = _ts_to_datetime(event_ts)
    else:
        edited = item.get("edited")
        if isinstance(edited, dict) and isinstance(edited.get("ts"), str):
            updated_at = _ts_to_datetime(edited["ts"])
    thread_ts = item.get("thread_ts")
    replies = item.get("reply_count")
    is_reply = isinstance(thread_ts, str) and thread_ts != identity_ts
    is_thread = isinstance(replies, int) and replies > 0
    metadata: dict[str, Any] = {"channel": channel}
    if is_reply and isinstance(thread_ts, str):
        metadata["thread_ts"] = thread_ts
    kind = DocumentKind.SLACK_MESSAGE
    if is_thread and not is_reply:
        kind = DocumentKind.SLACK_THREAD
    return SourceDocument(
        external_id=f"slack:{channel}:{identity_ts}",
        kind=kind,
        title=None,
        body=text,
        author=_author(item if not deleted else item.get("previous_message")),
        created_at=created_at,
        updated_at=updated_at,
        deleted_at=updated_at if deleted else None,
        acl_principals=(f"slack:channel:{channel}",),
        metadata=metadata,
    )


def challenge_from_payload(payload: dict[str, Any]) -> str | None:
    if payload.get("type") != "url_verification":
        return None
    challenge = payload.get("challenge")
    if not isinstance(challenge, str) or not challenge:
        raise ValueError("slack url verification is missing a challenge")
    return challenge


def reply_count(item: dict[str, Any]) -> int:
    count = item.get("reply_count")
    if isinstance(count, int) and count > 0:
        return count
    return 0


def message_ts(item: dict[str, Any]) -> str | None:
    ts = item.get("ts")
    if isinstance(ts, str):
        return ts
    return None


def _author(item: object) -> SourceAuthor | None:
    if not isinstance(item, dict):
        return None
    user = item.get("user")
    if isinstance(user, str) and user:
        return SourceAuthor(source="slack", external_id=user, handle=None)
    bot = item.get("bot_id")
    if isinstance(bot, str) and bot:
        return SourceAuthor(source="slack", external_id=bot, handle=None)
    return None


def _text(item: dict[str, Any]) -> str | None:
    text = item.get("text")
    if not isinstance(text, str) or text == "":
        return None
    return text


def _ts_to_datetime(ts: str) -> datetime:
    whole, separator, fraction = ts.partition(".")
    if not whole.isascii() or not whole.isdigit():
        raise ValueError("slack message is missing required fields")
    if separator and (not fraction.isascii() or not fraction.isdigit()):
        raise ValueError("slack message is missing required fields")
    micros = int((fraction + "000000")[:6]) if fraction else 0
    return datetime.fromtimestamp(int(whole), UTC).replace(microsecond=micros)


def newer(left: str | None, right: str) -> str:
    if left is None or Decimal(right) > Decimal(left):
        return right
    return left
