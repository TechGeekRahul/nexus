"""The OTLP exporter stays unwired until it is explicitly enabled."""

import pytest

from nexus_core.config import Settings
from nexus_core.observability.otel import otlp_signal_endpoint, setup_telemetry


def test_signal_endpoint_appends_path_once() -> None:
    assert (
        otlp_signal_endpoint("http://localhost:4318", "/v1/traces")
        == "http://localhost:4318/v1/traces"
    )
    assert (
        otlp_signal_endpoint("http://localhost:4318/v1/traces/", "/v1/traces")
        == "http://localhost:4318/v1/traces"
    )


def test_telemetry_is_off_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    called = False

    def _explode(*_args: object, **_kwargs: object) -> None:
        nonlocal called
        called = True

    monkeypatch.setattr("nexus_core.observability.otel.trace.set_tracer_provider", _explode)
    setup_telemetry(Settings(_env_file=None))
    assert called is False
