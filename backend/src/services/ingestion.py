"""Document ingestion over RabbitMQ: producer side + progress updates.

Flow: API (POST /sources/{id}/complete) → `enqueue_ingest()` → RabbitMQ
exchange `documents` (routing key = event type) → queue `documents.ingest`
→ ingestion workers (`python -m src.workers.ingest`).

Event contract (same fields the README defined for `document.uploaded`):
    {event_id, event_type, occurred_at, source_id, notebook_id, user_id,
     s3_bucket, s3_key, mime_type}
`event_type` is `document.uploaded` or `document.reindex`. For a reindex, set
the source's status back to `uploaded` before enqueueing; the worker only
claims sources in `uploaded` / `processing`.
"""

import json
import logging
import uuid
from datetime import UTC, datetime
from typing import Any, Literal

from redis.exceptions import RedisError

from src.core.config import get_settings
from aio_pika.abc import AbstractExchange

from src.services.messaging import publish
from src.services.redis_client import get_redis

logger = logging.getLogger(__name__)

EventType = Literal["document.uploaded", "document.reindex"]


def build_ingest_event(source: dict[str, Any], event_type: EventType = "document.uploaded") -> dict[str, Any]:
    return {
        "event_id": str(uuid.uuid4()),
        "event_type": event_type,
        "occurred_at": datetime.now(UTC).isoformat(),
        "source_id": str(source["_id"]),
        "notebook_id": str(source["notebook_id"]),
        "user_id": str(source["user_id"]),
        "s3_bucket": get_settings().s3_bucket,
        "s3_key": source["s3_key"],
        "mime_type": source["mime_type"],
    }


async def enqueue_ingest(
    source: dict[str, Any], event_type: EventType = "document.uploaded",
    *, exchange: AbstractExchange | None = None,
) -> str:
    """Publish an ingestion event for a source document; returns its event_id.
    Returns only after RabbitMQ has confirmed the message is stored."""
    event = build_ingest_event(source, event_type)
    await publish(event_type, event, message_id=event["event_id"], exchange=exchange)
    logger.info("Published %s for source %s (event %s)", event_type, event["source_id"], event["event_id"])
    return event["event_id"]


def progress_key(source_id: str) -> str:
    return f"ingest:progress:{source_id}"


async def get_progress(source_ids: list[str]) -> dict[str, dict[str, Any]]:
    """Latest progress by source ID. Best-effort: missing if expired or Redis is down."""
    if not source_ids:
        return {}
    try:
        values = await get_redis().mget([progress_key(i) for i in source_ids])
    except RedisError:
        logger.warning("Could not read ingestion progress", exc_info=True)
        return {}
    return {i: json.loads(v) for i, v in zip(source_ids, values) if v}


def events_channel(user_id: str) -> str:
    return f"ingest:events:{user_id}"


async def publish_progress(
    user_id: str, source_id: str, status: str, stage: str, percent: int, error: str | None = None
) -> None:
    """Store live progress (cache server, 1h TTL) and push it to the user's pub/sub
    channel for SSE. Best-effort: MongoDB holds the authoritative status."""
    payload = {"source_id": source_id, "status": status, "stage": stage, "percent": percent, "error": error}
    s = get_settings()
    try:
        async with get_redis().pipeline(transaction=False) as pipe:
            pipe.set(progress_key(source_id), json.dumps(payload), ex=s.ingest_progress_ttl_s)
            pipe.publish(events_channel(user_id), json.dumps(payload))
            await pipe.execute()
    except RedisError:
        logger.warning("Could not publish progress for source %s", source_id, exc_info=True)
