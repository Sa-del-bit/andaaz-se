from __future__ import annotations

from collections.abc import Generator
import io
import json
from pathlib import Path
from unittest.mock import MagicMock, patch
from uuid import uuid4

from botocore.exceptions import ClientError, NoCredentialsError
from fastapi.testclient import TestClient
import pytest
from sqlalchemy.orm import Session as ORMSession

from app.core.config import Settings, get_settings
from app.core.database import get_db
from app.main import create_app
from app.models import MediaAsset
from app.services.transcribe_service import (
    TranscribeConfigurationError,
    TranscribeService,
    build_unique_job_name,
    parse_transcribe_output,
    resolve_transcribe_media_format,
)

SAMPLE_TRANSCRIBE_JSON = {
    "results": {
        "language_code": "en-IN",
        "transcripts": [
            {"transcript": "Add two spoons of ghee. Stir the carrots on a low flame."}
        ],
        "items": [
            {
                "id": 0,
                "start_time": "0.0",
                "end_time": "0.5",
                "type": "pronunciation",
                "alternatives": [{"content": "Add", "confidence": "0.98"}],
            },
            {
                "id": 1,
                "start_time": "0.5",
                "end_time": "0.9",
                "type": "pronunciation",
                "alternatives": [{"content": "two", "confidence": "0.92"}],
            },
            {
                "id": 2,
                "start_time": "0.9",
                "end_time": "1.3",
                "type": "pronunciation",
                "alternatives": [{"content": "spoons", "confidence": "0.95"}],
            },
        ],
        "audio_segments": [
            {
                "id": 0,
                "transcript": "Add two spoons of ghee.",
                "start_time": "0.0",
                "end_time": "2.4",
                "speaker_label": "spk_0",
                "items": [0, 1, 2],
            },
            {
                "id": 1,
                "transcript": "Stir the carrots on a low flame.",
                "start_time": "2.8",
                "end_time": "5.9",
                "speaker_label": "spk_0",
                "items": [],
            },
        ],
    }
}

SAMPLE_AUDIO_NOTE_JSON = {
    "results": {
        "language_code": "hi-IN",
        "transcripts": [{"transcript": "Grandmother usually adds three spoons of ghee."}],
        "audio_segments": [
            {
                "id": 0,
                "transcript": "Grandmother usually adds three spoons of ghee.",
                "start_time": "0.0",
                "end_time": "3.2",
                "speaker_label": "spk_0",
                "items": [],
            }
        ],
    }
}


@pytest.fixture()
def s3_settings(tmp_path: Path) -> Settings:
    return Settings(
        database_url=f"sqlite:///{(tmp_path / 'tx.db').as_posix()}",
        storage_mode="s3",
        s3_bucket_name="andaaz-se-private-tx-bucket",
        aws_region="us-west-2",
        transcribe_language_code="en-IN",
        transcribe_identify_language=False,
        local_storage_dir=(tmp_path / "uploads").as_posix(),
        temp_media_dir=(tmp_path / "tmp").as_posix(),
    )


def _create_session_and_media(
    client: TestClient,
    db_session: ORMSession,
    *,
    storage_type: str = "s3",
    upload_status: str = "uploaded",
    file_name: str = "gajar_halwa.mp4",
    file_type: str = "video/mp4",
) -> tuple[str, str]:
    session_id = client.post("/api/sessions", json={"title": "Gajar Ka Halwa"}).json()["id"]
    asset = MediaAsset(
        session_id=session_id,
        file_name=file_name,
        file_type=file_type,
        storage_type=storage_type,
        s3_key=f"andaaz-se/sessions/{session_id}/media/{file_name}",
        file_size=50000,
        upload_status=upload_status,
    )
    db_session.add(asset)
    db_session.commit()
    db_session.refresh(asset)
    return session_id, asset.id


