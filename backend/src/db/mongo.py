"""MongoDB connection (PyMongo async client).

One client per process, created at startup and reused for every request, per
the mongodb-connection skill: connection setup (TCP + TLS + auth) costs
50–500 ms, so never create a client per request.
"""

import logging

from pymongo import ASCENDING, AsyncMongoClient, IndexModel
from pymongo.asynchronous.database import AsyncDatabase

from src.core.config import Settings

logger = logging.getLogger(__name__)

_client: AsyncMongoClient | None = None
_db: AsyncDatabase | None = None


async def connect_mongo(settings: Settings, appname: str = "notebookrag-api") -> AsyncDatabase:
    global _client, _db
    if _db is not None:
        return _db

    # Pool/timeout values and their rationale live in Settings.
    _client = AsyncMongoClient(
        settings.mongo_uri.get_secret_value(),
        maxPoolSize=settings.mongo_max_pool_size,
        minPoolSize=settings.mongo_min_pool_size,
        maxIdleTimeMS=settings.mongo_max_idle_time_ms,
        connectTimeoutMS=settings.mongo_connect_timeout_ms,
        socketTimeoutMS=settings.mongo_socket_timeout_ms,
        serverSelectionTimeoutMS=settings.mongo_server_selection_timeout_ms,
        waitQueueTimeoutMS=settings.mongo_wait_queue_timeout_ms,
        retryWrites=True,
        retryReads=True,
        appname=appname,  # shows up in server logs / currentOp
        tz_aware=True,
    )
    # Fail at startup instead of on the first request.
    await _client.admin.command("ping")
    _db = _client[settings.mongo_db]
    await ensure_indexes(_db)
    logger.info("Connected to MongoDB database '%s'", settings.mongo_db)
    return _db


async def ensure_indexes(db: AsyncDatabase) -> None:
    """Indexes from the README data model. create_indexes is idempotent."""
    await db.users.create_indexes([IndexModel([("email", ASCENDING)], unique=True)])
    await db.notebooks.create_indexes([IndexModel([("user_id", ASCENDING), ("updated_at", ASCENDING)])])
    await db.sources.create_indexes([IndexModel([("notebook_id", ASCENDING), ("status", ASCENDING)])])
    await db.chunks.create_indexes([IndexModel([("source_id", ASCENDING), ("index", ASCENDING)])])
    await db.sessions.create_indexes([IndexModel([("user_id", ASCENDING), ("updated_at", ASCENDING)])])
    await db.messages.create_indexes(
        [IndexModel([("notebook_id", ASCENDING), ("created_at", ASCENDING)])]
    )


def get_db() -> AsyncDatabase:
    if _db is None:
        raise RuntimeError("MongoDB is not connected; call connect_mongo() at startup")
    return _db


async def ping_mongo() -> bool:
    try:
        await get_db().client.admin.command("ping")
        return True
    except Exception:  # noqa: BLE001 - health check must never raise
        logger.exception("MongoDB health check failed")
        return False


async def close_mongo() -> None:
    global _client, _db
    if _client is not None:
        await _client.close()
    _client = _db = None
