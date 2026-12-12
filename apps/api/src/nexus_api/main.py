"""FastAPI application factory."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import structlog
from fastapi import FastAPI, Request, Response
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint

from nexus_api.resources import Resources
from nexus_api.routes.health import router as health_router
from nexus_api.routes.slack import router as slack_router
from nexus_core.config import get_settings
from nexus_core.observability import setup_logging, setup_telemetry

log = structlog.get_logger()


class AccessLogMiddleware(BaseHTTPMiddleware):
    """Log the method, path, and status. Query strings are omitted."""

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        response = await call_next(request)
        log.info(
            "http_request",
            method=request.method,
            path=request.url.path,
            status_code=response.status_code,
        )
        return response


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    setup_logging(settings.log_level)
    setup_telemetry(settings)
    resources = Resources.open(settings)
    app.state.resources = resources
    log.info("startup", service=settings.otel_service_name, env=settings.env)
    try:
        yield
    finally:
        await resources.close()


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(title="NEXUS", lifespan=lifespan)
    app.add_middleware(AccessLogMiddleware)
    app.include_router(health_router)
    app.include_router(slack_router)
    if settings.otel_enabled:
        from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor

        FastAPIInstrumentor.instrument_app(app)
    return app


app = create_app()
