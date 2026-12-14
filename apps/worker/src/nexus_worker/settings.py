"""arq worker settings.

Run the process with ``arq nexus_worker.settings.WorkerSettings``.
The health key is ``{queue_name}:health-check``. arq expires it one second
after ``health_check_interval``, so the interval stays short enough for a
process health check. The library default is 3600 seconds.
"""

from typing import Any

import structlog
from arq.connections import RedisSettings

from nexus_core.config import Settings, get_settings
from nexus_core.observability import setup_logging, setup_telemetry
from nexus_worker.extract_decisions import extract_decisions
from nexus_worker.incident_timeline import incident_timeline
from nexus_worker.index_source import index_source
from nexus_worker.project_source import project_source
from nexus_worker.review_pull_request import resume_pull_request, review_pull_request
from nexus_worker.sync_github import sync_github
from nexus_worker.sync_jira import sync_jira
from nexus_worker.sync_slack import sync_slack

log = structlog.get_logger()

HEALTH_CHECK_INTERVAL_SECONDS = 10


async def ping(_ctx: dict[Any, Any]) -> str:
    """Confirm the worker can execute a job."""
    return "pong"


async def startup(ctx: dict[Any, Any]) -> None:
    """Configure logs and telemetry before the first job."""
    settings = get_settings()
    setup_logging(settings.log_level)
    setup_telemetry(settings)
    ctx["settings"] = settings
    log.info("worker_startup", queue=settings.redis_queue_name, env=settings.env)


async def shutdown(_ctx: dict[Any, Any]) -> None:
    log.info("worker_shutdown")


def worker_settings(settings: Settings | None = None) -> dict[str, Any]:
    """Build the mapping arq accepts as worker settings."""
    resolved = settings if settings is not None else get_settings()
    return {
        "functions": [
            ping,
            sync_github,
            sync_slack,
            sync_jira,
            index_source,
            project_source,
            extract_decisions,
            review_pull_request,
            resume_pull_request,
            incident_timeline,
        ],
        "on_startup": startup,
        "on_shutdown": shutdown,
        "redis_settings": RedisSettings.from_dsn(resolved.redis_url),
        "queue_name": resolved.redis_queue_name,
        "health_check_interval": HEALTH_CHECK_INTERVAL_SECONDS,
    }


class WorkerSettings:
    """Class arq imports. Attributes are copied from ``worker_settings()`` at import."""


def apply_worker_settings(settings: Settings | None = None) -> dict[str, Any]:
    mapping = worker_settings(settings)
    for key, value in mapping.items():
        setattr(WorkerSettings, key, value)
    return mapping


apply_worker_settings()
