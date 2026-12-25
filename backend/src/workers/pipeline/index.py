"""Write a source's chunks to Qdrant and MongoDB.

Chunk IDs depend only on the source and the chunk's position, so a re-run
overwrites earlier chunks instead of duplicating them.
"""

import uuid
from typing import Any

from pymongo import ReplaceOne
from qdrant_client import models

from src.core.config import get_settings
from src.db.mongo import get_db
from src.services.vectorstore import get_qdrant, tenant_filter
from src.workers.pipeline.chunk import Chunk


def chunk_id(source_id: str, index: int) -> str:
    return str(uuid.uuid5(uuid.NAMESPACE_OID, f"{source_id}:{index}"))


async def index_chunks(source: dict[str, Any], chunks: list[Chunk], vectors: list[list[float]]) -> None:
    sid = str(source["_id"])
    ids = [chunk_id(sid, c.index) for c in chunks]
    await get_qdrant().upsert(get_settings().qdrant_collection, wait=True, points=[
        models.PointStruct(id=id_, vector=vector, payload={
            "user_id": str(source["user_id"]),
            "notebook_id": str(source["notebook_id"]),
            "source_id": sid,
            "chunk_id": id_,
            "index": c.index,
            "page": c.page,
            "text": c.text,
        })
        for id_, c, vector in zip(ids, chunks, vectors, strict=True)
    ])
    await get_db().chunks.bulk_write([
        ReplaceOne({"_id": id_}, {
            "source_id": source["_id"],
            "notebook_id": source["notebook_id"],
            "user_id": source["user_id"],
            "index": c.index,
            "page": c.page,
            "text": c.text,
            "token_count": c.token_count,
        }, upsert=True)
        for id_, c in zip(ids, chunks, strict=True)
    ], ordered=False)


async def delete_chunks(source: dict[str, Any], from_index: int = 0) -> None:
    """Delete the source's chunks at `from_index` and above."""
    points = tenant_filter(str(source["user_id"]), str(source["notebook_id"]), [str(source["_id"])])
    points.must.append(models.FieldCondition(key="index", range=models.Range(gte=from_index)))
    await get_qdrant().delete(get_settings().qdrant_collection, wait=True,
                              points_selector=models.FilterSelector(filter=points))
    await get_db().chunks.delete_many({"source_id": source["_id"], "index": {"$gte": from_index}})
