"""Liveness and readiness HTTP contracts."""

import pytest
from fastapi.testclient import TestClient

from nexus_api.main import create_app
from nexus_api.readiness import CheckResult, _probe, readiness_from_checks


def test_readiness_is_ok_only_when_every_check_passes() -> None:
    report = readiness_from_checks(
        [
            CheckResult(name="postgres", status="ok"),
            CheckResult(name="neo4j", status="ok"),
            CheckResult(name="redis", status="ok"),
        ]
    )
    assert report.status == "ok"

    degraded = readiness_from_checks(
        [
            CheckResult(name="postgres", status="ok"),
            CheckResult(name="neo4j", status="error", detail="ServiceUnavailable"),
            CheckResult(name="redis", status="ok"),
        ]
    )
    assert degraded.status == "error"
    assert degraded.checks[1].detail == "ServiceUnavailable"


async def test_probe_reports_exception_type_only() -> None:
    async def boom() -> None:
        raise RuntimeError("postgresql://nexus:secret@db/nexus")

    result = await _probe("postgres", boom())
    assert result.status == "error"
    assert result.detail == "RuntimeError"


def test_healthz_is_liveness() -> None:
    with TestClient(create_app()) as client:
        response = client.get("/healthz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_readyz_returns_503_when_a_dependency_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    from nexus_api.readiness import Readiness

    async def degraded(**_kwargs: object) -> Readiness:
        return readiness_from_checks(
            [
                CheckResult(name="postgres", status="ok"),
                CheckResult(name="neo4j", status="error", detail="ServiceUnavailable"),
                CheckResult(name="redis", status="ok"),
            ]
        )

    monkeypatch.setattr("nexus_api.routes.health.collect_readiness", degraded)
    with TestClient(create_app()) as client:
        response = client.get("/readyz")
    body = response.json()
    assert response.status_code == 503
    assert body["status"] == "error"
    assert body["checks"][1]["detail"] == "ServiceUnavailable"
    assert "secret" not in response.text


def test_readyz_returns_200_when_dependencies_pass(monkeypatch: pytest.MonkeyPatch) -> None:
    from nexus_api.readiness import Readiness

    async def ready(**_kwargs: object) -> Readiness:
        return readiness_from_checks(
            [
                CheckResult(name="postgres", status="ok"),
                CheckResult(name="neo4j", status="ok"),
                CheckResult(name="redis", status="ok"),
            ]
        )

    monkeypatch.setattr("nexus_api.routes.health.collect_readiness", ready)
    with TestClient(create_app()) as client:
        response = client.get("/readyz")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"
