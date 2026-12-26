"""Embedding requests, worker start-up check and re-indexing. OpenAI is faked."""

import json
import uuid

import httpx2
import openai
import pytest
from fastapi.testclient import TestClient

from src.core.config import get_settings
from src.db.mongo import get_db
from src.main import app
from src.scripts import reindex
from src.services import embeddings
from src.workers.ingest import check_embeddings
from tests.test_ingest_worker import _source


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture
def api(client, monkeypatch):
    """A fake OpenAI: records requests and answers out of order, or with `status`."""
    state = {"requests": [], "status": 200}

    def respond(request):
        body = json.loads(request.content)
        state["requests"].append(body)
        if state["status"] != 200:
            return httpx2.Response(state["status"], json={"error": {"message": "no"}})
        data = [{"object": "embedding", "index": i, "embedding": [i + 0.5] * body["dimensions"]}
                for i in range(len(body["input"]))]
        return httpx2.Response(200, json={"object": "list", "model": body["model"], "data": data[::-1],
                                          "usage": {"prompt_tokens": 1, "total_tokens": 1}})

    fake = openai.AsyncOpenAI(api_key="sk-test", max_retries=0,
                              http_client=httpx2.AsyncClient(transport=httpx2.MockTransport(respond)))
    monkeypatch.setattr(embeddings, "_client", fake)
    monkeypatch.setattr(embeddings, "INGEST_RETRIES", 0)
    yield state
    client.portal.call(fake.close)


def test_vectors_keep_the_order_of_the_texts(client, api):
    vectors = client.portal.call(embeddings.embed_texts, ["a", "b", "c"])
    assert [v[0] for v in vectors] == [0.5, 1.5, 2.5]
    settings = get_settings()
    [request] = api["requests"]
    assert (request["model"], request["dimensions"]) == (settings.openai_embedding_model, settings.qdrant_vector_size)


def test_repeated_question_is_embedded_once(client, api):
    question = f"What is {uuid.uuid4()}?"
    first = client.portal.call(embeddings.embed_query, question)
    assert client.portal.call(embeddings.embed_query, question) == first == [0.5] * get_settings().qdrant_vector_size
    assert len(api["requests"]) == 1


def test_worker_refuses_a_rejected_key_but_survives_an_outage(client, api):
    api["status"] = 503
    client.portal.call(check_embeddings)

    async def rejected():
        with pytest.raises(SystemExit, match="OPENAI_"):
            await check_embeddings()

    api["status"] = 401
    client.portal.call(rejected)


def test_reindex_queues_matching_sources_and_undoes_a_failed_publish(client, monkeypatch):
    queued, broken = [], False

    async def enqueue(source, event_type):
        if broken:
            raise RuntimeError("broker down")
        queued.append((source["_id"], event_type))

    monkeypatch.setattr(reindex, "enqueue_ingest", enqueue)

    async def run():
        nonlocal broken
        sources = get_db().sources
        src, other = await _source("failed"), await _source("processing")
        query = {"_id": {"$in": [src["_id"], other["_id"]]}, "status": "failed"}
        try:
            broken = True
            with pytest.raises(RuntimeError):
                await reindex.queue_sources(query)
            assert (await sources.find_one({"_id": src["_id"]}))["status"] == "failed"
            broken = False
            assert await reindex.queue_sources(query) == 1
            assert queued == [(src["_id"], "document.reindex")]
            assert (await sources.find_one({"_id": src["_id"]}))["status"] == "uploaded"
            assert (await sources.find_one({"_id": other["_id"]}))["status"] == "processing"
        finally:
            await sources.delete_many({"_id": {"$in": [src["_id"], other["_id"]]}})

    client.portal.call(run)