def test_parse_transcribe_output_and_helpers() -> None:
    parsed = parse_transcribe_output(SAMPLE_TRANSCRIBE_JSON)
    assert parsed.language_code == "en-IN"
    assert len(parsed.segments) == 2
    assert parsed.segments[0].start_time == 0.0
    assert parsed.segments[0].end_time == 2.4
    assert parsed.segments[0].speaker == "spk_0"
    assert parsed.segments[0].text == "Add two spoons of ghee."
    assert parsed.segments[0].confidence == pytest.approx(0.95, abs=0.01)

    j1 = build_unique_job_name("12345678-aaaa", "87654321-bbbb", "original_media")
    j2 = build_unique_job_name("12345678-aaaa", "87654321-bbbb", "original_media")
    assert j1 != j2
    assert len(j1) <= 200

    assert resolve_transcribe_media_format("audio/mpeg") == "mp3"
    assert resolve_transcribe_media_format("audio/mp4", "note.m4a") == "m4a"
    assert resolve_transcribe_media_format("video/webm;codecs=vp8,opus") == "webm"


def test_parse_transcribe_output_items_fallback() -> None:
    fallback_json = {
        "results": {
            "language_code": "en-IN",
            "transcripts": [{"transcript": "Add salt."}],
            "speaker_labels": {
                "segments": [
                    {
                        "speaker_label": "spk_1",
                        "items": [
                            {"start_time": "1.0", "speaker_label": "spk_1"},
                            {"start_time": "1.4", "speaker_label": "spk_1"},
                        ],
                    }
                ]
            },
            "items": [
                {
                    "type": "pronunciation",
                    "start_time": "1.0",
                    "end_time": "1.3",
                    "alternatives": [{"content": "Add", "confidence": "0.90"}],
                },
                {
                    "type": "pronunciation",
                    "start_time": "1.4",
                    "end_time": "1.9",
                    "alternatives": [{"content": "salt", "confidence": "0.80"}],
                },
                {"type": "punctuation", "alternatives": [{"content": "."}]},
            ],
        }
    }
    parsed = parse_transcribe_output(fallback_json)
    assert len(parsed.segments) == 1
    assert parsed.segments[0].text == "Add salt."
    assert parsed.segments[0].speaker == "spk_1"
    assert parsed.segments[0].confidence == pytest.approx(0.85, abs=0.01)


