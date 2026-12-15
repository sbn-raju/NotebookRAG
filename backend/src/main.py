import logging
from contextlib import AsyncExitStack, asynccontextmanager

from fastapi import FastAPI

from src.api.health import router as health_router
from src.core.config import get_settings
from src.db.mongo import close_mongo, connect_mongo
from src.services.messaging import close_rabbitmq, connect_rabbitmq
from src.services.redis_client import close_redis, connect_redis
from src.services.vectorstore import close_qdrant, connect_qdrant

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    # Connect once per process; the exit stack closes only what succeeded,
    # in reverse order, even if a later connection fails at startup.
    async with AsyncExitStack() as stack:
        await connect_mongo(settings)
        stack.push_async_callback(close_mongo)
        await connect_qdrant(settings)
        stack.push_async_callback(close_qdrant)
        await connect_redis(settings)
        stack.push_async_callback(close_redis)
        await connect_rabbitmq(settings)
        stack.push_async_callback(close_rabbitmq)
        yield


app = FastAPI(title="NotebookRAG API", lifespan=lifespan)
app.include_router(health_router)
