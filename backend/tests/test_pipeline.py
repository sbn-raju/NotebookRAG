"""Whole pipeline against real MongoDB and Qdrant. S3 and OpenAI are faked."""

import httpx2
import openai
import pytest
from fastapi.testclient import TestClient

from src.core.config import get_settings
from src.db.mongo import get_db
from src.main import app
from src.services import embeddings
from src.services.messaging import PermanentJobError
from src.services.vectorstore import get_qdrant, tenant_filter
from src.workers import pipeline
from tests.test_ingest_worker import _source

LONG = "\n\n".join(f"Paragraph {i} explains one more detail of the plan." for i in range(300)).encode()


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture
def fakes(monkeypatch):
    state = {"file": LONG, "fail_after": None, "batches": 0}

    async def embed(texts):
        if state["batches"] == state["fail_after"]:
            raise RuntimeError("The embedding service is unavailable")
        state["batches"] += 1
        return [[0.1] * get_settings().qdrant_vector_size for _ in texts]

    monkeypatch.setattr(pipeline, "download", lambda key: state["file"])
    monkeypatch.setattr(pipeline, "embed_texts", embed)
    monkeypatch.setattr(pipeline, "BATCH_SIZE", 2)
    return state


async def _run(source):
    async def progress(stage, percent):
        assert 0 <= percent < 100

    return await pipeline.run_pipeline({**source, "mime_type": "text/plain"}, progress)


async def _stored(source):
    """(chunks in MongoDB, points in Qdrant), each ordered by index."""
    docs = await get_db().chunks.find({"source_id": source["_id"]}).sort("index").to_list()
    points, _ = await get_qdrant().scroll(
        get_settings().qdrant_collection, limit=1000,
        scroll_filter=tenant_filter(str(source["user_id"]), str(source["notebook_id"]), [str(source["_id"])]))
    return docs, sorted(points, key=lambda p: p.payload["index"])


async def _remove(source):
    await pipeline.delete_chunks(source)
    await get_db().sources.delete_one({"_id": source["_id"]})


def test_index_and_reindex_shorter_file(client, fakes):
    async def run():
        source = await _source()
        result = await _run(source)
        docs, points = await _stored(source)
        assert result["chunk_count"] == len(docs) == len(points) > 2
        assert result["token_count"] == sum(d["token_count"] for d in docs)
        assert [d["_id"] for d in docs] == [p.id for p in points] == [p.payload["chunk_id"] for p in points]
        assert [d["text"] for d in docs] == [p.payload["text"] for p in points]

        fakes["file"] = b"Now it is short."
        await _run(source)
        docs, points = await _stored(source)
        assert [d["text"] for d in docs] == [p.payload["text"] for p in points] == ["Now it is short."]
        await _remove(source)

    client.portal.call(run)


def test_failure_halfway_leaves_nothing_searchable(client, fakes):
    async def run():
        source = await _source()
        fakes["fail_after"] = 1
        with pytest.raises(RuntimeError, match="unavailable"):
            await _run(source)
        assert await _stored(source) == ([], [])
        await _remove(source)

    client.portal.call(run)


def test_missing_file_is_permanent(client, fakes):
    async def run():
        source = await _source()
        fakes["file"] = None
        with pytest.raises(PermanentJobError, match="no longer exists"):
            await _run(source)
        await _remove(source)

    client.portal.call(run)


@pytest.mark.parametrize(("status", "code", "error"), [
    (401, "invalid_api_key", PermanentJobError),
    (429, "insufficient_quota", PermanentJobError),
    (429, "rate_limit_exceeded", RuntimeError),
    (503, None, RuntimeError),
])
def test_openai_errors_hide_the_key(client, monkeypatch, status, code, error):
    monkeypatch.setattr(embeddings, "INGEST_RETRIES", 0)

    def respond(request):
        return httpx2.Response(status, json={"error": {"message": "Bad API key: sk-secret", "code": code}})

    async def run():
        fake = openai.AsyncOpenAI(api_key="sk-secret", max_retries=0,
                                  http_client=httpx2.AsyncClient(transport=httpx2.MockTransport(respond)))
        monkeypatch.setattr(embeddings, "_client", fake)
        with pytest.raises(error) as caught:
            await embeddings.embed_texts(["hi"])
        assert "sk-secret" not in str(caught.value)
        await fake.close()

    client.portal.call(run)
