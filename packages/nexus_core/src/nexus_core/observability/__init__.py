"""Structured logging and OpenTelemetry."""

from nexus_core.observability.logging import setup_logging
from nexus_core.observability.otel import setup_telemetry

__all__ = ["setup_logging", "setup_telemetry"]
