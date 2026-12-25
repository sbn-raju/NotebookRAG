"""Upload URL signing and validation. Needs no running services."""

import uuid
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi.testclient import TestClient

from src.api.deps import owned_session
from src.core.config import Settings
from src.main import app
from src.services import storage

SESSION = str(uuid.uuid4())
URL = f"/api/v1/sessions/{SESSION}/sources/upload-url"


@pytest.fixture
def client(monkeypatch):
    settings = Settings(_env_file=None, aws_region="ap-south-1", s3_bucket="test-bucket", s3_endpoint_url=None,
                        aws_access_key_id="test", aws_secret_access_key="test", max_upload_mb=1)
    s3 = storage.create_s3_client(settings)
    monkeypatch.setattr("src.api.sources.get_settings", lambda: settings)
    monkeypatch.setattr(storage, "get_settings", lambda: settings)
    monkeypatch.setattr(storage, "get_s3", lambda: s3)
    user_session = {"_id": SESSION, "user_id": "u"}
    monkeypatch.setitem(app.dependency_overrides, owned_session, lambda: user_session)
    return TestClient(app)  # not used as a context manager: skips the lifespan connections


def test_presigned_put(client):
    key = storage.source_key(SESSION, "abc", "../My report (1).PDF")
    assert key == f"sessions/{SESSION}/sources/abc/My_report_1_.pdf"

    url = urlparse(storage.presign_upload(key, "application/pdf", 1234))
    assert url.netloc == "test-bucket.s3.ap-south-1.amazonaws.com"  # regional: no CORS-breaking redirect
    assert url.path == "/" + key
    query = parse_qs(url.query)
    assert query["X-Amz-Expires"] == ["600"]
    # Size and type are signed, so S3 rejects a different file; nothing else is required.
    assert query["X-Amz-SignedHeaders"] == ["content-length;content-type;host"]
    assert not [k for k in query if "checksum" in k.lower()]


@pytest.mark.parametrize(("body", "code"), [
    ({"filename": "virus.exe", "size_bytes": 1}, 415),
    ({"filename": "big.pdf", "size_bytes": 1024 * 1024 + 1}, 413),
    ({"filename": "empty.pdf", "size_bytes": 0}, 422),
])
def test_rejected(client, body, code):
    assert client.post(URL, json=body).status_code == code


def test_cors_allows_frontend(client):
    r = client.options(URL, headers={"Origin": "http://localhost:5173", "Access-Control-Request-Method": "POST",
                                     "Access-Control-Request-Headers": "content-type"})
    assert r.headers["access-control-allow-origin"] == "http://localhost:5173"
