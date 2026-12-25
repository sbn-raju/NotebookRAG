"""Application settings loaded from environment variables / backend/.env."""

from functools import lru_cache

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore",
                                      env_ignore_empty=True)

    app_env: str = "development"
    cors_origins: str = "http://localhost:5173"  # comma-separated; also applied to the S3 bucket

    # ── Auth ─────────────────────────────────────────────────────────────
    # Signs access and refresh tokens. Changing it signs everyone out.
    jwt_secret: SecretStr | None = Field(default=None, min_length=32)  # required by the API
    jwt_access_ttl_min: int = 15
    jwt_refresh_ttl_days: int = 7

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

    # ── S3 (raw uploaded files) ──────────────────────────────────────────
    aws_region: str = "us-east-1"            # must be the bucket's region
    # Leave the keys unset to use boto3's default chain (AWS_PROFILE, SSO, IAM role).
    aws_access_key_id: SecretStr | None = None
    aws_secret_access_key: SecretStr | None = None
    aws_session_token: SecretStr | None = None  # only for temporary credentials
    s3_bucket: str = "notebookrag-sources"
    s3_endpoint_url: str | None = None       # only for S3-compatible servers (MinIO)
    s3_presign_expiry_sec: int = 600
    max_upload_mb: int = 50

    # ── Ingestion ────────────────────────────────────────────────────────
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

    # ── OpenAI ───────────────────────────────────────────────────────────
    openai_api_key: SecretStr | None = None  # required by the ingestion worker and chat
    # Must be a text-embedding-3 model: vectors are cut to qdrant_vector_size.
    # Changing it means re-indexing every source.
    openai_embedding_model: str = "text-embedding-3-small"
    openai_chat_model: str = "gpt-6-luna"  # gpt-4o-mini shuts down on 2027-01-14

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip().rstrip("/") for o in self.cors_origins.split(",") if o.strip()]

    @property
    def max_upload_bytes(self) -> int:
        return self.max_upload_mb * 1024 * 1024

    @property
    def is_production(self) -> bool:
        return self.app_env.lower() in {"production", "prod"}


@lru_cache
def get_settings() -> Settings:
    return Settings()
