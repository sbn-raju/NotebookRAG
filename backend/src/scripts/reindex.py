"""Queue documents for re-indexing from their files in S3.

Run:  python -m src.scripts.reindex            documents embedded with another model
      python -m src.scripts.reindex --failed   documents whose processing failed

Use the first after changing OPENAI_EMBEDDING_MODEL: chat skips a document until
it is indexed with the current model. Use the second after fixing the cause, such
as an expired API key. An ingestion worker has to be running to do the work.
"""

import asyncio
import sys
from contextlib import AsyncExitStack
from typing import Any

from src.core.config import get_settings
from src.db.mongo import close_mongo, connect_mongo, get_db
from src.services.ingestion import enqueue_ingest
from src.services.messaging import close_rabbitmq, connect_rabbitmq


async def queue_sources(query: dict[str, Any]) -> int:
    """Queue every source matching `query`, which must include a status."""
    sources = get_db().sources
    count = 0
    for source in await sources.find(query).to_list():
        # The worker only claims `uploaded` sources, so this has to come first.
        # Matching the old status skips a source that changed in the meantime.
        changed = await sources.update_one({"_id": source["_id"], "status": source["status"]},
                                           {"$set": {"status": "uploaded", "error": None}})
        if not changed.modified_count:
            continue
        try:
            await enqueue_ingest(source, "document.reindex")
        except BaseException:
            await sources.update_one({"_id": source["_id"], "status": "uploaded"},
                                     {"$set": {"status": source["status"], "error": source.get("error")}})
            raise
        count += 1
    return count


async def main(failed: bool) -> None:
    settings = get_settings()
    query = {"status": "failed"} if failed else \
        {"status": "ready", "embedding_model": {"$ne": settings.openai_embedding_model}}
    async with AsyncExitStack() as stack:
        await connect_mongo(settings, appname="notebookrag-reindex")
        stack.push_async_callback(close_mongo)
        await connect_rabbitmq(settings, name="notebookrag-reindex")
        stack.push_async_callback(close_rabbitmq)
        print(f"Queued {await queue_sources(query)} document(s)")


if __name__ == "__main__":
    if set(sys.argv[1:]) - {"--failed"}:
        raise SystemExit(__doc__)
    asyncio.run(main("--failed" in sys.argv))
