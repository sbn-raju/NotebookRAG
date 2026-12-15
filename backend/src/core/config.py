"""Application settings loaded from environment variables / backend/.env."""

from functools import lru_cache

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_env: str = "development"

    # ── MongoDB ──────────────────────────────────────────────────────────
    mongo_uri: SecretStr = SecretStr("mongodb://localhost:27017")
    mongo_db: str = "notebookrag"
    # Pool sizing follows the mongodb-connection skill's "long-running OLTP
    # server" profile. ASSUMPTION: one FastAPI process per container with
    # moderate concurrency (<~40 concurrent DB ops). Tune once you have
    # metrics: Pool ≈ ops/sec × avg op duration + 10–20%.
    # Server connections = instances × (max_pool + 2) × replica members.
    mongo_max_pool_size: int = 50          # headroom above expected peak concurrency
    mongo_min_pool_size: int = 10          # pre-warmed for bursts; set 0 for workers / serverless
    mongo_max_idle_time_ms: int = 300_000  # 5 min: stable server keeps warm connections
    mongo_connect_timeout_ms: int = 10_000  # fail fast if a node is unreachable
    mongo_socket_timeout_ms: int = 30_000   # short OLTP queries; prevents hung sockets
    mongo_server_selection_timeout_ms: int = 5_000  # quick failover on replica-set changes
    mongo_wait_queue_timeout_ms: int = 5_000  # fail fast instead of queueing forever when pool exhausted

    # ── Qdrant ───────────────────────────────────────────────────────────
    qdrant_url: str = "http://localhost:6333"
    qdrant_api_key: SecretStr | None = None
    qdrant_collection: str = "chunks"
    qdrant_vector_size: int = 1536  # text-embedding-3-small
    qdrant_prefer_grpc: bool = True
    qdrant_grpc_port: int = 6334
    qdrant_timeout_s: int = 30

    # ── Redis (cache only: sessions, rate limits, embeddings, ingest progress) ──
    # Use rediss:// for TLS in production.
    redis_url: SecretStr = SecretStr("redis://localhost:6379/0")
    redis_max_connections: int = 50          # per process
    redis_connect_timeout_s: float = 5.0
    redis_socket_timeout_s: float = 2.0      # cache is best-effort: fail fast, fall back to source
    redis_health_check_interval_s: int = 30
    redis_retry_attempts: int = 3
    cache_default_ttl_s: int = 300

    # ── RabbitMQ (ingestion jobs) ────────────────────────────────────────
    # Use amqps:// for TLS in production.
    rabbitmq_url: SecretStr = SecretStr("amqp://admin:change_this_password@localhost:5672/")
    rabbitmq_heartbeat_s: int = 30           # detect dead TCP connections

    # ── Ingestion ────────────────────────────────────────────────────────
    s3_bucket: str = "notebookrag-sources"
    # Concurrent jobs per worker process. Ingestion is I/O-heavy and slow
    # (download, OpenAI embeddings), so keep this low and scale out with processes.
    # prefetch = max unacked messages per worker process = concurrent jobs.
    # Ingestion is I/O-heavy and slow (download, OpenAI embeddings), so keep
    # it low and scale out with more processes.
    ingest_prefetch: int = 4
    # Attempts = len(delays) + 1. Each failed attempt waits in a TTL "retry"
    # queue for the next delay, then returns to the main queue.
    ingest_retry_delays_s: list[int] = [10, 60]
    ingest_progress_ttl_s: int = 3600

    @property
    def is_production(self) -> bool:
        return self.app_env.lower() in {"production", "prod"}


@lru_cache
def get_settings() -> Settings:
    return Settings()
