"""OpenAI client and embeddings, for document chunks and for questions."""

import base64
import hashlib
import logging
import time
from array import array

import openai

from src.core.config import get_settings
from src.services.cache import Cache
from src.services.messaging import PermanentJobError

logger = logging.getLogger(__name__)

# The SDK retries rate limits, timeouts and 5xx with exponential backoff, and
# waits as long as OpenAI's Retry-After header asks.
CHAT_RETRIES = 2     # somebody is waiting
INGEST_RETRIES = 10  # about a minute: outlasts a tokens-per-minute limit
QUERY_TIMEOUT_S = 10
QUERY_CACHE_TTL_S = 24 * 3600

_client: openai.AsyncOpenAI | None = None


def get_openai() -> openai.AsyncOpenAI:
    """One client per process, so connections are reused."""
    global _client
    if _client is None:
        key = get_settings().openai_api_key
        if key is None:
            raise RuntimeError("OPENAI_API_KEY is not set")
        _client = openai.AsyncOpenAI(api_key=key.get_secret_value(), max_retries=CHAT_RETRIES, timeout=60)
    return _client


async def close_openai() -> None:
    global _client
    if _client is not None:
        await _client.close()
    _client = None


async def embed_texts(texts: list[str]) -> list[list[float]]:
    """One vector per document chunk, in the same order. Patient with rate limits."""
    return await _embed(get_openai().with_options(max_retries=INGEST_RETRIES), texts)


async def embed_query(text: str) -> list[float]:
    """The vector of a question. Fails fast, and repeated questions come from the cache."""
    settings = get_settings()
    cache = Cache(namespace="emb:q", default_ttl_s=QUERY_CACHE_TTL_S)
    key = hashlib.sha256(
        f"{settings.openai_embedding_model}\n{settings.qdrant_vector_size}\n{text}".encode()).hexdigest()

    async def create() -> str:
        [vector] = await _embed(get_openai().with_options(timeout=QUERY_TIMEOUT_S), [text])
        # Packed 32-bit floats: about 8 KB instead of 30 KB as JSON numbers.
        return base64.b64encode(array("f", vector).tobytes()).decode()

    return array("f", base64.b64decode(await cache.get_or_set(key, create))).tolist()


async def _embed(client: openai.AsyncOpenAI, texts: list[str]) -> list[list[float]]:
    settings = get_settings()
    started = time.perf_counter()
    try:
        response = await client.embeddings.create(
            model=settings.openai_embedding_model,
            input=texts,
            dimensions=settings.qdrant_vector_size,  # always matches the collection
        )
    # These messages reach the user, so they leave out OpenAI's own text, which
    # can quote part of the API key. The original error is chained for the logs.
    except (openai.AuthenticationError, openai.PermissionDeniedError,
            openai.BadRequestError, openai.NotFoundError) as e:
        raise PermanentJobError(f"The embedding service rejected the request ({e.status_code})") from e
    except openai.RateLimitError as e:
        if e.code == "insufficient_quota":  # out of credit: waiting doesn't help
            raise PermanentJobError("The embedding service has no credit left") from e
        raise RuntimeError("The embedding service is unavailable") from e
    except openai.OpenAIError as e:
        raise RuntimeError("The embedding service is unavailable") from e
    # The request ID is what OpenAI support asks for. Never log the texts.
    logger.info("Embedded %d text(s): %d tokens, %.0f ms, request %s", len(texts), response.usage.total_tokens,
                (time.perf_counter() - started) * 1000, response._request_id)
    return [item.embedding for item in sorted(response.data, key=lambda item: item.index)]
