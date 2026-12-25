import logging
from contextlib import AsyncExitStack, asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from src.api.auth import router as auth_router
from src.api.chat import router as chat_router
from src.api.health import router as health_router
from src.api.sessions import router as sessions_router
from src.api.sources import router as sources_router
from src.core.config import get_settings
from src.db.mongo import close_mongo, connect_mongo
from src.services.embeddings import close_openai
from src.services.messaging import close_rabbitmq, connect_rabbitmq
from src.services.redis_client import close_redis, connect_redis
from src.services.vectorstore import close_qdrant, connect_qdrant

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    if settings.jwt_secret is None:
        raise RuntimeError("JWT_SECRET is not set (see backend/.env.example)")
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
        stack.push_async_callback(close_openai)  # the client is created on first use
        yield


app = FastAPI(title="NotebookRAG API", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=get_settings().cors_origin_list,
    allow_credentials=True,  # the refresh-token cookie
    allow_methods=["GET", "POST", "PATCH", "DELETE"],
    allow_headers=["Authorization", "Content-Type"],
)
app.include_router(health_router)
for router in (auth_router, sessions_router, sources_router, chat_router):
    app.include_router(router, prefix="/api/v1")
