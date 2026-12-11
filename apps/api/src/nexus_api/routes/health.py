"""Liveness and readiness routes."""

import structlog
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from nexus_api.readiness import Readiness, collect_readiness
from nexus_api.resources import Resources

router = APIRouter()
log = structlog.get_logger()


@router.get("/healthz")
async def healthz() -> dict[str, str]:
    """Process is up. This does not check dependencies."""
    return {"status": "ok"}


@router.get("/readyz", response_model=Readiness, responses={503: {"model": Readiness}})
async def readyz(request: Request) -> JSONResponse:
    """Postgres, Neo4j, and Redis are reachable."""
    resources = request.app.state.resources
    if not isinstance(resources, Resources):
        report = Readiness(status="error", checks=[])
    else:
        report = await collect_readiness(
            engine=resources.engine,
            neo4j=resources.neo4j,
            redis=resources.redis,
        )
    for item in report.checks:
        if item.status != "ok":
            log.warning("readiness_check_failed", check=item.name, detail=item.detail)
    status_code = 200 if report.status == "ok" else 503
    return JSONResponse(
        status_code=status_code,
        content=report.model_dump(mode="json", exclude_none=True),
    )
