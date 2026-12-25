import asyncio
import logging
from datetime import UTC, datetime
from pathlib import PurePath

from aio_pika.exceptions import AMQPError
from botocore.exceptions import BotoCoreError, ClientError
from bson import ObjectId
from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, Field

from src.api.deps import OwnedSession
from src.api.sessions import touch_session
from src.core.config import get_settings
from src.db.mongo import get_db
from src.services.ingestion import enqueue_ingest, get_progress
from src.services.storage import CONTENT_TYPES, content_type_for, presign_upload, source_key, uploaded_size

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/sessions/{session_id}/sources", tags=["sources"])

ENQUEUE_TIMEOUT_S = 10  # don't hang the request while RabbitMQ is reconnecting


class UploadUrlRequest(BaseModel):
    filename: str = Field(min_length=1, max_length=255)
    size_bytes: int = Field(gt=0)


class UploadUrlResponse(BaseModel):
    source_id: str
    s3_key: str
    upload_url: str
    headers: dict[str, str]  # the browser must send exactly these with the PUT
    expires_in: int


class SourceStatus(BaseModel):
    source_id: str
    status: str


class SourceItem(SourceStatus):
    filename: str
    size_bytes: int
    error: str | None
    chunk_count: int | None
    stage: str | None = None  # stage and percent are only set while processing
    percent: int | None = None


@router.get("")
async def list_sources(session: OwnedSession) -> list[SourceItem]:
    """The session's sources, newest first. Uploads that never completed are left out."""
    docs = await get_db().sources.find(
        {"notebook_id": session["_id"], "status": {"$ne": "pending_upload"}},
    ).sort("created_at", -1).to_list()
    progress = await get_progress([str(d["_id"]) for d in docs if d["status"] == "processing"])
    items = []
    for d in docs:
        live = progress.get(str(d["_id"]), {})
        items.append(SourceItem(
            source_id=str(d["_id"]), status=d["status"], filename=d["filename"], size_bytes=d["size_bytes"],
            error=d.get("error"), chunk_count=d.get("chunk_count"),
            stage=live.get("stage"), percent=live.get("percent"),
        ))
    return items


@router.post("/upload-url", status_code=status.HTTP_201_CREATED)
async def create_upload_url(session: OwnedSession, body: UploadUrlRequest) -> UploadUrlResponse:
    """Record a pending source and return a presigned URL to PUT its file straight to S3."""
    settings = get_settings()
    content_type = content_type_for(body.filename)
    if content_type is None:
        raise HTTPException(
            status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            f"Unsupported file type. Allowed: {', '.join(CONTENT_TYPES)}",
        )
    if body.size_bytes > settings.max_upload_bytes:
        raise HTTPException(413, f"File is larger than {settings.max_upload_mb} MB")

    source_id = ObjectId()
    key = source_key(session["_id"], str(source_id), body.filename)
    try:
        # boto3 is synchronous and may do I/O to resolve credentials.
        url = await asyncio.to_thread(presign_upload, key, content_type, body.size_bytes)
    except BotoCoreError as e:  # e.g. NoCredentialsError
        logger.exception("Could not presign an S3 upload")
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "File storage is not available") from e

    await get_db().sources.insert_one({
        "_id": source_id,
        # The worker and Qdrant isolate data by these two fields.
        "user_id": session["user_id"],
        "notebook_id": session["_id"],
        "filename": body.filename,
        "mime_type": content_type,
        "size_bytes": body.size_bytes,
        "s3_key": key,
        "status": "pending_upload",
        "error": None,
        "created_at": datetime.now(UTC),
    })
    return UploadUrlResponse(
        source_id=str(source_id),
        s3_key=key,
        upload_url=url,
        headers={"Content-Type": content_type},
        expires_in=settings.s3_presign_expiry_sec,
    )


@router.post("/{source_id}/complete", status_code=status.HTTP_202_ACCEPTED)
async def complete_upload(session: OwnedSession, source_id: str) -> SourceStatus:
    """Check the file is in S3, mark the source uploaded and queue it for ingestion.

    Safe to call again: a source that is already queued is not queued twice, and
    one that was marked uploaded but could not be queued is queued on the retry.
    """
    if not ObjectId.is_valid(source_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Source not found")
    sources = get_db().sources
    query = {"_id": ObjectId(source_id), "notebook_id": session["_id"]}
    source = await sources.find_one(query)
    if source is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Source not found")
    if source.get("queued_at"):
        return SourceStatus(source_id=source_id, status=source["status"])

    try:
        size = await asyncio.to_thread(uploaded_size, source["s3_key"])
    except (BotoCoreError, ClientError) as e:
        logger.exception("Could not check the upload of source %s", source_id)
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "File storage is not available") from e
    if size != source["size_bytes"]:
        raise HTTPException(status.HTTP_409_CONFLICT, "The file has not been uploaded completely")

    # Must happen before publishing: the worker only claims `uploaded` sources.
    await sources.update_one({**query, "status": "pending_upload"},
                             {"$set": {"status": "uploaded", "uploaded_at": datetime.now(UTC)}})
    try:
        async with asyncio.timeout(ENQUEUE_TIMEOUT_S):
            await enqueue_ingest(source)
    except (AMQPError, OSError, RuntimeError) as e:  # TimeoutError is an OSError
        logger.exception("Could not queue source %s", source_id)
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Could not queue the file. Try again.") from e
    await sources.update_one(query, {"$set": {"queued_at": datetime.now(UTC)}})
    await touch_session(session, title=PurePath(source["filename"]).stem)
    return SourceStatus(source_id=source_id, status="uploaded")
