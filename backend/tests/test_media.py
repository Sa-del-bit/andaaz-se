from __future__ import annotations

from collections.abc import Generator
import io
from pathlib import Path
from unittest.mock import MagicMock, patch
from uuid import uuid4

from botocore.exceptions import ClientError, NoCredentialsError
from fastapi.testclient import TestClient
import pytest
from sqlalchemy.orm import Session as ORMSession

from app.core.config import Settings, get_settings
from app.main import create_app
from app.core.database import get_db
from app.services.local_storage import LocalStorageProvider
from app.services.s3_service import S3StorageProvider
from app.services.storage_base import (
    ObjectNotFoundError,
    StorageConfigurationError,
    StorageError,
)
from app.services.storage_factory import get_storage_provider


@pytest.fixture()
def media_settings(tmp_path: Path) -> Settings:
    return Settings(
        database_url=f"sqlite:///{(tmp_path / 'media.db').as_posix()}",
        storage_mode="local",
        local_storage_dir=(tmp_path / "uploads").as_posix(),
        temp_media_dir=(tmp_path / "tmp").as_posix(),
        max_upload_size_mb=1,  # 1 MiB limit for fast boundary tests
    )


@pytest.fixture()
def local_client(
    db_session: ORMSession,
    media_settings: Settings,
) -> Generator[TestClient, None, None]:
    app = create_app()
    app.dependency_overrides[get_db] = lambda: db_session
    app.dependency_overrides[get_settings] = lambda: media_settings
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


def _create_session(client: TestClient, title: str = "Halwa Capture") -> str:
    resp = client.post("/api/sessions", json={"title": title})
    assert resp.status_code == 201
    return resp.json()["id"]


def test_local_upload_initiate_put_complete_list_stream_and_delete(
    local_client: TestClient,
    media_settings: Settings,
) -> None:
    session_id = _create_session(local_client)
    payload_bytes = b"RIFF....WAVEfmt dummy-audio-bytes"

    # 1. Initiate upload (browser codec parameter stripped & normalized)
    init_resp = local_client.post(
        f"/api/sessions/{session_id}/media/initiate",
        json={
            "file_name": "recording.webm",
            "file_type": "audio/webm;codecs=opus",
            "file_size": len(payload_bytes),
        },
    )
    assert init_resp.status_code == 201
    init_data = init_resp.json()
    asset = init_data["media_asset"]
    upload = init_data["upload"]

    assert asset["session_id"] == session_id
    assert asset["file_name"] == "recording.webm"
    assert asset["file_type"] == "audio/webm"
    assert asset["storage_type"] == "local"
    assert asset["upload_status"] == "pending"
    assert upload["storage_type"] == "local"
    assert upload["method"] == "PUT"
    assert upload["upload_url"] == f"/api/media/{asset['id']}/local-upload"

    # 2. Cannot claim complete before bytes exist in storage
    early_complete = local_client.post(
        f"/api/sessions/{session_id}/media/{asset['id']}/complete"
    )
    assert early_complete.status_code == 400
    assert local_client.get(f"/api/media/{asset['id']}").json()["upload_status"] == "failed"

    # 3. Upload real bytes to local endpoint
    put_resp = local_client.put(
        upload["upload_url"],
        content=payload_bytes,
        headers=upload["headers"],
    )
    assert put_resp.status_code == 200
    assert put_resp.json()["file_size"] == len(payload_bytes)

    # Verify file really exists on disk
    provider = LocalStorageProvider(media_settings.local_storage_dir)
    stored_path = provider.resolve_local_path(asset["s3_key"])
    assert stored_path.is_file()
    assert stored_path.read_bytes() == payload_bytes

    # 4. Complete verifies stored object and marks status 'uploaded'
    complete_resp = local_client.post(
        f"/api/sessions/{session_id}/media/{asset['id']}/complete",
        json={"expected_file_size": len(payload_bytes)},
    )
    assert complete_resp.status_code == 200
    completed = complete_resp.json()
    assert completed["upload_status"] == "uploaded"
    assert completed["file_size"] == len(payload_bytes)

    # 5. List media by session & fetch metadata
    list_resp = local_client.get(f"/api/sessions/{session_id}/media")
    assert list_resp.status_code == 200
    assert len(list_resp.json()) == 1
    assert list_resp.json()[0]["id"] == asset["id"]

    meta_resp = local_client.get(f"/api/media/{asset['id']}")
    assert meta_resp.status_code == 200
    assert meta_resp.json()["storage_type"] == "local"

    # 6. Download URL & real local content stream
    dl_resp = local_client.get(f"/api/media/{asset['id']}/download-url")
    assert dl_resp.status_code == 200
    assert dl_resp.json()["storage_type"] == "local"
    stream_resp = local_client.get(dl_resp.json()["url"])
    assert stream_resp.status_code == 200
    assert stream_resp.content == payload_bytes

    # 7. Delete removes DB record AND deletes file from disk
    del_resp = local_client.delete(f"/api/media/{asset['id']}")
    assert del_resp.status_code == 204
    assert not stored_path.exists()
    assert local_client.get(f"/api/media/{asset['id']}").status_code == 404


