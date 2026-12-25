"""Upload → complete → ingest queue. Needs the compose services; S3 is faked.

Events go to an isolated exchange, never to the real `documents.*` queues.
"""

import uuid

import pytest
from bson import ObjectId
from fastapi.testclient import TestClient

from src.db.mongo import get_db
from src.main import app
from src.services.ingestion import enqueue_ingest, publish_progress
from tests.accounts import accounts
from tests.test_ingest_worker import _broker, _cleanup, _is, _wait_for

@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture
def api(client, monkeypatch):
    """Signed-in client plus knobs: the size S3 reports, and the events that were queued."""
    state = {"size": None, "queued": [], "broker_down": False}

    async def enqueue(source):
        if state["broker_down"]:
            raise ConnectionError("broker down")
        state["queued"].append(source)

    monkeypatch.setattr("src.api.sources.presign_upload", lambda *args: "https://s3.test/put")
    monkeypatch.setattr("src.api.sources.uploaded_size", lambda key: state["size"])
    monkeypatch.setattr("src.api.sources.enqueue_ingest", enqueue)
    with accounts(client) as people:
        account = people.create()
        session = people.new_session(account)
        state.update(user=account.id, session=session, base=f"/api/v1/sessions/{session}/sources")
        client.headers.update(account.headers)
        yield client, state
        del client.headers["Authorization"]


def _find(client, source_id):
    async def run():
        return await get_db().sources.find_one({"_id": ObjectId(source_id)})

    return client.portal.call(run)


def _start(client, state) -> str:
    r = client.post(f"{state['base']}/upload-url", json={"filename": "a.pdf", "size_bytes": 10})
    assert r.status_code == 201, r.text
    assert r.json()["headers"] == {"Content-Type": "application/pdf"}
    return r.json()["source_id"]


def test_complete_marks_uploaded_and_queues_once(api):
    client, state = api
    sid = _start(client, state)
    doc = _find(client, sid)
    assert (doc["status"], doc["user_id"], doc["notebook_id"]) == ("pending_upload", state["user"], state["session"])
    assert doc["s3_key"] == f"sessions/{state['session']}/sources/{sid}/a.pdf"

    state["size"] = 10
    for _ in range(2):  # the second call is a no-op
        r = client.post(f"{state['base']}/{sid}/complete")
        assert r.status_code == 202 and r.json() == {"source_id": sid, "status": "uploaded"}
    assert [str(s["_id"]) for s in state["queued"]] == [sid]
    assert client.get("/api/v1/sessions").json()[0]["title"] == "a"  # named after its first document


@pytest.mark.parametrize("size", [None, 3])
def test_missing_or_partial_file_is_not_queued(api, size):
    client, state = api
    sid = _start(client, state)
    state["size"] = size
    assert client.post(f"{state['base']}/{sid}/complete").status_code == 409
    assert _find(client, sid)["status"] == "pending_upload" and state["queued"] == []


def test_retry_after_broker_outage(api):
    client, state = api
    sid = _start(client, state)
    state.update(size=10, broker_down=True)
    assert client.post(f"{state['base']}/{sid}/complete").status_code == 503
    state["broker_down"] = False
    assert client.post(f"{state['base']}/{sid}/complete").status_code == 202
    assert len(state["queued"]) == 1


def test_other_session_and_bad_id_are_not_found(api):
    client, state = api
    sid = _start(client, state)
    state["size"] = 10
    assert client.post(f"/api/v1/sessions/{uuid.uuid4()}/sources/{sid}/complete").status_code == 404
    assert client.post(f"{state['base']}/nope/complete").status_code == 404


def test_list_shows_live_progress_for_own_session(api):
    client, state = api
    _start(client, state)  # never completed: not listed
    sid = _start(client, state)
    state["size"] = 10
    client.post(f"{state['base']}/{sid}/complete")
    [item] = client.get(state["base"]).json()
    assert (item["source_id"], item["filename"], item["status"], item["percent"]) == (sid, "a.pdf", "uploaded", None)

    async def process():
        await get_db().sources.update_one({"_id": ObjectId(sid)}, {"$set": {"status": "processing"}})
        await publish_progress(state["user"], sid, "processing", "embedding", 40)

    client.portal.call(process)
    [item] = client.get(state["base"]).json()
    assert (item["status"], item["stage"], item["percent"]) == ("processing", "embedding", 40)
    assert client.get(f"/api/v1/sessions/{uuid.uuid4()}/sources").status_code == 404


def test_worker_accepts_the_queued_source(api):
    client, state = api
    sid = _start(client, state)
    state["size"] = 10
    client.post(f"{state['base']}/{sid}/complete")

    async def run():
        source = state["queued"][0]

        async def pipeline(claimed, progress):
            assert claimed["s3_key"] == source["s3_key"]
            return {"chunk_count": 2}

        async with _broker(pipeline) as (exchange, _topo, _channel):
            await enqueue_ingest(source, exchange=exchange)
            await _wait_for(lambda: _is(source, "ready"))
        await _cleanup(source)

    client.portal.call(run)
