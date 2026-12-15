"""RabbitMQ messaging (aio-pika): connection, topology, publisher, consumer.

Topology (declared idempotently by both the API and the workers):

    exchange `documents` (topic, durable)
      ├─ document.uploaded ─┐
      └─ document.reindex  ─┴─► queue `documents.ingest`     (quorum)
                                   │ failed attempt n
                                   ▼
                         `documents.ingest.retry.<delay>s`   (quorum, TTL = delay)
                                   │ TTL expires → back to `documents.ingest`
                                   │
                                   │ last attempt failed / malformed / PermanentJobError
                                   │ or delivery-limit hit (worker crash loop)
                                   ▼
    exchange `documents.dlx` (fanout) ─► queue `documents.ingest.dlq` (quorum)

Guarantees:
- Quorum queues (replicated, durable) with persistent messages.
- Publisher confirms + `mandatory`: `publish` returns only after the broker has
  stored the message, and fails if no queue is bound for the routing key.
- Manual acks: a message is acked only after the handler finishes, or after it
  has been moved to a retry queue or the DLQ. If a worker dies, the broker
  re-delivers its unacked messages.
- `x-delivery-limit` dead-letters a message that keeps crashing workers.
- Dead-lettering is at-least-once (`x-dead-letter-strategy`), so a message
  can't be lost between the main queue and the DLQ.
- Delivery is at-least-once overall, so handlers MUST be idempotent.

Note: RabbitMQ closes a channel whose message stays unacked longer than
`consumer_timeout` (default 30 min). Raise it on the broker if a single
document can take longer than that.
"""

import asyncio
import json
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

import aio_pika
from aio_pika.abc import (
    AbstractChannel,
    AbstractExchange,
    AbstractIncomingMessage,
    AbstractRobustConnection,
)

from src.core.config import Settings

logger = logging.getLogger(__name__)

EXCHANGE = "documents"
INGEST_ROUTING_KEYS = ("document.uploaded", "document.reindex")
DELIVERY_LIMIT = 5  # broker-side redeliveries (crashes/nacks) before dead-lettering


class PermanentJobError(Exception):
    """Raise from a handler when retrying can't help: the message goes straight to the DLQ."""


@dataclass(frozen=True)
class Job:
    id: str
    data: dict[str, Any]
    attempt: int          # 1 on the first try
    final_attempt: bool   # a failure now dead-letters the message


Handler = Callable[[Job], Awaitable[None]]


@dataclass(frozen=True)
class IngestTopology:
    """Names for the ingest queues. `base` is overridable so tests can use isolated queues."""

    exchange: str = EXCHANGE
    base: str = "documents"
    retry_delays_s: tuple[int | float, ...] = (10, 60)
    routing_keys: tuple[str, ...] = field(default=INGEST_ROUTING_KEYS)

    @property
    def queue(self) -> str:
        return f"{self.base}.ingest"

    @property
    def dlx(self) -> str:
        return f"{self.base}.dlx"

    @property
    def dlq(self) -> str:
        return f"{self.base}.ingest.dlq"

    @property
    def max_attempts(self) -> int:
        return len(self.retry_delays_s) + 1

    def retry_queue(self, attempt: int) -> tuple[str, int]:
        """Retry queue and delay (ms) used after `attempt` fails."""
        delay_ms = int(self.retry_delays_s[attempt - 1] * 1000)
        return f"{self.queue}.retry.{delay_ms}ms", delay_ms


# Quorum queues: replicated and durable. At-least-once dead-lettering requires
# reject-publish overflow (a full queue refuses new messages, which surfaces
# as a publish error, instead of dropping old ones).
_QUORUM = {
    "x-queue-type": "quorum",
    "x-dead-letter-strategy": "at-least-once",
    "x-overflow": "reject-publish",
}


