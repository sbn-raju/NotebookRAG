"""Ingestion over RabbitMQ. Needs the compose services running.

Each test uses its own exchange/queues (unique `base`) so it never touches
the real `documents.*` topology.
"""

import asyncio
import json
import uuid
from contextlib import asynccontextmanager

import aio_pika
import pytest
from bson import ObjectId
from fastapi.testclient import TestClient

from src.db.mongo import get_db
from src.main import app
from src.services.ingestion import enqueue_ingest, progress_key
from src.services.messaging import (
    IngestConsumer,
    IngestTopology,
    PermanentJobError,
    declare_ingest_topology,
    get_rabbitmq,
)
from src.services.redis_client import get_redis
from src.workers.ingest import make_handler


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


async def _source(status="uploaded") -> dict:
    doc = {"_id": ObjectId(), "user_id": ObjectId(), "notebook_id": ObjectId(), "status": status,
           "s3_key": "users/u/notebooks/n/sources/s/a.pdf", "mime_type": "application/pdf"}
    await get_db().sources.insert_one(doc)
    return doc


async def _status(src) -> dict:
    return await get_db().sources.find_one({"_id": src["_id"]})


async def _wait_for(predicate, timeout=5.0):
    deadline = asyncio.get_running_loop().time() + timeout
    while not await predicate():
        if asyncio.get_running_loop().time() > deadline:
            raise AssertionError("condition not met in time")
        await asyncio.sleep(0.05)


@asynccontextmanager
async def _broker(pipeline, *, delays=(0.2,), prefetch=4):
    """Isolated topology + a running consumer. Yields (publish exchange, topology, admin channel)."""
    base = f"test-{uuid.uuid4().hex[:8]}"
    topo = IngestTopology(exchange=base, base=base, retry_delays_s=delays)
    channel = await get_rabbitmq().channel(publisher_confirms=True)
    await declare_ingest_topology(channel, topo)
    exchange = await channel.get_exchange(topo.exchange)
    stop = asyncio.Event()
    consumer = IngestConsumer(get_rabbitmq(), topo, prefetch)
    task = asyncio.create_task(consumer.run(make_handler(pipeline), stop))
    try:
        yield exchange, topo, channel
    finally:
        stop.set()
        await asyncio.wait_for(task, 10)
        for attempt in range(1, topo.max_attempts):
            await channel.queue_delete(topo.retry_queue(attempt)[0])
        for q in (topo.queue, topo.dlq):
            await channel.queue_delete(q)
        await channel.exchange_delete(topo.exchange)
        await channel.exchange_delete(topo.dlx)
        await channel.close()


async def _dlq_message(channel, topo) -> aio_pika.abc.AbstractIncomingMessage | None:
    queue = await channel.get_queue(topo.dlq)
    return await queue.get(fail=False, no_ack=True)


async def _cleanup(*sources):
    for src in sources:
        await get_redis().delete(progress_key(str(src["_id"])))
        await get_db().sources.delete_one({"_id": src["_id"]})


def test_success(client):
    async def run():
        src = await _source()

        async def pipeline(source, progress):
            assert source["status"] == "processing"
            await progress("embedding", 50)
            return {"chunk_count": 7, "token_count": 900}

        async with _broker(pipeline) as (exchange, topo, channel):
            await enqueue_ingest(src, exchange=exchange)
            await _wait_for(lambda: _is(src, "ready"))
        doc = await _status(src)
        assert (doc["chunk_count"], doc["attempts"]) == (7, 1)
        prog = json.loads(await get_redis().get(progress_key(str(src["_id"]))))
        assert prog["status"] == "ready" and prog["percent"] == 100
        await _cleanup(src)

    client.portal.call(run)


async def _is(src, status) -> bool:
    return (await _status(src))["status"] == status


def test_duplicate_delivery_skipped(client):
    async def run():
        src = await _source(status="ready")
        called = []

        async def pipeline(source, progress):
            called.append(1)
            return {}

        async with _broker(pipeline) as (exchange, topo, channel):
            await enqueue_ingest(src, exchange=exchange)
            await asyncio.sleep(0.5)
            assert (await channel.get_queue(topo.queue)).declaration_result.message_count == 0
        assert called == []
        await _cleanup(src)

    client.portal.call(run)


def test_retry_then_success(client):
    async def run():
        src = await _source()
        attempts = []

        async def flaky(source, progress):
            attempts.append(source["attempts"])
            if len(attempts) == 1:
                raise RuntimeError("OpenAI 503")
            return {"chunk_count": 1}

        async with _broker(flaky, delays=(0.2,)) as (exchange, topo, channel):
            await enqueue_ingest(src, exchange=exchange)
            await _wait_for(lambda: _is(src, "ready"))
            assert await _dlq_message(channel, topo) is None
        assert attempts == [1, 2]  # came back via the delayed retry queue
        await _cleanup(src)

    client.portal.call(run)


def test_retries_exhausted_failed_and_dead_lettered(client):
    async def run():
        src = await _source()

        async def broken(source, progress):
            raise RuntimeError("OpenAI 503")

        async with _broker(broken, delays=(0.1, 0.1)) as (exchange, topo, channel):
            await enqueue_ingest(src, exchange=exchange)
            await _wait_for(lambda: _is(src, "failed"))
            await asyncio.sleep(0.2)
            msg = await _dlq_message(channel, topo)
        doc = await _status(src)
        assert doc["attempts"] == 3 and "OpenAI 503" in doc["error"]
        assert msg is not None and msg.headers["x-attempts"] == 3
        assert json.loads(msg.body)["source_id"] == str(src["_id"])
        await _cleanup(src)

    client.portal.call(run)


def test_permanent_error_fails_without_retries(client):
    async def run():
        src = await _source()

        async def unreadable(source, progress):
            raise PermanentJobError("The PDF could not be read")

        async with _broker(unreadable) as (exchange, topo, channel):
            await enqueue_ingest(src, exchange=exchange)
            await _wait_for(lambda: _is(src, "failed"))
            await asyncio.sleep(0.2)
            msg = await _dlq_message(channel, topo)
        assert (await _status(src))["attempts"] == 1
        assert msg is not None and "could not be read" in msg.headers["x-error"]
        await _cleanup(src)

    client.portal.call(run)


def test_malformed_message_dead_lettered(client):
    async def run():
        async def pipeline(source, progress):
            raise AssertionError("must not run")

        async with _broker(pipeline) as (exchange, topo, channel):
            await exchange.publish(aio_pika.Message(b"not json"), routing_key="document.uploaded")
            await exchange.publish(aio_pika.Message(b'{"source_id": "nope"}'), routing_key="document.uploaded")
            await asyncio.sleep(0.5)
            errors = [(await _dlq_message(channel, topo)).headers["x-error"] for _ in range(2)]
        assert "malformed" in errors[0] and "invalid event" in errors[1]

    client.portal.call(run)


def test_shutdown_waits_for_inflight_jobs(client):
    async def run():
        srcs = [await _source() for _ in range(3)]
        started = asyncio.Event()

        async def slow(source, progress):
            started.set()
            await asyncio.sleep(0.5)
            return {"chunk_count": 1}

        async with _broker(slow, prefetch=3) as (exchange, topo, channel):
            for s in srcs:
                await enqueue_ingest(s, exchange=exchange)
            await started.wait()
        # leaving the context sets stop; in-flight jobs finished, none lost
        assert [ (await _status(s))["status"] for s in srcs ] == ["ready"] * 3
        await _cleanup(*srcs)

    client.portal.call(run)
