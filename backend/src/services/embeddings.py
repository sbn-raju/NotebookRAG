"""OpenAI embeddings. Used for chunks now, and for queries once chat exists."""

import openai

from src.core.config import get_settings
from src.services.messaging import PermanentJobError

_client: openai.AsyncOpenAI | None = None


def get_openai() -> openai.AsyncOpenAI:
    global _client
    if _client is None:
        key = get_settings().openai_api_key
        if key is None:
            raise RuntimeError("OPENAI_API_KEY is not set")
        # The SDK retries rate limits, timeouts and 5xx with exponential backoff.
        _client = openai.AsyncOpenAI(api_key=key.get_secret_value(), max_retries=5, timeout=60)
    return _client


async def close_openai() -> None:
    global _client
    if _client is not None:
        await _client.close()
    _client = None


async def embed_texts(texts: list[str]) -> list[list[float]]:
    """One vector per text, in the same order."""
    settings = get_settings()
    try:
        response = await get_openai().embeddings.create(
            model=settings.openai_embedding_model,
            input=texts,
            dimensions=settings.qdrant_vector_size,  # always matches the collection
        )
    # These messages reach the user, so they leave out OpenAI's own text, which
    # can quote part of the API key. The original error is chained for the logs.
    except (openai.AuthenticationError, openai.PermissionDeniedError,
            openai.BadRequestError, openai.NotFoundError) as e:
        raise PermanentJobError(f"The embedding service rejected the request ({e.status_code})") from e
    except openai.OpenAIError as e:
        raise RuntimeError("The embedding service is unavailable") from e
    return [item.embedding for item in sorted(response.data, key=lambda item: item.index)]
