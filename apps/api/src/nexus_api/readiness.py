"""Dependency checks for /readyz.

Failure details are exception type names. Exception text can contain DSNs and
passwords, so it stays out of the response and the logs.
"""

import asyncio
from collections.abc import Awaitable
from typing import Literal

from neo4j import AsyncDriver
from pydantic import BaseModel
from redis.asyncio import Redis
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

CheckName = Literal["postgres", "neo4j", "redis"]
CheckStatus = Literal["ok", "error"]


class CheckResult(BaseModel):
    name: CheckName
    status: CheckStatus
    detail: str | None = None


class Readiness(BaseModel):
    status: CheckStatus
    checks: list[CheckResult]


def readiness_from_checks(checks: list[CheckResult]) -> Readiness:
    healthy = bool(checks) and all(item.status == "ok" for item in checks)
    status: CheckStatus = "ok" if healthy else "error"
    return Readiness(status=status, checks=checks)


async def _probe(name: CheckName, awaitable: Awaitable[object]) -> CheckResult:
    try:
        await awaitable
    except Exception as exc:
        return CheckResult(name=name, status="error", detail=type(exc).__name__)
    return CheckResult(name=name, status="ok")


async def check_postgres(engine: AsyncEngine) -> CheckResult:
    async def _ping() -> None:
        async with engine.connect() as connection:
            await connection.execute(text("SELECT 1"))

    return await _probe("postgres", _ping())


async def check_neo4j(driver: AsyncDriver) -> CheckResult:
    return await _probe("neo4j", driver.verify_connectivity())


async def check_redis(client: Redis) -> CheckResult:
    return await _probe("redis", client.ping())


async def _bounded(name: CheckName, check: Awaitable[CheckResult], timeout_s: float) -> CheckResult:
    try:
        return await asyncio.wait_for(check, timeout_s)
    except TimeoutError:
        return CheckResult(name=name, status="error", detail="TimeoutError")


async def collect_readiness(
    *,
    engine: AsyncEngine,
    neo4j: AsyncDriver,
    redis: Redis,
    timeout_s: float = 3.0,
) -> Readiness:
    checks = await asyncio.gather(
        _bounded("postgres", check_postgres(engine), timeout_s),
        _bounded("neo4j", check_neo4j(neo4j), timeout_s),
        _bounded("redis", check_redis(redis), timeout_s),
    )
    return readiness_from_checks(list(checks))
