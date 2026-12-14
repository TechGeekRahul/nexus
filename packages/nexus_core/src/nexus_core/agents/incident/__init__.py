"""Incident timeline. A ticket is opened only after a person approves it."""

from nexus_core.agents.incident.deps import IncidentDeps
from nexus_core.agents.incident.run import investigate, resume_incident
from nexus_core.agents.incident.schema import IncidentRequest, IncidentResult

__all__ = [
    "IncidentDeps",
    "IncidentRequest",
    "IncidentResult",
    "investigate",
    "resume_incident",
]
