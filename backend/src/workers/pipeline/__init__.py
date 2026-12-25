"""Ingestion pipeline: download → extract → chunk → embed → index."""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from typing import Any

from src.core.config import get_settings
from src.services.embeddings import embed_texts
from src.services.messaging import PermanentJobError
from src.services.storage import download
from src.workers.pipeline.chunk import chunk_pages
from src.workers.pipeline.extract import extract
from src.workers.pipeline.index import delete_chunks, index_chunks

logger = logging.getLogger(__name__)

BATCH_SIZE = 100  # chunks per embeddings request (~70k tokens; OpenAI allows 300k)


async def run_pipeline(source: dict[str, Any],
                       progress: Callable[[str, int], Awaitable[None]]) -> dict[str, Any]:
    """Safe to re-run: chunks are overwritten, and leftovers of a longer earlier run removed."""
    await progress("downloading", 5)
    data = await asyncio.to_thread(download, source["s3_key"])
    if data is None:
        raise PermanentJobError("The uploaded file no longer exists")

    # Threads keep the event loop free for RabbitMQ heartbeats and other jobs.
    await progress("extracting", 10)
    pages = await asyncio.to_thread(extract, data, source["mime_type"])
    del data
    await progress("chunking", 20)
    chunks = await asyncio.to_thread(chunk_pages, pages)

    try:
        # Embed and store batch by batch: a large file's vectors don't fit well in memory.
        for start in range(0, len(chunks), BATCH_SIZE):
            await progress("embedding", 25 + 70 * start // len(chunks))
            batch = chunks[start:start + BATCH_SIZE]
            await index_chunks(source, batch, await embed_texts([c.text for c in batch]))
        await delete_chunks(source, from_index=len(chunks))
    except Exception:
        # Don't leave a half-indexed source where searches could find it.
        try:
            await delete_chunks(source)
        except Exception:  # noqa: BLE001 - keep the original error
            logger.exception("Could not remove partial chunks of source %s", source["_id"])
        raise
    return {
        "chunk_count": len(chunks),
        "token_count": sum(c.token_count for c in chunks),
        "embedding_model": get_settings().openai_embedding_model,
    }
