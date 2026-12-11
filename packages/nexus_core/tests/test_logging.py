"""structlog emits one JSON object per event."""

import json

import pytest
import structlog

from nexus_core.observability.logging import setup_logging


def test_setup_logging_emits_json(capsys: pytest.CaptureFixture[str]) -> None:
    setup_logging("INFO")
    structlog.get_logger("nexus.test").info("hello", component="api")
    captured = capsys.readouterr()
    payload = json.loads(captured.err.strip().splitlines()[-1])
    assert payload["event"] == "hello"
    assert payload["component"] == "api"
    assert payload["level"] == "info"
