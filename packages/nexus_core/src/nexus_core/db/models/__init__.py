"""Relational models. Importing this package registers every table."""

from nexus_core.db.base import Base
from nexus_core.db.models.decision import Decision, DecisionEvidence, DecisionParticipant
from nexus_core.db.models.document import Chunk, Document
from nexus_core.db.models.governance import Action, AuditLog
from nexus_core.db.models.identity import Identity, Org, Person
from nexus_core.db.models.login import LoginAccount
from nexus_core.db.models.source import Source, SyncCursor

__all__ = [
    "Action",
    "AuditLog",
    "Base",
    "Chunk",
    "Decision",
    "DecisionEvidence",
    "DecisionParticipant",
    "Document",
    "Identity",
    "LoginAccount",
    "Org",
    "Person",
    "Source",
    "SyncCursor",
]
