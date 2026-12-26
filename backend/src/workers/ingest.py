"""Ingestion worker: consumes the RabbitMQ queue `documents.ingest`.

Run:  python -m src.workers.ingest
Scale: run more processes. Each one handles up to INGEST_PREFETCH jobs at
once, and RabbitMQ spreads messages across all connected workers.

Per job:
1. Claim: atomically move the source `uploaded|processing → processing` in
   MongoDB. Anything else (ready, failed, deleted) is skipped and acked, so
   duplicate deliveries are harmless.
2. Run the pipeline (src/workers/pipeline: download → extract → chunk → embed → index).
3. Mark `ready`, or on the final failed attempt mark `failed` (the message is
   then dead-lettered). Earlier failures go to a delayed retry queue.
4. Publish progress to Redis for the UI.

SIGTERM/SIGINT stop reading new jobs and let in-flight jobs finish.
"""

import asyncio
import logging
import signal
from collections.abc import Awaitable, Callable
from contextlib import AsyncExitStack
from datetime import UTC, datetime
from typing import Any

from bson import ObjectId
from bson.errors import InvalidId
from pymongo import ReturnDocument

from src.core.config import Settings, get_settings
from src.db.mongo import close_mongo, connect_mongo, get_db
from src.services.embeddings import close_openai, embed_texts
from src.services.ingestion import publish_progress
from src.services.messaging import (
    IngestConsumer,
    Job,
    PermanentJobError,
    close_rabbitmq,
    connect_rabbitmq,
    ingest_topology,
)
from src.services.redis_client import close_redis, connect_redis
from src.services.vectorstore import close_qdrant, connect_qdrant
from src.workers.pipeline import run_pipeline

logger = logging.getLogger(__name__)

ProgressFn = Callable[[str, int], Awaitable[None]]  # (stage, percent)
# Takes the claimed source document; returns chunk_count, token_count and embedding_model.
# Must be idempotent: use deterministic Qdrant point ids and upserts.
Pipeline = Callable[[dict[str, Any], ProgressFn], Awaitable[dict[str, Any]]]

CLAIMABLE = ["uploaded", "processing"]  # "processing" = re-delivery after a crash


def make_handler(pipeline: Pipeline = run_pipeline) -> Callable[[Job], Awaitable[None]]:
    async def handle(job: Job) -> None:
        event = job.data
        try:
            source_id = ObjectId(event["source_id"])
        except (KeyError, InvalidId, TypeError) as e:
            raise PermanentJobError(f"invalid event: {e!r}") from e
        db = get_db()

        source = await db.sources.find_one_and_update(
            {"_id": source_id, "status": {"$in": CLAIMABLE}},
            {"$set": {"status": "processing", "error": None, "processing_started_at": datetime.now(UTC)},
             "$inc": {"attempts": 1}},
            return_document=ReturnDocument.AFTER,
        )
        if source is None:
            logger.info("Skipping job %s: source %s missing or not claimable", job.id, source_id)
            return

        sid, uid = str(source_id), str(source["user_id"])
        logger.info("Processing source %s (job %s, attempt %d)", sid, job.id, job.attempt)
        await publish_progress(uid, sid, "processing", "claimed", 0)

        async def progress(stage: str, percent: int) -> None:
            await publish_progress(uid, sid, "processing", stage, percent)

        try:
            result = await pipeline(source, progress)
        except Exception as e:
            if job.final_attempt or isinstance(e, PermanentJobError):
                await db.sources.update_one(
                    {"_id": source_id, "status": "processing"},
                    {"$set": {"status": "failed", "error": str(e)[:1000]}},
                )
                await publish_progress(uid, sid, "failed", "failed", 0, error=str(e)[:300])
            raise  # queue retries or dead-letters

        await db.sources.update_one(
            {"_id": source_id},
            {"$set": {"status": "ready", "error": None, "processed_at": datetime.now(UTC),
                      "chunk_count": result.get("chunk_count", 0),
                      "token_count": result.get("token_count", 0),
                      "embedding_model": result.get("embedding_model")}},
        )
        await publish_progress(uid, sid, "ready", "done", 100)
        logger.info("Source %s ready", sid)

    return handle


def worker_settings(settings: Settings) -> Settings:
    # mongodb-connection skill: a worker is not a request-serving server.
    # Concurrency is bounded (INGEST_PREFETCH), so a small pool with no
    # pre-warmed idle connections avoids holding ~1 MB/connection on the server.
    return settings.model_copy(update={
        "mongo_min_pool_size": 0,
        "mongo_max_pool_size": max(settings.ingest_prefetch * 2, 10),
    })


async def check_embeddings() -> None:
    """Refuse to start if OpenAI rejects the key, model or vector size: otherwise
    every queued source would be marked failed. An outage is left to the retries."""
    try:
        await embed_texts(["ping"])
    except PermanentJobError as e:
        raise SystemExit(f"{e}. Check the OPENAI_* settings and QDRANT_VECTOR_SIZE.") from e
    except RuntimeError:
        logger.warning("Could not check the embedding service", exc_info=True)


async def run_worker(pipeline: Pipeline = run_pipeline, stop: asyncio.Event | None = None) -> None:
    settings = worker_settings(get_settings())
    if pipeline is run_pipeline and settings.openai_api_key is None:
        # Refuse to start: otherwise every queued source would be marked failed.
        raise SystemExit("OPENAI_API_KEY is not set (backend/.env)")
    stop = stop or asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop.set)

    async with AsyncExitStack() as stack:
        await connect_mongo(settings, appname="notebookrag-ingest-worker")
        stack.push_async_callback(close_mongo)
        await connect_qdrant(settings)
        stack.push_async_callback(close_qdrant)
        await connect_redis(settings)
        stack.push_async_callback(close_redis)
        connection = await connect_rabbitmq(settings, name="notebookrag-ingest-worker")
        stack.push_async_callback(close_rabbitmq)
        stack.push_async_callback(close_openai)  # the client is created on first use
        if pipeline is run_pipeline:
            await check_embeddings()

        consumer = IngestConsumer(connection, ingest_topology(settings), settings.ingest_prefetch)
        logger.info("Ingestion worker started")
        await consumer.run(make_handler(pipeline), stop)
        logger.info("Ingestion worker stopped")


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    asyncio.run(run_worker())