def test_transcription_lifecycle_duplicate_prevention_and_provenance(
    db_session: ORMSession,
    s3_settings: Settings,
) -> None:
    mock_tx = MagicMock()
    mock_tx.start_transcription_job.return_value = {
        "TranscriptionJob": {"TranscriptionJobStatus": "QUEUED"}
    }
    mock_tx.get_transcription_job.side_effect = [
        {"TranscriptionJob": {"TranscriptionJobStatus": "IN_PROGRESS"}},
        {
            "TranscriptionJob": {
                "TranscriptionJobStatus": "COMPLETED",
                "LanguageCode": "en-IN",
                "Transcript": {"TranscriptFileUri": "https://example.invalid/tx.json"},
            }
        },
    ]

    mock_s3 = MagicMock()
    mock_s3.get_object.return_value = {
        "Body": io.BytesIO(json.dumps(SAMPLE_TRANSCRIBE_JSON).encode("utf-8"))
    }
    mock_service = TranscribeService(
        transcribe_client=mock_tx,
        s3_client=mock_s3,
        output_bucket_name=s3_settings.s3_bucket_name,
    )

    app = create_app()
    app.dependency_overrides[get_db] = lambda: db_session
    app.dependency_overrides[get_settings] = lambda: s3_settings

    with (
        patch("app.api.routes.transcriptions.TranscribeService.from_settings", return_value=mock_service),
        TestClient(app) as client,
    ):
        session_id, media_id = _create_session_and_media(client, db_session)

        # 1. Start transcription job
        start_resp = client.post(
            f"/api/sessions/{session_id}/media/{media_id}/transcribe",
            json={"language_code": "en-IN", "source_type": "original_media"},
        )
        assert start_resp.status_code == 202
        job = start_resp.json()
        assert job["status"] == "queued"
        assert job["source_type"] == "original_media"
        assert job["language_code"] == "en-IN"
        assert job["media_asset_id"] == media_id

        # 2. Duplicate job prevention returns 409 Conflict
        dup_resp = client.post(
            f"/api/sessions/{session_id}/media/{media_id}/transcribe",
            json={"language_code": "en-IN"},
        )
        assert dup_resp.status_code == 409

        # 3. Refresh -> IN_PROGRESS
        refresh_1 = client.post(f"/api/transcriptions/{job['id']}/refresh")
        assert refresh_1.status_code == 200
        assert refresh_1.json()["status"] == "in_progress"

        # 4. Refresh -> COMPLETED & segments persisted verbatim
        refresh_2 = client.post(f"/api/transcriptions/{job['id']}/refresh")
        assert refresh_2.status_code == 200
        completed = refresh_2.json()
        assert completed["status"] == "completed"
        assert completed["detected_language"] == "en-IN"
        assert "Add two spoons of ghee." in completed["full_text"]

        # 5. List segments ordered by start_time
        seg_resp = client.get(f"/api/sessions/{session_id}/transcripts?source=original_media")
        assert seg_resp.status_code == 200
        segs = seg_resp.json()
        assert len(segs) == 2
        assert segs[0]["start_time"] < segs[1]["start_time"]
        assert segs[0]["media_asset_id"] == media_id
        assert segs[0]["transcription_job_id"] == job["id"]
        assert segs[0]["source"] == "original_media"

        # 6. Add a DISAGREEING typed note & verify both sources remain preserved separately!
        typed_resp = client.post(
            f"/api/sessions/{session_id}/notes",
            json={
                "input_type": "text",
                "note_type": "correction",
                "content": "Grandmother usually adds three spoons of ghee.",
            },
        )
        assert typed_resp.status_code == 201
        assert typed_resp.json()["source"] == "user_typed"

        # 7. Verify /sources keeps original transcript and user notes strictly separated
        sources_resp = client.get(f"/api/sessions/{session_id}/sources")
        assert sources_resp.status_code == 200
        sources = sources_resp.json()
        assert len(sources["original_transcripts"]) == 2
        assert "two spoons" in sources["original_transcripts"][0]["text"]
        assert len(sources["typed_notes"]) == 1
        assert "three spoons" in sources["typed_notes"][0]["content"]
        assert sources["audio_notes"] == []

    app.dependency_overrides.clear()


def test_audio_note_creation_transcription_and_deletion_preserve_original(
    db_session: ORMSession,
    s3_settings: Settings,
) -> None:
    mock_tx = MagicMock()
    mock_tx.start_transcription_job.return_value = {
        "TranscriptionJob": {"TranscriptionJobStatus": "QUEUED"}
    }
    mock_tx.get_transcription_job.return_value = {
        "TranscriptionJob": {
            "TranscriptionJobStatus": "COMPLETED",
            "LanguageCode": "hi-IN",
            "Transcript": {"TranscriptFileUri": "https://example.invalid/note.json"},
        }
    }
    mock_s3 = MagicMock()
    mock_s3.get_object.return_value = {
        "Body": io.BytesIO(json.dumps(SAMPLE_AUDIO_NOTE_JSON).encode("utf-8"))
    }
    mock_service = TranscribeService(
        transcribe_client=mock_tx,
        s3_client=mock_s3,
        output_bucket_name=s3_settings.s3_bucket_name,
    )

    app = create_app()
    app.dependency_overrides[get_db] = lambda: db_session
    app.dependency_overrides[get_settings] = lambda: s3_settings

    with (
        patch("app.api.routes.transcriptions.TranscribeService.from_settings", return_value=mock_service),
        TestClient(app) as client,
    ):
        session_id, note_media_id = _create_session_and_media(
            client,
            db_session,
            file_name="user_note.webm",
            file_type="audio/webm",
        )

        # Create audio note with auto-transcription
        note_resp = client.post(
            f"/api/sessions/{session_id}/notes/audio",
            json={
                "media_asset_id": note_media_id,
                "note_type": "tip",
                "start_transcription": True,
                "language_code": "hi-IN",
            },
        )
        assert note_resp.status_code == 201
        note = note_resp.json()
        assert note["input_type"] == "audio"
        assert note["source"] == "user_audio_note"
        assert note["media_asset_id"] == note_media_id
        assert note["transcription_job_id"] is not None

        job_id = note["transcription_job_id"]

        # Refresh job -> populates UserNote.content and stores segments under source='audio_note'
        ref = client.post(f"/api/transcriptions/{job_id}/refresh")
        assert ref.status_code == 200
        assert ref.json()["status"] == "completed"
        assert ref.json()["source_type"] == "audio_note"

        fetched = client.get(f"/api/sessions/{session_id}/notes/{note['id']}")
        assert fetched.status_code == 200
        assert fetched.json()["content"] == "Grandmother usually adds three spoons of ghee."

        # Original transcript bucket stays empty — audio note never leaks into original_transcripts!
        sources = client.get(f"/api/sessions/{session_id}/sources").json()
        assert sources["original_transcripts"] == []
        assert len(sources["audio_note_transcripts"]) == 1
        assert len(sources["audio_notes"]) == 1

        # Delete note cleanly
        assert client.delete(f"/api/sessions/{session_id}/notes/{note['id']}").status_code == 204
        assert client.get(f"/api/sessions/{session_id}/notes/{note['id']}").status_code == 404

    app.dependency_overrides.clear()


