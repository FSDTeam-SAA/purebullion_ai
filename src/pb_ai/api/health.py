"""GET /health (liveness) and GET /health/ready (readiness: database + redis)."""

import asyncio

from fastapi import APIRouter
from fastapi.responses import JSONResponse

from pb_ai.api.deps import ContainerDep

router = APIRouter(tags=["health"])

_CHECK_TIMEOUT_S = 2.0


@router.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/health/ready")
async def ready(container: ContainerDep) -> JSONResponse:
    async def run(check_name: str) -> tuple[str, bool]:
        try:
            ok = await asyncio.wait_for(
                container.health_checks[check_name](), timeout=_CHECK_TIMEOUT_S
            )
        except Exception:
            ok = False
        return check_name, ok

    results = dict(await asyncio.gather(*(run(n) for n in container.health_checks)))
    healthy = all(results.values())
    return JSONResponse(
        {"status": "ok" if healthy else "degraded", "checks": results},
        status_code=200 if healthy else 503,
    )
