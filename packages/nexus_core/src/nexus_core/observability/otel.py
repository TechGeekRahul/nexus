"""OpenTelemetry traces and metrics.

The OTLP HTTP exporter is installed only when ``NEXUS_OTEL_ENABLED`` is true.
A disabled process does not open a collector connection.
"""

from opentelemetry import metrics, trace
from opentelemetry.exporter.otlp.proto.http.metric_exporter import OTLPMetricExporter
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import PeriodicExportingMetricReader
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor

from nexus_core.config.settings import Settings

_configured = False


def otlp_signal_endpoint(base_endpoint: str, signal_path: str) -> str:
    """Return the full OTLP/HTTP URL for one signal."""
    suffix = signal_path if signal_path.startswith("/") else f"/{signal_path}"
    base = base_endpoint.rstrip("/")
    if base.endswith(suffix):
        return base
    return f"{base}{suffix}"


def setup_telemetry(settings: Settings) -> None:
    """Install global tracer and meter providers when telemetry is enabled."""
    global _configured
    if not settings.otel_enabled or _configured:
        return

    resource = Resource.create({"service.name": settings.otel_service_name})
    tracer_provider = TracerProvider(resource=resource)
    tracer_provider.add_span_processor(
        BatchSpanProcessor(
            OTLPSpanExporter(
                endpoint=otlp_signal_endpoint(settings.otel_exporter_otlp_endpoint, "/v1/traces")
            )
        )
    )
    trace.set_tracer_provider(tracer_provider)

    reader = PeriodicExportingMetricReader(
        OTLPMetricExporter(
            endpoint=otlp_signal_endpoint(settings.otel_exporter_otlp_endpoint, "/v1/metrics")
        )
    )
    metrics.set_meter_provider(MeterProvider(resource=resource, metric_readers=[reader]))
    _configured = True