def test_invalid_file_types_rejected(local_client: TestClient) -> None:
    session_id = _create_session(local_client)
    resp = local_client.post(
        f"/api/sessions/{session_id}/media/initiate",
        json={
            "file_name": "script.exe",
            "file_type": "application/x-msdownload",
            "file_size": 1024,
        },
    )
    assert resp.status_code == 400
    assert "Unsupported media type" in resp.json()["detail"]

    # Check all supported formats are accepted
    for fname, mime in [
        ("a.mp3", "audio/mpeg"),
        ("b.wav", "audio/wav"),
        ("c.m4a", "audio/x-m4a"),
        ("d.mp4", "video/mp4"),
        ("e.webm", "video/webm"),
    ]:
        ok = local_client.post(
            f"/api/sessions/{session_id}/media/initiate",
            json={"file_name": fname, "file_type": mime, "file_size": 2048},
        )
        assert ok.status_code == 201, f"Expected {fname} ({mime}) to be allowed"


def test_file_size_validation(local_client: TestClient, media_settings: Settings) -> None:
    session_id = _create_session(local_client)
    too_big = media_settings.max_upload_size_bytes + 1

    # Exceeds limit at initiate
    over_resp = local_client.post(
        f"/api/sessions/{session_id}/media/initiate",
        json={"file_name": "big.mp4", "file_type": "video/mp4", "file_size": too_big},
    )
    assert over_resp.status_code == 413

    # Zero size rejected by Pydantic
    zero_resp = local_client.post(
        f"/api/sessions/{session_id}/media/initiate",
        json={"file_name": "empty.mp3", "file_type": "audio/mpeg", "file_size": 0},
    )
    assert zero_resp.status_code == 422

    # Valid initiate, then direct local PUT exceeds max size -> 413
    init_resp = local_client.post(
        f"/api/sessions/{session_id}/media/initiate",
        json={"file_name": "sneaky.mp4", "file_type": "video/mp4", "file_size": 100},
    )
    assert init_resp.status_code == 201
    upload_url = init_resp.json()["upload"]["upload_url"]
    big_put = local_client.put(upload_url, content=b"x" * too_big)
    assert big_put.status_code == 413


def test_complete_rejects_size_mismatch(local_client: TestClient) -> None:
    session_id = _create_session(local_client)
    init_resp = local_client.post(
        f"/api/sessions/{session_id}/media/initiate",
        json={"file_name": "clip.mp4", "file_type": "video/mp4", "file_size": 10},
    )
    asset_id = init_resp.json()["media_asset"]["id"]
    upload_url = init_resp.json()["upload"]["upload_url"]

    assert local_client.put(upload_url, content=b"12345").status_code == 200
    mismatch = local_client.post(
        f"/api/sessions/{session_id}/media/{asset_id}/complete",
        json={"expected_file_size": 999},
    )
    assert mismatch.status_code == 400
    assert "mismatch" in mismatch.json()["detail"].lower()


def test_missing_session_and_invalid_ids(local_client: TestClient) -> None:
    missing_id = str(uuid4())
    assert (
        local_client.post(
            f"/api/sessions/{missing_id}/media/initiate",
            json={"file_name": "a.mp3", "file_type": "audio/mpeg", "file_size": 100},
        ).status_code
        == 404
    )
    assert local_client.get(f"/api/sessions/{missing_id}/media").status_code == 404
    assert local_client.get(f"/api/media/{missing_id}").status_code == 404
    assert local_client.delete(f"/api/media/{missing_id}").status_code == 404
    assert local_client.get("/api/media/not-a-uuid").status_code == 422


def test_local_storage_provider_guards_path_traversal(tmp_path: Path) -> None:
    provider = LocalStorageProvider(tmp_path / "uploads")
    with pytest.raises(StorageError):
        provider.resolve_local_path("../outside.mp4")
    with pytest.raises(StorageError):
        provider.resolve_local_path("/etc/passwd")

    key = provider.build_key("sess-1", "media-1", "../../weird name!!.mp4")
    assert ".." not in key
    size = provider.save_stream(key, io.BytesIO(b"hello-world"), max_bytes=100)
    assert size == 11
    verified = provider.verify_upload(key)
    assert verified.file_size == 11
    assert provider.delete_object(key) is True
    assert provider.delete_object(key) is False


