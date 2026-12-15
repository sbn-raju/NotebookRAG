"""Integration tests: need `docker compose up -d mongodb qdrant redis`."""

import uuid

import pytest
from fastapi.testclient import TestClient
from qdrant_client import models

from src.core.config import get_settings
from src.db.mongo import get_db
from src.main import app
from src.services.cache import Cache
from src.services.redis_client import get_redis
from src.services.vectorstore import get_qdrant, tenant_filter


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:  # runs lifespan: connects all three services
        yield c


def test_health(client):
    assert client.get("/health/live").json() == {"status": "ok"}
    r = client.get("/health/ready")
    assert r.status_code == 200, r.text
    assert r.json()["checks"] == {"mongodb": True, "qdrant": True, "redis": True, "rabbitmq": True}


def test_roundtrips(client):
    s = get_settings()

    async def run():
        # MongoDB
        db = get_db()
        res = await db.healthcheck.insert_one({"k": "v"})
        assert await db.healthcheck.find_one({"_id": res.inserted_id})
        await db.healthcheck.drop()

        # Qdrant: collection config + tenant-isolated search
        q = get_qdrant()
        info = await q.get_collection(s.qdrant_collection)
        assert info.config.hnsw_config.m == 0 and info.config.hnsw_config.payload_m == 16
        assert set(info.payload_schema) >= {"user_id", "notebook_id", "source_id"}
        vec = [0.1] * s.qdrant_vector_size
        ids = [str(uuid.uuid4()), str(uuid.uuid4())]
        await q.upsert(s.qdrant_collection, wait=True, points=[
            models.PointStruct(id=ids[0], vector=vec, payload={"user_id": "u1", "notebook_id": "n1", "source_id": "s1"}),
            models.PointStruct(id=ids[1], vector=vec, payload={"user_id": "u2", "notebook_id": "n1", "source_id": "s1"}),
        ])
        hits = (await q.query_points(s.qdrant_collection, query=vec, query_filter=tenant_filter("u1", "n1"), limit=10)).points
        assert [h.id for h in hits] == [ids[0]]  # u2's point never leaks
        await q.delete(s.qdrant_collection, points_selector=models.PointIdsList(points=ids), wait=True)

        # Redis
        r = get_redis()
        await r.set("test:key", "value", ex=10)
        assert await r.get("test:key") == "value"
        assert 0 < await r.ttl("test:key") <= 10
        await r.delete("test:key")

    client.portal.call(run)


def test_cache(client):
    async def run():
        cache = Cache(namespace=f"test-{uuid.uuid4().hex[:8]}")
        assert await cache.get_json("k") is None
        calls = 0

        async def factory():
            nonlocal calls
            calls += 1
            return {"n": 1}

        assert await cache.get_or_set("k", factory, ttl_s=30) == {"n": 1}
        assert await cache.get_or_set("k", factory, ttl_s=30) == {"n": 1}
        assert calls == 1  # second call served from cache
        await cache.delete("k")
        assert await cache.get_json("k") is None

    client.portal.call(run)