def test_failed_transcription_and_aws_errors(
    db_session: ORMSession,
    s3_settings: Settings,
) -> None:
    mock_tx = MagicMock()
    mock_tx.start_transcription_job.return_value = {
        "TranscriptionJob": {"TranscriptionJobStatus": "IN_PROGRESS"}
    }
    mock_tx.get_transcription_job.return_value = {
        "TranscriptionJob": {
            "TranscriptionJobStatus": "FAILED",
            "FailureReason": "The media file contains no audio stream.",
        }
    }
    mock_service = TranscribeService(
        transcribe_client=mock_tx,
        s3_client=MagicMock(),
        output_bucket_name=s3_settings.s3_bucket_name,
    )

    app = create_app()
    app.dependency_overrides[get_db] = lambda: db_session
    app.dependency_overrides[get_settings] = lambda: s3_settings

    with (
        patch("app.api.routes.transcriptions.TranscribeService.from_settings", return_value=mock_service),
        TestClient(app) as client,
    ):
        session_id, media_id = _create_session_and_media(client, db_session)
        job = client.post(
            f"/api/sessions/{session_id}/media/{media_id}/transcribe",
            json={"identify_language": True},
        ).json()
        assert job["identify_language"] is True

        ref = client.post(f"/api/transcriptions/{job['id']}/refresh")
        assert ref.status_code == 200
        assert ref.json()["status"] == "failed"
        assert "no audio stream" in ref.json()["error_message"]

    # Service error translation tests
    denied_client = MagicMock()
    denied_client.start_transcription_job.side_effect = ClientError(
        {"Error": {"Code": "AccessDeniedException", "Message": "Forbidden"}},
        "StartTranscriptionJob",
    )
    denied_service = TranscribeService(transcribe_client=denied_client)
    with pytest.raises(TranscribeConfigurationError):
        denied_service.start_job(
            job_name="job-1",
            media_uri="s3://bucket/a.mp4",
            media_format="mp4",
        )

    no_cred_client = MagicMock()
    no_cred_client.get_transcription_job.side_effect = NoCredentialsError()
    no_cred_service = TranscribeService(transcribe_client=no_cred_client)
    with pytest.raises(TranscribeConfigurationError):
        no_cred_service.get_job_status("job-1")

    app.dependency_overrides.clear()