async def declare_ingest_topology(channel: AbstractChannel, topo: IngestTopology) -> None:
    exchange = await channel.declare_exchange(topo.exchange, aio_pika.ExchangeType.TOPIC, durable=True)
    dlx = await channel.declare_exchange(topo.dlx, aio_pika.ExchangeType.FANOUT, durable=True)

    dlq = await channel.declare_queue(topo.dlq, durable=True, arguments={"x-queue-type": "quorum"})
    await dlq.bind(dlx)

    queue = await channel.declare_queue(topo.queue, durable=True, arguments={
        **_QUORUM,
        "x-dead-letter-exchange": topo.dlx,
        "x-delivery-limit": DELIVERY_LIMIT,
    })
    for key in topo.routing_keys:
        await queue.bind(exchange, routing_key=key)

    # One delay queue per retry step. No consumers: messages wait out the
    # TTL, then dead-letter back to the main queue via the default exchange.
    for attempt in range(1, topo.max_attempts):
        name, delay_ms = topo.retry_queue(attempt)
        await channel.declare_queue(name, durable=True, arguments={
            **_QUORUM,
            "x-message-ttl": delay_ms,
            "x-dead-letter-exchange": "",
            "x-dead-letter-routing-key": topo.queue,
        })


# ── Connection ───────────────────────────────────────────────────────────────

_connection: AbstractRobustConnection | None = None
_publish_channel: AbstractChannel | None = None
_exchange: AbstractExchange | None = None


async def connect_rabbitmq(settings: Settings, name: str = "notebookrag-api") -> AbstractRobustConnection:
    """One robust connection per process: aio-pika reconnects automatically
    and restores channels, exchanges, queues and consumers."""
    global _connection, _publish_channel, _exchange
    if _connection is not None:
        return _connection
    _connection = await aio_pika.connect_robust(
        settings.rabbitmq_url.get_secret_value(),
        heartbeat=settings.rabbitmq_heartbeat_s,
        client_properties={"connection_name": name},  # shown in the management UI
    )
    # Dedicated publishing channel with publisher confirms.
    _publish_channel = await _connection.channel(publisher_confirms=True)
    await declare_ingest_topology(_publish_channel, ingest_topology(settings))
    _exchange = await _publish_channel.get_exchange(EXCHANGE)
    logger.info("Connected to RabbitMQ")
    return _connection


def ingest_topology(settings: Settings) -> IngestTopology:
    return IngestTopology(retry_delays_s=tuple(settings.ingest_retry_delays_s))


def get_rabbitmq() -> AbstractRobustConnection:
    if _connection is None:
        raise RuntimeError("RabbitMQ is not connected; call connect_rabbitmq() at startup")
    return _connection


async def ping_rabbitmq() -> bool:
    return _connection is not None and not _connection.is_closed


async def close_rabbitmq() -> None:
    global _connection, _publish_channel, _exchange
    if _connection is not None:
        await _connection.close()  # also closes its channels
    _connection = _publish_channel = _exchange = None


async def publish(
    routing_key: str, body: dict[str, Any], *, message_id: str,
    exchange: AbstractExchange | None = None,
) -> None:
    """Publish a persistent JSON message. Returns once the broker confirms it.
    Raises if the broker rejects it or no queue is bound (mandatory)."""
    target = exchange or _exchange
    if target is None:
        raise RuntimeError("RabbitMQ is not connected; call connect_rabbitmq() at startup")
    await target.publish(
        aio_pika.Message(
            body=json.dumps(body).encode(),
            content_type="application/json",
            delivery_mode=aio_pika.DeliveryMode.PERSISTENT,
            message_id=message_id,
            headers={"x-attempt": 1},
        ),
        routing_key=routing_key,
        mandatory=True,
    )


# ── Consumer ─────────────────────────────────────────────────────────────────

