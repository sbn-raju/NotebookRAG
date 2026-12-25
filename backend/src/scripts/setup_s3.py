"""Create and configure the S3 bucket named by S3_BUCKET. Safe to re-run.

Run:  python -m src.scripts.setup_s3          (asks before changing anything)
      python -m src.scripts.setup_s3 --yes

Needs credentials that may administer the bucket; the API itself needs
far less (see the policy in the README). Public access stays blocked and ACLs stay disabled:
those are S3's defaults for new buckets, so they are not touched here.
"""

import json
import sys
from typing import Any

from botocore.exceptions import BotoCoreError, ClientError

from src.core.config import Settings, get_settings
from src.services.storage import create_s3_client


def ensure_bucket(s3: Any, settings: Settings) -> None:
    bucket, region = settings.s3_bucket, settings.aws_region
    try:
        s3.head_bucket(Bucket=bucket)
        print(f"Bucket {bucket} already exists")
        return
    except ClientError as e:
        if e.response["ResponseMetadata"]["HTTPStatusCode"] != 404:
            raise  # 403: owned by someone else or no permission; 301: wrong region
    args: dict[str, Any] = {"Bucket": bucket}
    if region != "us-east-1":  # us-east-1 rejects an explicit LocationConstraint
        args["CreateBucketConfiguration"] = {"LocationConstraint": region}
    if bucket.endswith("-an"):  # name reserved to this account and region
        args["BucketNamespace"] = "account-regional"
    s3.create_bucket(**args)
    s3.get_waiter("bucket_exists").wait(Bucket=bucket)
    print(f"Created bucket {bucket} in {region}")


def require_https(s3: Any, bucket: str) -> None:
    """Add the HTTPS-only statement, keeping any other statements in the policy."""
    try:
        policy = json.loads(s3.get_bucket_policy(Bucket=bucket)["Policy"])
    except ClientError as e:
        if e.response["Error"]["Code"] != "NoSuchBucketPolicy":
            raise
        policy = {"Version": "2012-10-17", "Statement": []}
    statements = policy["Statement"]
    if isinstance(statements, dict):  # a single statement may be a bare object
        statements = [statements]
    policy["Statement"] = [s for s in statements if s.get("Sid") != "DenyInsecureTransport"] + [{
        "Sid": "DenyInsecureTransport",
        "Effect": "Deny",
        "Principal": "*",
        "Action": "s3:*",
        "Resource": [f"arn:aws:s3:::{bucket}", f"arn:aws:s3:::{bucket}/*"],
        "Condition": {"Bool": {"aws:SecureTransport": "false"}},
    }]
    s3.put_bucket_policy(Bucket=bucket, Policy=json.dumps(policy))


def configure_bucket(s3: Any, settings: Settings) -> None:
    bucket = settings.s3_bucket
    s3.put_bucket_versioning(Bucket=bucket, VersioningConfiguration={"Status": "Enabled"})
    print("Enabled versioning")

    s3.put_bucket_encryption(Bucket=bucket, ServerSideEncryptionConfiguration={"Rules": [{
        "ApplyServerSideEncryptionByDefault": {"SSEAlgorithm": "AES256"},
        "BucketKeyEnabled": True,
        "BlockedEncryptionTypes": {"EncryptionType": ["SSE-C"]},
    }]})
    print("Set default encryption (SSE-S3)")

    if (settings.s3_endpoint_url or "").startswith("http://"):
        # Local MinIO without TLS: the policy would block every request.
        print("Skipped HTTPS-only policy (http:// endpoint)")
    else:
        require_https(s3, bucket)
        print("Set HTTPS-only bucket policy")

    # Without this rule the browser blocks the direct upload.
    s3.put_bucket_cors(Bucket=bucket, CORSConfiguration={"CORSRules": [{
        "AllowedOrigins": settings.cors_origin_list,
        "AllowedMethods": ["PUT"],
        "AllowedHeaders": ["Content-Type"],
        "MaxAgeSeconds": 3000,
    }]})
    print(f"Allowed browser uploads from {', '.join(settings.cors_origin_list)}")


def main() -> int:
    settings = get_settings()
    print(f"Bucket: {settings.s3_bucket}  Region: {settings.aws_region}")
    print("Creates the bucket if missing, then sets versioning, encryption, an HTTPS-only\n"
          "policy statement and CORS. Existing CORS and encryption settings are replaced.")
    if "--yes" not in sys.argv[1:] and input("Continue? [y/N] ").strip().lower() != "y":
        return 1
    s3 = create_s3_client(settings)
    try:
        ensure_bucket(s3, settings)
        configure_bucket(s3, settings)
    except (ClientError, BotoCoreError) as e:
        print(f"Failed: {e}", file=sys.stderr)
        return 1
    print("Done")
    return 0


if __name__ == "__main__":
    sys.exit(main())
