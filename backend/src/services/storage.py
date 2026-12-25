"""S3 storage: presigned URLs so the browser uploads directly to S3.

Files never pass through the API. The URL is valid for one object key and for
a few minutes, and its signature covers Content-Type and Content-Length, so S3
rejects an upload whose type or size differs from what the API approved.
"""

import re
from functools import lru_cache
from pathlib import PurePosixPath
from typing import Any

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

from src.core.config import Settings, get_settings

# Allowed extensions. The content type comes from here, not from the browser,
# which often reports an empty type (e.g. for .md files).
CONTENT_TYPES = {
    ".pdf": "application/pdf",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".txt": "text/plain",
    ".md": "text/markdown",
}


def create_s3_client(settings: Settings) -> Any:
    def secret(value):
        return value.get_secret_value() if value else None

    return boto3.client(
        "s3",
        region_name=settings.aws_region,
        endpoint_url=settings.s3_endpoint_url,
        # None falls through to boto3's default credential chain.
        aws_access_key_id=secret(settings.aws_access_key_id),
        aws_secret_access_key=secret(settings.aws_secret_access_key),
        aws_session_token=secret(settings.aws_session_token),
        config=Config(
            signature_version="s3v4",
            # Virtual-hosted style yields the regional hostname. The global one
            # can answer with a redirect, which breaks browser CORS requests.
            s3={"addressing_style": "path" if settings.s3_endpoint_url else "virtual"},
            # Don't put SDK checksum parameters in URLs the browser has to match.
            request_checksum_calculation="when_required",
            connect_timeout=5,
            read_timeout=10,
        ),
    )


@lru_cache
def get_s3() -> Any:
    """One client per process; boto3 clients are thread-safe."""
    return create_s3_client(get_settings())


def content_type_for(filename: str) -> str | None:
    return CONTENT_TYPES.get(PurePosixPath(filename).suffix.lower())


def safe_filename(filename: str) -> str:
    """Drop any path and replace characters that are awkward in S3 keys."""
    path = PurePosixPath(filename.replace("\\", "/"))
    stem = re.sub(r"[^\w.-]+", "_", path.stem)[:100]
    return f"{stem}{path.suffix.lower()}"


def source_key(session_id: str, source_id: str, filename: str) -> str:
    return f"sessions/{session_id}/sources/{source_id}/{safe_filename(filename)}"


def presign_upload(key: str, content_type: str, size_bytes: int) -> str:
    settings = get_settings()
    return get_s3().generate_presigned_url(
        "put_object",
        Params={
            "Bucket": settings.s3_bucket,
            "Key": key,
            "ContentType": content_type,
            "ContentLength": size_bytes,
        },
        ExpiresIn=settings.s3_presign_expiry_sec,
    )


def uploaded_size(key: str) -> int | None:
    """Size of the stored object, or None if nothing was uploaded.

    S3 only answers 404 if the caller has s3:ListBucket; without it a missing
    object looks like a 403, which is raised."""
    try:
        return get_s3().head_object(Bucket=get_settings().s3_bucket, Key=key)["ContentLength"]
    except ClientError as e:
        if e.response["ResponseMetadata"]["HTTPStatusCode"] == 404:
            return None
        raise


def download(key: str) -> bytes | None:
    """The object's bytes (at most MAX_UPLOAD_MB), or None if it doesn't exist."""
    s3 = get_s3()
    try:
        with s3.get_object(Bucket=get_settings().s3_bucket, Key=key)["Body"] as body:
            return body.read()
    except s3.exceptions.NoSuchKey:
        return None
