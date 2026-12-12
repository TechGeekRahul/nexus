"""Values stored as Postgres enum types."""

from enum import StrEnum

from sqlalchemy import Enum


class DocumentKind(StrEnum):
    PR = "pr"
    PR_REVIEW = "pr_review"
    PR_COMMENT = "pr_comment"
    ISSUE = "issue"
    ISSUE_COMMENT = "issue_comment"
    COMMIT = "commit"
    DISCUSSION = "discussion"
    SLACK_MESSAGE = "slack_message"
    SLACK_THREAD = "slack_thread"
    JIRA_TICKET = "jira_ticket"
    JIRA_COMMENT = "jira_comment"


class DecisionStatus(StrEnum):
    PROPOSED = "proposed"
    ACCEPTED = "accepted"
    SUPERSEDED = "superseded"
    REVERSED = "reversed"


class ParticipantRole(StrEnum):
    DECIDER = "decider"
    PROPOSER = "proposer"
    OBJECTOR = "objector"


class EvidenceRelation(StrEnum):
    ESTABLISHES = "establishes"
    SUPPORTS = "supports"
    CONTRADICTS = "contradicts"
    SUPERSEDES = "supersedes"


class ActionStatus(StrEnum):
    PENDING_APPROVAL = "pending_approval"
    APPROVED = "approved"
    REJECTED = "rejected"
    EXECUTED = "executed"
    FAILED = "failed"


def pg_enum(enum_cls: type[StrEnum], name: str) -> Enum:
    """Persist enum values, not member names."""
    return Enum(
        enum_cls,
        name=name,
        native_enum=True,
        values_callable=lambda members: [member.value for member in members],
    )
