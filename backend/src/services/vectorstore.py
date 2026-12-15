"""Qdrant connection and collection bootstrap.

Follows the Qdrant skills (skills.qdrant.tech, multitenancy + SDK):
- one collection with payload-based multitenancy, not one per tenant;
- `user_id` is the tenant key (`is_tenant=True`, Qdrant v1.11+);
- `payload_m` is set *before* `m=0`, both at creation time, because changing
  `m` later drops the HNSW graph and forces a reindex;
- every search MUST carry a `user_id` filter (see `tenant_filter`).

Note: `m=0` disables the global HNSW graph, so unfiltered (cross-tenant/admin)
searches become slow. That fits this app: every query is tenant-scoped.
"""

import logging

from qdrant_client import AsyncQdrantClient, models

from src.core.config import Settings

logger = logging.getLogger(__name__)

TENANT_FIELD = "user_id"
KEYWORD_FIELDS = ("user_id", "notebook_id", "source_id")

_client: AsyncQdrantClient | None = None


async def connect_qdrant(settings: Settings) -> AsyncQdrantClient:
    global _client
    if _client is not None:
        return _client

    _client = AsyncQdrantClient(
        url=settings.qdrant_url,  # use https:// in production
        api_key=(settings.qdrant_api_key.get_secret_value() if settings.qdrant_api_key else "") or None,
        prefer_grpc=settings.qdrant_prefer_grpc,
        grpc_port=settings.qdrant_grpc_port,
        timeout=settings.qdrant_timeout_s,
    )
    await ensure_collection(_client, settings.qdrant_collection, settings.qdrant_vector_size)
    logger.info("Connected to Qdrant collection '%s'", settings.qdrant_collection)
    return _client


async def ensure_collection(client: AsyncQdrantClient, name: str, vector_size: int) -> None:
    if not await client.collection_exists(name):
        await client.create_collection(
            collection_name=name,
            vectors_config=models.VectorParams(size=vector_size, distance=models.Distance.COSINE),
            # Per-tenant graphs only; payload_m must be non-zero before m=0.
            hnsw_config=models.HnswConfigDiff(payload_m=16, m=0),
        )
        logger.info("Created Qdrant collection '%s'", name)
    else:
        info = await client.get_collection(name)
        existing = info.config.params.vectors
        if isinstance(existing, models.VectorParams) and existing.size != vector_size:
            raise RuntimeError(
                f"Qdrant collection '{name}' has vector size {existing.size}, "
                f"expected {vector_size}. Re-index into a new collection."
            )

    # Idempotent: creating an existing payload index is a no-op.
    for field in KEYWORD_FIELDS:
        await client.create_payload_index(
            collection_name=name,
            field_name=field,
            field_schema=models.KeywordIndexParams(
                type=models.KeywordIndexType.KEYWORD,
                is_tenant=(field == TENANT_FIELD),
            ),
        )


def tenant_filter(
    user_id: str, notebook_id: str, source_ids: list[str] | None = None
) -> models.Filter:
    """Mandatory filter for every search: without it Qdrant searches all tenants."""
    must: list[models.Condition] = [
        models.FieldCondition(key="user_id", match=models.MatchValue(value=user_id)),
        models.FieldCondition(key="notebook_id", match=models.MatchValue(value=notebook_id)),
    ]
    if source_ids:
        must.append(models.FieldCondition(key="source_id", match=models.MatchAny(any=source_ids)))
    return models.Filter(must=must)


def get_qdrant() -> AsyncQdrantClient:
    if _client is None:
        raise RuntimeError("Qdrant is not connected; call connect_qdrant() at startup")
    return _client


async def ping_qdrant() -> bool:
    try:
        await get_qdrant().get_collections()
        return True
    except Exception:  # noqa: BLE001
        logger.exception("Qdrant health check failed")
        return False


async def close_qdrant() -> None:
    global _client
    if _client is not None:
        await _client.close()
    _client = None