def test_s3_provider_presign_verify_download_and_delete_mocked() -> None:
    mock_client = MagicMock()
    mock_client.generate_presigned_url.side_effect = [
        "https://my-private-bucket.s3.amazonaws.com/presigned-put",
        "https://my-private-bucket.s3.amazonaws.com/presigned-get",
    ]
    mock_client.head_object.return_value = {
        "ContentLength": 4096,
        "ContentType": "video/mp4",
        "ETag": '"abc123"',
    }

    provider = S3StorageProvider(
        bucket_name="my-private-bucket",
        prefix="andaaz-se",
        presign_expires_sec=600,
        client=mock_client,
    )

    key = provider.build_key("sess-42", "media-9", "family curry.mp4")
    assert key == "andaaz-se/sessions/sess-42/media/media-9_family_curry.mp4"

    target = provider.create_upload_target(
        media_id="media-9",
        storage_key=key,
        content_type="video/mp4",
        file_size=4096,
    )
    assert target.storage_type == "s3"
    assert target.method == "PUT"
    assert target.expires_in == 600
    assert target.upload_url.startswith("https://my-private-bucket.s3.amazonaws.com/")

    verified = provider.verify_upload(key)
    assert verified.file_size == 4096
    assert verified.etag == "abc123"

    dl_url, expires_in = provider.generate_download_url(
        media_id="media-9",
        storage_key=key,
        file_name="family curry.mp4",
        content_type="video/mp4",
    )
    assert dl_url.startswith("https://my-private-bucket.s3.amazonaws.com/")
    assert expires_in == 600

    assert provider.delete_object(key) is True
    mock_client.delete_object.assert_called_once_with(Bucket="my-private-bucket", Key=key)


def test_s3_provider_handles_missing_object_and_credentials() -> None:
    mock_client = MagicMock()
    mock_client.head_object.side_effect = ClientError(
        {"Error": {"Code": "404", "Message": "Not Found"}},
        "HeadObject",
    )
    provider = S3StorageProvider(
        bucket_name="private-bucket",
        client=mock_client,
    )
    with pytest.raises(ObjectNotFoundError):
        provider.verify_upload("andaaz-se/missing.mp4")

    mock_client.head_object.side_effect = NoCredentialsError()
    with pytest.raises(StorageConfigurationError):
        provider.verify_upload("andaaz-se/missing.mp4")

    # Never silently falls back from S3 to local when bucket is missing
    s3_settings = Settings(storage_mode="s3", s3_bucket_name=None)
    with pytest.raises(StorageConfigurationError):
        get_storage_provider(s3_settings)


def test_s3_mode_api_endpoints_with_mocked_provider(
    db_session: ORMSession,
    tmp_path: Path,
) -> None:
    s3_settings = Settings(
        database_url=f"sqlite:///{(tmp_path / 's3_api.db').as_posix()}",
        storage_mode="s3",
        s3_bucket_name="andaaz-se-private-test",
        local_storage_dir=(tmp_path / "uploads").as_posix(),
        temp_media_dir=(tmp_path / "tmp").as_posix(),
    )
    mock_client = MagicMock()
    mock_client.generate_presigned_url.side_effect = [
        "https://andaaz-se-private-test.s3.amazonaws.com/put-url",
        "https://andaaz-se-private-test.s3.amazonaws.com/get-url",
    ]
    mock_client.head_object.return_value = {
        "ContentLength": 2048,
        "ContentType": "video/mp4",
        "ETag": '"etag-1"',
    }
    mock_provider = S3StorageProvider(
        bucket_name="andaaz-se-private-test",
        client=mock_client,
    )

    app = create_app()
    app.dependency_overrides[get_db] = lambda: db_session
    app.dependency_overrides[get_settings] = lambda: s3_settings

    with (
        patch("app.api.routes.media.get_storage_provider", return_value=mock_provider),
        patch("app.api.routes.media.get_storage_provider_by_name", return_value=mock_provider),
        TestClient(app) as client,
    ):
        session_id = _create_session(client, "S3 Session")
        init_resp = client.post(
            f"/api/sessions/{session_id}/media/initiate",
            json={"file_name": "biryani.mp4", "file_type": "video/mp4", "file_size": 2048},
        )
        assert init_resp.status_code == 201
        asset_id = init_resp.json()["media_asset"]["id"]
        assert init_resp.json()["media_asset"]["storage_type"] == "s3"
        assert init_resp.json()["upload"]["storage_type"] == "s3"

        # Direct local upload endpoint rejects S3 assets
        assert (
            client.put(f"/api/media/{asset_id}/local-upload", content=b"nope").status_code == 400
        )

        # Complete verifies via S3 head_object
        complete_resp = client.post(f"/api/sessions/{session_id}/media/{asset_id}/complete")
        assert complete_resp.status_code == 200
        assert complete_resp.json()["upload_status"] == "uploaded"

        # Private presigned playback URL
        dl_resp = client.get(f"/api/media/{asset_id}/download-url")
        assert dl_resp.status_code == 200
        assert dl_resp.json()["url"].endswith("/get-url")

        # Delete cleans up S3 object & DB row
        assert client.delete(f"/api/media/{asset_id}").status_code == 204
        mock_client.delete_object.assert_called_once()

    app.dependency_overrides.clear()