class IngestConsumer:
    """Consumes the ingest queue with manual acks, delayed retries and a DLQ."""

    def __init__(self, connection: AbstractRobustConnection, topo: IngestTopology, prefetch: int):
        self.connection = connection
        self.topo = topo
        self.prefetch = prefetch
        self._inflight: set[asyncio.Task] = set()

    async def run(self, handler: Handler, stop: asyncio.Event) -> None:
        """Consume until `stop` is set, then stop taking new messages and let
        in-flight jobs finish before returning."""
        channel = await self.connection.channel(publisher_confirms=True)
        # prefetch = max unacked messages delivered to this worker = concurrency.
        await channel.set_qos(prefetch_count=self.prefetch)
        await declare_ingest_topology(channel, self.topo)
        queue = await channel.get_queue(self.topo.queue)
        dlx = await channel.get_exchange(self.topo.dlx)

        async def on_message(message: AbstractIncomingMessage) -> None:
            task = asyncio.current_task()
            if task is not None:
                self._inflight.add(task)
            try:
                await self._handle(channel, dlx, message, handler)
            finally:
                if task is not None:
                    self._inflight.discard(task)

        tag = await queue.consume(on_message, no_ack=False)
        logger.info("Consuming %s (prefetch=%d)", self.topo.queue, self.prefetch)
        try:
            await stop.wait()
        finally:
            await queue.cancel(tag)  # no new deliveries
            if self._inflight:
                logger.info("Waiting for %d in-flight job(s)", len(self._inflight))
                await asyncio.gather(*self._inflight, return_exceptions=True)
            await channel.close()

    async def _handle(
        self, channel: AbstractChannel, dlx: AbstractExchange,
        message: AbstractIncomingMessage, handler: Handler,
    ) -> None:
        headers = dict(message.headers or {})
        attempt = int(headers.get("x-attempt", 1))
        try:
            data = json.loads(message.body)
            if not isinstance(data, dict):
                raise ValueError("payload is not a JSON object")
        except ValueError as e:
            await self._dead_letter(dlx, message, f"malformed message: {e!r}", attempt)
            return

        job = Job(id=message.message_id or "", data=data, attempt=attempt,
                  final_attempt=attempt >= self.topo.max_attempts)
        try:
            await handler(job)
        except asyncio.CancelledError:
            raise  # unacked: the broker re-delivers it when the channel closes
        except PermanentJobError as e:
            await self._dead_letter(dlx, message, repr(e), attempt)
            return
        except Exception as e:  # noqa: BLE001
            logger.exception("Job %s failed (attempt %d/%d)", job.id, attempt, self.topo.max_attempts)
            if job.final_attempt:
                await self._dead_letter(dlx, message, repr(e), attempt)
            else:
                await self._retry(channel, message, attempt, repr(e))
            return
        await message.ack()

    async def _retry(self, channel: AbstractChannel, message: AbstractIncomingMessage,
                     attempt: int, error: str) -> None:
        queue_name, delay_ms = self.topo.retry_queue(attempt)
        # Publish (confirmed) first, then ack: a crash in between only
        # duplicates the job, which idempotent handlers tolerate.
        await channel.default_exchange.publish(
            self._copy(message, {"x-attempt": attempt + 1, "x-last-error": error[:1000]}),
            routing_key=queue_name, mandatory=True,
        )
        await message.ack()
        logger.info("Job %s retrying in %d ms (attempt %d)", message.message_id, delay_ms, attempt + 1)

    async def _dead_letter(self, dlx: AbstractExchange, message: AbstractIncomingMessage,
                           error: str, attempt: int) -> None:
        await dlx.publish(
            self._copy(message, {"x-error": error[:2000], "x-attempts": attempt,
                                 "x-original-queue": self.topo.queue}),
            routing_key="",
        )
        await message.ack()
        logger.error("Job %s dead-lettered after %d attempt(s): %s", message.message_id, attempt, error)

    @staticmethod
    def _copy(message: AbstractIncomingMessage, extra_headers: dict[str, Any]) -> aio_pika.Message:
        return aio_pika.Message(
            body=message.body,
            content_type=message.content_type,
            delivery_mode=aio_pika.DeliveryMode.PERSISTENT,
            message_id=message.message_id,
            headers={**(message.headers or {}), **extra_headers},
        )
