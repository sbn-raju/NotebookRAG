import asyncio

from fastapi import APIRouter, Response, status

from src.db.mongo import ping_mongo
from src.services.messaging import ping_rabbitmq
from src.services.redis_client import ping_redis
from src.services.vectorstore import ping_qdrant

router = APIRouter(prefix="/health", tags=["health"])


@router.get("/live")
async def live() -> dict:
    """Liveness: the process is up. Never checks dependencies (avoids restart storms)."""
    return {"status": "ok"}


@router.get("/ready")
async def ready(response: Response) -> dict:
    """Readiness: all backing services respond. Returns 503 if any are down."""
    results = await asyncio.gather(ping_mongo(), ping_qdrant(), ping_redis(), ping_rabbitmq())
    checks = dict(zip(["mongodb", "qdrant", "redis", "rabbitmq"], results))
    if not all(results):
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return {"status": "ok" if all(results) else "degraded", "checks": checks}
