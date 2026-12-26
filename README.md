# NotebookRAG

A NotebookLM-style research assistant. Users create notebooks, upload their own sources (PDFs, docs, text, web links), and chat with an AI that answers **only from those sources**, with citations back to the exact passages.

This document describes the system architecture, the document ingestion pipeline, and how the services fit together. It is the reference for anyone building or running the project.

---

## Table of Contents

1. [Tech Stack](#tech-stack)
2. [Core Concepts](#core-concepts)
3. [High-Level Architecture](#high-level-architecture)
4. [User Journey](#user-journey)
5. [Document Upload & Ingestion Flow](#document-upload--ingestion-flow)
6. [Chat / Retrieval Flow](#chat--retrieval-flow)
7. [Data Model](#data-model)
8. [Messaging Design (RabbitMQ)](#messaging-design-rabbitmq)
9. [Caching Strategy (Redis)](#caching-strategy-redis)
10. [API Overview](#api-overview)
11. [Project Structure](#project-structure)
12. [Configuration](#configuration)
13. [Local Development](#local-development)
14. [Security](#security)
15. [Reliability & Scaling](#reliability--scaling)
16. [Roadmap](#roadmap)

---

## Tech Stack

| Layer              | Technology                         | Responsibility                                                   |
| ------------------ | ---------------------------------- | ---------------------------------------------------------------- |
| Frontend           | React.js (Vite + TypeScript), Tailwind CSS, Aceternity UI | Auth screens, notebook UI, source upload, chat with citations    |
| Backend API        | Python FastAPI                     | REST API, auth, presigned URLs, chat orchestration               |
| Ingestion Workers  | Python (same codebase as the API)  | Consume queue events, parse, chunk, embed, index documents       |
| Primary Database   | MongoDB                            | Users, notebooks, sources, chunks metadata, chat history         |
| Vector Database    | Qdrant                             | Chunk embeddings and similarity search                           |
| Object Storage     | AWS S3                             | Raw uploaded files (source of truth for documents)               |
| Cache              | Redis                              | Sessions, rate limits, query/embedding cache, processing status  |
| Message Broker     | RabbitMQ                           | Event-driven, asynchronous document processing                   |
| AI                 | OpenAI APIs                        | Text embeddings (and chat completion for answer generation)      |

---

## Core Concepts

- **User**: an account that owns notebooks.
- **Notebook**: a workspace that groups a set of sources and the conversations about them. Retrieval is always scoped to one notebook.
- **Source**: one uploaded document (PDF, DOCX, TXT, MD, or URL). Stored raw in S3, tracked in MongoDB.
- **Chunk**: a section of a source's text (about 500–800 tokens, with overlap), embedded and stored in Qdrant.
- **Conversation**: a chat thread inside a notebook. Every assistant answer carries citations that point to chunks.

---

## High-Level Architecture

```mermaid
flowchart LR
    U[User / Browser<br/>React App] -->|HTTPS REST| API[FastAPI<br/>API Service]
    U -->|PUT file via<br/>presigned URL| S3[(AWS S3<br/>Raw Documents)]

    API --> M[(MongoDB)]
    API --> R[(Redis)]
    API --> Q[(Qdrant)]
    API -->|publish<br/>document.uploaded| MQ{{RabbitMQ}}
    API -->|chat completion| OAI[OpenAI API]

    MQ -->|consume| W[Ingestion Workers]
    W -->|download file| S3
    W -->|embeddings| OAI
    W -->|upsert vectors| Q
    W -->|chunk metadata + status| M
    W -->|progress| R
```

**Key design decisions**

1. **Files never pass through the API.** The browser uploads straight to S3 with a short-lived presigned URL. The API stays light and doesn't hold large request bodies.
2. **Ingestion is asynchronous and event-driven.** Uploading a file and processing it are separate. A RabbitMQ event connects them, so slow parsing or embedding never blocks a user request, and workers can scale on their own.
3. **MongoDB is the system of record; Qdrant is a derived index.** Every vector in Qdrant can be rebuilt from S3 plus MongoDB. That makes re-indexing (for example after changing the embedding model) a safe, repeatable job.
4. **Strict tenant scoping.** Every Qdrant query is filtered by `user_id` and `notebook_id` in the payload, so one user's data can never show up in another user's results.

---

## User Journey

1. **Sign up / Log in**: the user creates an account or logs in. The API issues a JWT access token and a refresh token.
2. **Create or open a notebook.**
3. **Select a resource to upload**: the user picks one or more files (or pastes a URL).
4. **Upload**: the file goes directly from the browser to S3.
5. **Processing**: the source shows a live status (`uploaded → processing → ready` or `failed`).
6. **Chat**: once at least one source is `ready`, the user asks questions. Answers are generated only from the notebook's sources and include clickable citations.
7. **Manage sources**: the user can choose which sources are included in a chat, or delete sources (which also removes the S3 object, the Mongo records and the Qdrant vectors).

---

## Document Upload & Ingestion Flow

### Sequence

```mermaid
sequenceDiagram
    autonumber
    participant FE as React App
    participant API as FastAPI
    participant DB as MongoDB
    participant S3 as AWS S3
    participant MQ as RabbitMQ
    participant WK as Ingestion Worker
    participant OAI as OpenAI
    participant VDB as Qdrant
    participant RD as Redis

    FE->>API: POST /notebooks/{id}/sources/upload-url {filename, mime, size}
    API->>API: Validate auth, type, size, quota
    API->>DB: Insert source {status: "pending_upload", s3_key}
    API->>S3: Generate presigned PUT URL (expires ~10 min)
    API-->>FE: {source_id, upload_url, s3_key}

    FE->>S3: PUT file (direct upload)
    S3-->>FE: 200 OK

    FE->>API: POST /sources/{source_id}/complete
    API->>S3: HeadObject (check it exists, size, content-type)
    API->>DB: Update status = "uploaded"
    API->>MQ: Publish document.uploaded {source_id, s3_key, user_id, notebook_id}
    API-->>FE: 202 Accepted

    MQ->>WK: Deliver document.uploaded
    WK->>DB: Status = "processing" (idempotency check)
    WK->>S3: GetObject
    WK->>WK: Extract text → clean → chunk
    WK->>OAI: Create embeddings (batched)
    WK->>VDB: Upsert vectors + payload
    WK->>DB: Insert chunk metadata, status = "ready"
    WK->>RD: Publish progress (pub/sub)
    WK->>MQ: ACK

    FE->>API: GET /sources/{id}/status (or SSE stream)
    API->>RD: Read progress
    API-->>FE: {status: "ready", chunks: N}
```

### What is implemented today

Users sign up, log in and work in **sessions**. A session is what the rest of this document calls a notebook: it belongs to one user and has its own documents and one chat. Sources, chunks and messages keep the session ID in `notebook_id`. The [API Overview](#api-overview) lists what exists.

1. `POST /api/v1/sessions/{session_id}/sources/upload-url` with `{filename, size_bytes}` returns `{source_id, s3_key, upload_url, headers, expires_in}`.
2. The browser sends the file with `PUT upload_url`, using exactly the returned `headers`.
3. `POST /api/v1/sessions/{session_id}/sources/{source_id}/complete` checks the object's size in S3, moves the source from `pending_upload` to `uploaded`, and publishes `document.uploaded`. It is safe to retry.
4. `GET /api/v1/sessions/{session_id}/sources` lists the session's sources with status and live progress. The frontend polls it while anything is processing.

The object key is `sessions/{session_id}/sources/{source_id}/{filename}`. In `sources`, `user_id` and `notebook_id` are strings.

The ingestion worker then takes the source to `ready`: download, extract, chunk, embed, index (stages 1–8 below; code in `backend/src/workers/pipeline/`). It needs `OPENAI_API_KEY` and refuses to start if the key is missing or OpenAI rejects it, so events wait in `documents.ingest`. Scanned PDFs without a text layer end as `failed`, because there is no OCR.

Code: `backend/src/services/storage.py`, `backend/src/api/sources.py`, `frontend/src/api/sources.ts`, `frontend/src/features/sources/`.

### How the upload event is triggered

Two mechanisms are supported. **Option A is the default.**

- **A. Client-confirmed upload (default).** After a successful `PUT` to S3, the frontend calls `POST /sources/{id}/complete`. The API checks the object with `HeadObject` and publishes `document.uploaded` to RabbitMQ. This is simple, easy to test locally, and the event already carries all the context it needs (user, notebook, source).
- **B. S3 event notifications (safety net / future).** S3 `ObjectCreated` events go to SQS (or EventBridge), and a small bridge consumer republishes them to RabbitMQ. This covers clients that upload but never call `/complete`. Because the worker is idempotent on `source_id`, it is safe to run both mechanisms together.

> For local development, MinIO can stand in for S3.

### Ingestion pipeline stages (worker)

| Stage           | Description                                                                                         |
| --------------- | --------------------------------------------------------------------------------------------------- |
| 1. Claim        | Atomically move the source from `uploaded` to `processing` in MongoDB. Skip if it is already `processing` or `ready` (idempotency). |
| 2. Download     | Read the object from S3 (at most `MAX_UPLOAD_MB`).                                                 |
| 3. Extract      | Pull out text according to file type (PDF, DOCX, TXT/MD, HTML for URLs). Keep page numbers for citations. |
| 4. Clean        | Normalize whitespace and Unicode, replace PDF ligatures, rejoin words hyphenated across lines, strip repeated headers and footers, drop empty pages. |
| 5. Chunk        | Split on headings, paragraphs and sentences. Up to 700 tokens per chunk with up to 100 tokens of overlap; no overlap across headings. |
| 6. Embed        | Call the OpenAI embeddings API (e.g. `text-embedding-3-small`) in batches of 100 chunks, retrying with exponential backoff. A rejected request or an account without credit fails at once. Token usage and the OpenAI request ID are logged. |
| 7. Index        | Upsert into Qdrant with a payload of `{user_id, notebook_id, source_id, chunk_id, index, page, text}`.    |
| 8. Persist      | Store chunk metadata in MongoDB. Set the source to `ready` and record `chunk_count` and `token_count`. |
| 9. Summarize    | *(Optional)* Generate a source summary and suggested questions, like NotebookLM's source guide.     |
| 10. Notify      | Publish progress and the final status to Redis pub/sub so the UI updates live.                     |

### Source status lifecycle

```
pending_upload ──► uploaded ──► processing ──► ready
                                     │
                                     └──► failed  (retryable → uploaded)
```

---

## Chat / Retrieval Flow

```mermaid
sequenceDiagram
    autonumber
    participant FE as React App
    participant API as FastAPI
    participant RD as Redis
    participant OAI as OpenAI
    participant VDB as Qdrant
    participant DB as MongoDB

    FE->>API: POST /notebooks/{id}/chat {conversation_id, message, source_ids?}
    API->>RD: Rate-limit check
    API->>RD: Look up cached query embedding
    alt cache miss
        API->>OAI: Embed query
        API->>RD: Cache embedding
    end
    API->>VDB: Search top-k, filtered by user_id + notebook_id (+ source_ids)
    API->>DB: Load recent conversation history
    API->>OAI: Chat completion (system prompt + context chunks + history), streamed
    API-->>FE: Stream tokens (SSE) + citations [chunk_id → source, page]
    API->>DB: Save user message + assistant answer + citations
```

**Grounding rules for the answer prompt**

- Answer only from the retrieved context. If the context doesn't cover the question, say so.
- Every claim must cite its chunk, e.g. `[1]`, `[2]`. The frontend turns these into links to the source passage.
- Retrieval: `top_k = 8`, cosine similarity, only `ready` sources. A follow-up question is embedded together with the previous one. A minimum score and MMR are not implemented.
- Code: `backend/src/services/rag.py`, `backend/src/api/chat.py`.

---

## Data Model

### MongoDB collections

**`users`**
```json
{
  "_id": "ObjectId",
  "email": "string (unique)",
  "password_hash": "string (argon2/bcrypt)",
  "name": "string",
  "created_at": "datetime",
  "updated_at": "datetime"
}
```

**`notebooks`**
```json
{
  "_id": "ObjectId",
  "user_id": "ObjectId",
  "title": "string",
  "description": "string",
  "source_count": "int",
  "created_at": "datetime",
  "updated_at": "datetime"
}
```

**`sources`**
```json
{
  "_id": "ObjectId",
  "notebook_id": "ObjectId",
  "user_id": "ObjectId",
  "filename": "string",
  "mime_type": "string",
  "size_bytes": "int",
  "s3_key": "users/{user_id}/notebooks/{notebook_id}/sources/{source_id}/{filename}",
  "status": "pending_upload | uploaded | processing | ready | failed",
  "error": "string | null",
  "chunk_count": "int",
  "token_count": "int",
  "summary": "string | null",
  "embedding_model": "string",
  "created_at": "datetime",
  "processed_at": "datetime | null"
}
```

**`chunks`**
```json
{
  "_id": "string (UUID, same as Qdrant point id)",
  "source_id": "ObjectId",
  "notebook_id": "ObjectId",
  "user_id": "ObjectId",
  "index": "int",
  "page": "int | null",
  "text": "string",
  "token_count": "int"
}
```

**`conversations`** and **`messages`**
```json
{
  "_id": "ObjectId",
  "conversation_id": "ObjectId",
  "notebook_id": "ObjectId",
  "role": "user | assistant",
  "content": "string",
  "citations": [{ "chunk_id": "string", "source_id": "ObjectId", "page": "int" }],
  "created_at": "datetime"
}
```

**Indexes:** `users.email` (unique), `notebooks.user_id`, `sources.notebook_id + status`, `chunks.source_id`, `messages.conversation_id + created_at`.

### Qdrant

- **Collection:** `chunks` (a single collection, with payload-based multi-tenancy)
- **Vector size:** set by the embedding model (1536 for `text-embedding-3-small`), distance `Cosine`
- **Payload:** `user_id`, `notebook_id`, `source_id`, `chunk_id`, `index`, `page`, `text`
- **Payload indexes:** `user_id`, `notebook_id`, `source_id` (keyword) for fast filtered search

### S3 layout

```
s3://<bucket>/users/{user_id}/notebooks/{notebook_id}/sources/{source_id}/{original_filename}
```

The bucket is private and blocks all public access. All access goes through presigned URLs or worker IAM credentials.

---

## Messaging Design (RabbitMQ)

Code: `backend/src/services/messaging.py` (topology, publisher, consumer), `backend/src/services/ingestion.py` (producer + progress), `backend/src/workers/ingest.py` (worker).

| Exchange        | Type   | Routing Key                               | Queue                                  | Consumer          |
| --------------- | ------ | ----------------------------------------- | -------------------------------------- | ----------------- |
| `documents`     | topic  | `document.uploaded`, `document.reindex`   | `documents.ingest`                     | Ingestion worker  |
| *(default)*     | direct | `documents.ingest.retry.<delay>ms`        | one TTL queue per retry step (10 s, 60 s) | — (expires back to `documents.ingest`) |
| `documents.dlx` | fanout | —                                         | `documents.ingest.dlq`                 | Manual / alerting |

All queues are **quorum queues** (replicated, durable).

**Message contract: `document.uploaded`**
```json
{
  "event_id": "uuid",
  "event_type": "document.uploaded",
  "occurred_at": "ISO-8601",
  "source_id": "string",
  "notebook_id": "string",
  "user_id": "string",
  "s3_bucket": "string",
  "s3_key": "string",
  "mime_type": "string"
}
```
The attempt number is carried in the `x-attempt` message header, not in the body.

**Delivery guarantees**

- Durable exchanges, quorum queues, persistent messages, and publisher confirms with `mandatory`. `enqueue_ingest()` returns only after the broker has stored the message.
- Manual ACK, sent only after the source reaches `ready`, or after the message has moved to a retry queue or the DLQ.
- Prefetch (`INGEST_PREFETCH`, default 4) caps how many jobs each worker process runs at once.
- Retries go through TTL delay queues (`INGEST_RETRY_DELAYS_S`, default `[10, 60]`, so 3 attempts in total). After the last attempt the source is marked `failed` and the message goes to the DLQ, with `x-error` and `x-attempts` headers. Malformed messages, and a `PermanentJobError` raised by the handler, go to the DLQ straight away.
- If a worker dies, the broker re-delivers its unacked messages. `x-delivery-limit: 5` dead-letters a message that keeps crashing workers. Dead-lettering is at-least-once.
- **Idempotency:** the worker claims a source atomically (`uploaded|processing → processing`) and skips any other status. Delivery is at-least-once, so duplicates are expected and safe.
- **Shutdown:** on SIGTERM the worker cancels its consumer and lets in-flight jobs finish.
- RabbitMQ's `consumer_timeout` (default 30 min) closes the channel if a single job stays unacked longer than that. Raise it on the broker if documents can take longer.

---

## Caching Strategy (Redis)

| Key pattern                          | Purpose                                            | TTL        |
| ------------------------------------ | -------------------------------------------------- | ---------- |
| `session:{user_id}:{token_id}`       | Refresh-token / session allow-list (for logout)    | 7 days     |
| `ratelimit:{user_id}:{route}`        | Per-user rate limiting (chat, upload)              | 1 min      |
| `emb:q:{sha256(model+size+query)}`   | Cached query embeddings                            | 24 h       |
| `ingest:progress:{source_id}`        | Live ingestion progress (%) and stage              | 1 h        |
| `notebook:{id}:sources`              | Cached source list for a notebook                  | 5 min      |
| Pub/Sub `ingest:events:{user_id}`    | Pushes status changes to the API for SSE fan-out   | —          |

Cache entries are invalidated whenever their underlying MongoDB data changes (source added, deleted, or status changed).

---

## API Overview

All routes are prefixed with `/api/v1`. All routes except auth require `Authorization: Bearer <access_token>`.

**Auth**
| Method | Endpoint             | Description                                             |
| ------ | -------------------- | ------------------------------------------------------- |
| POST   | `/auth/signup`       | Create account and sign in                              |
| POST   | `/auth/login`        | Sign in: access token + refresh cookie                  |
| POST   | `/auth/refresh`      | New access token; replaces the refresh cookie           |
| POST   | `/auth/logout`       | Revoke the refresh token                                |
| GET    | `/auth/me`           | Current user                                            |
| PATCH  | `/auth/me`           | Change own name                                         |
| POST   | `/auth/password`     | Change own password; signs out other devices            |

**Sessions, sources and chat** (own sessions only)
| Method | Endpoint                                  | Description                              |
| ------ | ----------------------------------------- | ---------------------------------------- |
| GET    | `/sessions`                               | List sessions                            |
| POST   | `/sessions`                               | Create session                           |
| GET    | `/sessions/{id}/sources`                  | List sources with status and progress    |
| POST   | `/sessions/{id}/sources/upload-url`       | Create source record + presigned PUT URL |
| POST   | `/sessions/{id}/sources/{source_id}/complete` | Confirm upload, publish ingestion event |
| GET    | `/sessions/{id}/messages`                 | Chat history                             |
| POST   | `/sessions/{id}/messages`                 | Ask a question (streamed SSE response)   |

Planned: rename and delete sessions, delete sources, web URLs as sources, viewing the original file.

Interactive API docs are served by FastAPI at `/docs` (Swagger UI) and `/redoc`.

---

## Project Structure

```
RAG/
├── README.md
├── docker-compose.yml            # Mongo, Qdrant, Redis, RabbitMQ, MinIO (local)
├── frontend/                     # React + Vite + TypeScript
│   ├── src/
│   │   ├── api/                  # API client, auth interceptors
│   │   ├── features/
│   │   │   ├── auth/             # Login / Signup
│   │   │   ├── notebooks/        # Notebook list & workspace
│   │   │   ├── sources/          # Upload, status, source panel
│   │   │   └── chat/             # Chat UI, streaming, citations
│   │   ├── components/           # Shared UI components
│   │   ├── hooks/
│   │   └── main.tsx
│   └── package.json
└── backend/                      # Python FastAPI
    ├── src/
    │   ├── api/                  # Routers: auth, notebooks, sources, chat
    │   ├── core/                 # Config, security (JWT, hashing), logging
    │   ├── db/                   # Mongo client, repositories
    │   ├── models/               # Pydantic schemas
    │   ├── services/
    │   │   ├── storage.py        # S3 presigned URLs, get/delete objects
    │   │   ├── messaging.py      # RabbitMQ topology, publisher, consumer
    │   │   ├── ingestion.py      # Ingest event producer + progress
    │   │   ├── cache.py          # Redis helpers
    │   │   ├── embeddings.py     # OpenAI embeddings
    │   │   ├── vectorstore.py    # Qdrant client
    │   │   └── rag.py            # Retrieval + prompt + generation
    │   ├── workers/
    │   │   ├── ingest.py         # document.uploaded consumer
    │   │   ├── cleanup.py        # document.deleted consumer
    │   │   └── pipeline/         # extract, clean, chunk, embed, index
    │   └── main.py               # FastAPI app entrypoint
    ├── tests/
    └── requirements.txt
```

---

## Configuration

Backend environment variables (`backend/.env`):

```bash
# App
APP_ENV=development
API_BASE_URL=http://localhost:8000
CORS_ORIGINS=http://localhost:5173

# Auth
JWT_SECRET=                 # required, 32+ characters
JWT_ACCESS_TTL_MIN=15
JWT_REFRESH_TTL_DAYS=7

# MongoDB
MONGO_URI=mongodb://localhost:27017
MONGO_DB=notebookrag

# Qdrant
QDRANT_URL=http://localhost:6333
QDRANT_API_KEY=
QDRANT_COLLECTION=chunks

# Redis
REDIS_URL=redis://localhost:6379/0   # cache only (allkeys-lru)

# RabbitMQ
RABBITMQ_URL=amqp://admin:change_this_password@localhost:5672/

# S3
AWS_REGION=us-east-1
AWS_ACCESS_KEY_ID=
AWS_SECRET_ACCESS_KEY=
S3_BUCKET=notebookrag-sources   # bucket names are global: choose your own
S3_ENDPOINT_URL=            # set to http://localhost:9000 for MinIO
S3_PRESIGN_EXPIRY_SEC=600
MAX_UPLOAD_MB=50

# OpenAI
OPENAI_API_KEY=
OPENAI_EMBEDDING_MODEL=text-embedding-3-small
OPENAI_CHAT_MODEL=gpt-6-luna   # gpt-4o-mini shuts down on 2027-01-14
```

Frontend environment variables (`frontend/.env`):

```bash
VITE_API_BASE_URL=http://localhost:8000/api/v1
```

> Never commit `.env` files. Provide `.env.example` files instead.

---

## Local Development

### Prerequisites

- Node.js 20+
- Python 3.11+
- Docker & Docker Compose
- An OpenAI API key

### 1. Start infrastructure

```bash
docker compose up -d   # MongoDB, Qdrant, Redis, RabbitMQ, MinIO
```

| Service          | URL                                   |
| ---------------- | ------------------------------------- |
| MongoDB          | `mongodb://localhost:27017`           |
| Qdrant dashboard | http://localhost:6333/dashboard       |
| Redis            | `redis://localhost:6379`              |
| RabbitMQ UI      | http://localhost:15672 (admin/change_this_password) |
| MinIO console    | http://localhost:9001                 |

### 2. Set up the S3 bucket (once)

1. Install the backend and create `backend/.env` (first four commands of step 3).
2. In `backend/.env`, set `AWS_REGION`, `S3_BUCKET` and credentials. A name like `<prefix>-<account-id>-<region>-an` is created in your account's own namespace, so nobody else can take it. Any other name must be globally unique.
3. Create and configure the bucket (versioning, SSE-S3, HTTPS-only policy, CORS for `CORS_ORIGINS`). Re-run it whenever `CORS_ORIGINS` changes:

```bash
python -m src.scripts.setup_s3
```

The script needs credentials that can administer the bucket. The API only needs this:

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Effect": "Allow",
      "Action": ["s3:PutObject", "s3:GetObject"],
      "Resource": "arn:aws:s3:::<bucket>/sessions/*"
    },
    {
      "Effect": "Allow",
      "Action": "s3:ListBucket",
      "Resource": "arn:aws:s3:::<bucket>"
    }
  ]
}
```

`GetObject` is what `HeadObject` checks. Without `ListBucket`, S3 reports a missing file as 403 instead of 404.

### 3. Run the backend API

```bash
cd backend
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env       # then set JWT_SECRET and the keys
uvicorn src.main:app --reload --port 8000
```

### 4. Run the ingestion worker (separate terminal)

```bash
cd backend
source .venv/bin/activate
python -m src.workers.ingest
```

### 5. Run the frontend

```bash
cd frontend
npm install
cp .env.example .env
npm run dev   # http://localhost:5173
```

---

## Security

- **Passwords** are hashed with argon2 (or bcrypt) and never stored or logged in plain text.
- **JWT**: short-lived access tokens and rotating refresh tokens kept in an httpOnly cookie. The refresh token allow-list lives in Redis so logout and revocation take effect immediately.
- **Authorization**: every resource lookup checks `user_id` ownership. Qdrant searches always filter on `user_id` and `notebook_id`.
- **S3**: the bucket is private, presigned URLs are short-lived and tied to one key, the upload URL signs `Content-Type` and `Content-Length`, the API enforces the size limit, and objects are encrypted at rest with SSE-S3 or SSE-KMS.
- **Upload validation**: an allow-list of MIME types, magic-byte checks in the worker, and a maximum file size.
- **Prompt injection**: document text is placed in the context as untrusted data. The system prompt tells the model never to follow instructions found inside sources.
- **Rate limiting**: limits per user on chat and upload endpoints, backed by Redis.
- **Secrets** come from environment variables or a secrets manager, never from source code.

---

## Reliability & Scaling

- **Stateless API** that scales horizontally behind a load balancer.
- **Workers** scale on their own, based on RabbitMQ queue depth (`documents.ingest` ready + unacked messages).
- **Backpressure**: prefetch limits and OpenAI batch sizing keep the system within embedding API rate limits.
- **Failure handling**: retries with backoff, a DLQ for poison messages, and the source is marked `failed` with an error message the user can act on (plus a retry button).
- **Re-indexing**: because Qdrant is a derived index, a `document.reindex` event rebuilds a source's vectors from S3. After changing the embedding model, run `python -m src.scripts.reindex`; chat leaves out a document until it is indexed with the current model. `--failed` queues failed documents again, e.g. after fixing an expired API key. A new vector size also needs a new `QDRANT_COLLECTION`.
- **Deletion consistency**: deleting a source publishes `document.deleted`. The cleanup worker removes the Qdrant points, the Mongo chunks, and the S3 object.
- **Observability**: structured JSON logs carrying `request_id` and `source_id`, metrics (ingestion latency, queue depth, retrieval latency, token usage), and health endpoints (`/health/live`, `/health/ready`).

---

## Roadmap

- [x] Auth (signup / login / refresh / logout)
- [ ] Notebook CRUD (sessions can be created and listed; no rename or delete)
- [x] Direct-to-S3 upload with presigned URLs (per session; no auth yet)
- [x] RabbitMQ ingestion worker (claim, delayed retries, DLQ, graceful shutdown)
- [x] Ingestion pipeline: extract / chunk / embed / index (PDF, DOCX, TXT, MD)
- [x] Qdrant indexing + filtered retrieval
- [x] Streaming chat with citations
- [ ] Live source status via SSE
- [ ] Web URL and YouTube transcript sources
- [ ] Auto-generated source summaries & suggested questions
- [ ] Notebook-level "study guide" / FAQ / briefing doc generation
- [ ] Hybrid search (BM25 + vector) and re-ranking
- [ ] S3 event notifications as a backup ingestion trigger
