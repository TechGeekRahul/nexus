"""The Compose file keeps Langfuse off the default stack and off NEXUS ports."""

from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[1]
COMPOSE_PATH = ROOT / "deploy" / "docker-compose.yml"
MAKEFILE = ROOT / "Makefile"

DEFAULT_SERVICES = {"postgres", "neo4j", "redis", "api", "worker", "web"}
OBSERVABILITY_SERVICES = {
    "langfuse-postgres",
    "langfuse-redis",
    "langfuse-clickhouse",
    "langfuse-minio",
    "langfuse-worker",
    "langfuse-web",
}


def _compose() -> dict[str, Any]:
    loaded = yaml.safe_load(COMPOSE_PATH.read_text(encoding="utf-8"))
    assert isinstance(loaded, dict)
    return loaded


def _services() -> dict[str, Any]:
    services = _compose()["services"]
    assert isinstance(services, dict)
    return services


def _host_port(published: str) -> str:
    parts = str(published).split(":")
    if len(parts) == 2:
        return parts[0]
    if len(parts) == 3:
        return parts[1]
    raise AssertionError(published)


def _recipe(name: str) -> str:
    lines = MAKEFILE.read_text(encoding="utf-8").splitlines()
    collected: list[str] = []
    recording = False
    for line in lines:
        if line.startswith(f"{name}:"):
            recording = True
            continue
        if recording and line and not line.startswith(("\t", "#")):
            break
        if recording:
            collected.append(line)
    return "\n".join(collected)


def test_default_services_are_separate_from_langfuse() -> None:
    services = _services()
    assert set(services) == DEFAULT_SERVICES | OBSERVABILITY_SERVICES
    assert "langfuse-ai-gateway" not in services
    for name in DEFAULT_SERVICES:
        assert "profiles" not in services[name]
    for name in OBSERVABILITY_SERVICES:
        assert services[name]["profiles"] == ["observability"]


def test_published_ports_do_not_collide() -> None:
    seen: dict[str, str] = {}
    for name, service in _services().items():
        for published in service.get("ports", []):
            host_port = _host_port(str(published))
            assert host_port not in seen, f"{name} reuses port {host_port}"
            seen[host_port] = name
    assert seen["5432"] == "postgres"
    assert seen["6379"] == "redis"
    assert seen["3000"] == "web"
    assert seen["3001"] == "langfuse-web"
    assert "ports" not in _services()["langfuse-postgres"]
    assert "ports" not in _services()["langfuse-redis"]


def test_app_containers_use_service_hostnames() -> None:
    api = _services()["api"]["environment"]
    assert api["NEXUS_DATABASE_URL"] == "postgresql+asyncpg://nexus:nexus@postgres:5432/nexus"
    assert api["NEXUS_NEO4J_URI"] == "bolt://neo4j:7687"
    assert api["NEXUS_REDIS_URL"] == "redis://redis:6379/0"
    assert _services()["worker"]["environment"]["NEXUS_REDIS_URL"] == "redis://redis:6379/0"
    assert _services()["web"]["build"]["args"]["NEXT_PUBLIC_API_URL"] == "http://localhost:8000"
    assert _services()["postgres"]["image"] == "pgvector/pgvector:pg16"
    assert _services()["neo4j"]["image"] == "neo4j:5-community"
    assert _services()["redis"]["image"] == "redis:7-alpine"


def test_every_service_has_a_healthcheck() -> None:
    for name, service in _services().items():
        assert "healthcheck" in service, name


def test_make_up_does_not_enable_the_observability_profile() -> None:
    text = MAKEFILE.read_text(encoding="utf-8")
    for line in text.splitlines():
        assert not line.startswith(" "), line
    assert "--profile" not in _recipe("up")
    assert "--profile observability" in _recipe("down")
    for target in ("up", "down", "logs", "lint", "typecheck", "test", "migrate", "eval", "fmt"):
        assert f"{target}:" in text