def test_local_mode_refuses_fake_transcription_and_handles_missing_ids(
    db_session: ORMSession,
    tmp_path: Path,
) -> None:
    local_settings = Settings(
        database_url=f"sqlite:///{(tmp_path / 'local.db').as_posix()}",
        storage_mode="local",
        local_storage_dir=(tmp_path / "uploads").as_posix(),
        temp_media_dir=(tmp_path / "tmp").as_posix(),
    )
    app = create_app()
    app.dependency_overrides[get_db] = lambda: db_session
    app.dependency_overrides[get_settings] = lambda: local_settings

    with TestClient(app) as client:
        session_id, local_media_id = _create_session_and_media(
            client, db_session, storage_type="local"
        )
        # Local asset must be rejected with 400 (no fake transcripts!)
        refused = client.post(
            f"/api/sessions/{session_id}/media/{local_media_id}/transcribe"
        )
        assert refused.status_code == 400
        assert "no fake transcript" in refused.json()["detail"].lower()

        # Missing session / media / job / invalid UUIDs
        missing = str(uuid4())
        assert (
            client.post(f"/api/sessions/{missing}/media/{local_media_id}/transcribe").status_code
            == 404
        )
        assert (
            client.post(f"/api/sessions/{session_id}/media/{missing}/transcribe").status_code
            == 404
        )
        assert client.get(f"/api/transcriptions/{missing}").status_code == 404
        assert client.get(f"/api/sessions/{missing}/sources").status_code == 404
        assert client.get("/api/transcriptions/not-a-uuid").status_code == 422

    app.dependency_overrides.clear()


def test_transcription_optional_session_ownership_checks(
    db_session: ORMSession,
    s3_settings: Settings,
) -> None:
    """Phase 6B regression: optional ?session_id= validation on GET and POST refresh."""
    mock_tx = MagicMock()
    mock_tx.start_transcription_job.return_value = {
        "TranscriptionJob": {"TranscriptionJobStatus": "IN_PROGRESS"}
    }
    mock_tx.get_transcription_job.return_value = {
        "TranscriptionJob": {"TranscriptionJobStatus": "IN_PROGRESS"}
    }
    mock_service = TranscribeService(
        transcribe_client=mock_tx,
        s3_client=MagicMock(),
        output_bucket_name=s3_settings.s3_bucket_name,
    )

    app = create_app()
    app.dependency_overrides[get_db] = lambda: db_session
    app.dependency_overrides[get_settings] = lambda: s3_settings

    with (
        patch("app.api.routes.transcriptions.TranscribeService.from_settings", return_value=mock_service),
        TestClient(app) as client,
    ):
        session_a, media_a = _create_session_and_media(client, db_session)
        session_b = client.post("/api/sessions", json={"title": "Other Session"}).json()["id"]
        missing_job = str(uuid4())

        job = client.post(
            f"/api/sessions/{session_a}/media/{media_a}/transcribe", json={}
        ).json()
        job_id = job["id"]

        # Without optional session_id -> works as before
        assert client.get(f"/api/transcriptions/{job_id}").status_code == 200
        assert client.post(f"/api/transcriptions/{job_id}/refresh").status_code == 200

        # Valid session_id -> 200
        assert (
            client.get(f"/api/transcriptions/{job_id}?session_id={session_a}").status_code == 200
        )
        assert (
            client.post(f"/api/transcriptions/{job_id}/refresh?session_id={session_a}").status_code
            == 200
        )

        # Mismatched session_id -> 404 (no info leakage & never polls AWS)
        calls_before = mock_tx.get_transcription_job.call_count
        mismatch_get = client.get(f"/api/transcriptions/{job_id}?session_id={session_b}")
        assert mismatch_get.status_code == 404
        mismatch_refresh = client.post(
            f"/api/transcriptions/{job_id}/refresh?session_id={session_b}"
        )
        assert mismatch_refresh.status_code == 404
        assert mock_tx.get_transcription_job.call_count == calls_before

        # Nonexistent job -> 404
        assert client.get(f"/api/transcriptions/{missing_job}").status_code == 404
        assert (
            client.post(f"/api/transcriptions/{missing_job}/refresh?session_id={session_a}").status_code
            == 404
        )

    app.dependency_overrides.clear()
