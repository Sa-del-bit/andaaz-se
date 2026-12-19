from __future__ import annotations

from uuid import UUID, uuid4

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session as ORMSession

from app.models import (
    ClarificationItem,
    MediaAsset,
    Recipe,
    Session,
    TranscriptSegment,
    UserNote,
    VideoFrame,
    VisualObservation,
)


def test_health_endpoints_still_work(client: TestClient) -> None:
    health = client.get("/api/health")
    assert health.status_code == 200
    assert health.json()["status"] == "ok"

    config = client.get("/api/health/config")
    assert config.status_code == 200
    assert "s3_bucket_configured" in config.json()
    assert "bedrock_model_configured" in config.json()


def test_create_and_retrieve_session(client: TestClient) -> None:
    create_resp = client.post(
        "/api/sessions",
        json={"title": "  Nani's Gajar Ka Halwa  "},
    )
    assert create_resp.status_code == 201
    created = create_resp.json()

    # Validate UUID primary key and trimmed title
    UUID(created["id"])
    assert created["title"] == "Nani's Gajar Ka Halwa"
    assert created["status"] == "created"
    assert created["created_at"]
    assert created["updated_at"]

    # Retrieve list
    list_resp = client.get("/api/sessions")
    assert list_resp.status_code == 200
    sessions = list_resp.json()
    assert len(sessions) == 1
    assert sessions[0]["id"] == created["id"]

    # Retrieve single session with detail collections
    get_resp = client.get(f"/api/sessions/{created['id']}")
    assert get_resp.status_code == 200
    detail = get_resp.json()
    assert detail["id"] == created["id"]
    assert detail["media_assets"] == []
    assert detail["transcript_segments"] == []
    assert detail["video_frames"] == []
    assert detail["visual_observations"] == []
    assert detail["notes"] == []
    assert detail["clarifications"] == []
    assert detail["recipes"] == []


def test_create_session_rejects_blank_title_and_invalid_status(client: TestClient) -> None:
    blank = client.post("/api/sessions", json={"title": "   "})
    assert blank.status_code == 422

    bad_status = client.post("/api/sessions", json={"title": "Dal", "status": "unknown_state"})
    assert bad_status.status_code == 422


def test_update_session(client: TestClient) -> None:
    created = client.post("/api/sessions", json={"title": "Dal Tadka"}).json()
    session_id = created["id"]

    # Update title only
    patch_title = client.patch(f"/api/sessions/{session_id}", json={"title": "Mom's Dal Tadka"})
    assert patch_title.status_code == 200
    assert patch_title.json()["title"] == "Mom's Dal Tadka"
    assert patch_title.json()["status"] == "created"

    # Update status only
    patch_status = client.patch(f"/api/sessions/{session_id}", json={"status": "processing"})
    assert patch_status.status_code == 200
    assert patch_status.json()["status"] == "processing"
    assert patch_status.json()["title"] == "Mom's Dal Tadka"

    # Reject empty patch payload
    empty_patch = client.patch(f"/api/sessions/{session_id}", json={})
    assert empty_patch.status_code == 422


def test_delete_session_cascades_children(client: TestClient, db_session: ORMSession) -> None:
    created = client.post("/api/sessions", json={"title": "Kheer"}).json()
    session_id = created["id"]

    note_resp = client.post(
        f"/api/sessions/{session_id}/notes",
        json={"input_type": "text", "content": "Use full-cream milk."},
    )
    assert note_resp.status_code == 201

    delete_resp = client.delete(f"/api/sessions/{session_id}")
    assert delete_resp.status_code == 204

    assert client.get(f"/api/sessions/{session_id}").status_code == 404
    remaining_notes = db_session.scalars(
        select(UserNote).where(UserNote.session_id == session_id)
    ).all()
    assert remaining_notes == []


def test_add_and_list_text_notes(client: TestClient) -> None:
    session_id = client.post("/api/sessions", json={"title": "Chai"}).json()["id"]

    add_resp = client.post(
        f"/api/sessions/{session_id}/notes",
        json={"input_type": "text", "content": "Crush ginger just before boiling."},
    )
    assert add_resp.status_code == 201
    note = add_resp.json()
    UUID(note["id"])
    assert note["session_id"] == session_id
    assert note["input_type"] == "text"
    assert note["content"] == "Crush ginger just before boiling."
    assert note["original_audio_s3_key"] is None

    # Reject empty text note
    empty_text = client.post(
        f"/api/sessions/{session_id}/notes",
        json={"input_type": "text", "content": "   "},
    )
    assert empty_text.status_code == 422

    # Reject invalid input_type
    bad_type = client.post(
        f"/api/sessions/{session_id}/notes",
        json={"input_type": "video", "content": "not allowed"},
    )
    assert bad_type.status_code == 422

    notes_resp = client.get(f"/api/sessions/{session_id}/notes")
    assert notes_resp.status_code == 200
    notes = notes_resp.json()
    assert len(notes) == 1
    assert notes[0]["id"] == note["id"]


def test_database_relationships_and_read_endpoints(
    client: TestClient, db_session: ORMSession
) -> None:
    cooking_session = Session(title="Gajar Halwa Full Pipeline", status="awaiting_clarification")
    db_session.add(cooking_session)
    db_session.flush()

    media = MediaAsset(
        session_id=cooking_session.id,
        file_name="halwa.mp4",
        file_type="video/mp4",
        storage_type="s3",
        s3_key="andaaz-se/halwa.mp4",
        file_size=1024000,
        upload_status="uploaded",
    )
    segment = TranscriptSegment(
        session_id=cooking_session.id,
        start_time=12.5,
        end_time=18.0,
        text="Ab thoda sa ghee daal do.",
        confidence=0.94,
        speaker="spk_0",
        source="transcribe",
    )
    frame = VideoFrame(
        session_id=cooking_session.id,
        timestamp=15.0,
        s3_key="andaaz-se/frames/frame_001.jpg",
        processing_status="processed",
    )
    db_session.add_all([media, segment, frame])
    db_session.flush()

    observation = VisualObservation(
        session_id=cooking_session.id,
        frame_id=frame.id,
        observation_type="gesture_measurement",
        description="Added approximately 2 tablespoons of ghee using a ladle.",
        confidence=0.72,
        evidence_timestamp=15.0,
        source="bedrock_vision",
    )
    note = UserNote(
        session_id=cooking_session.id,
        input_type="audio",
        content="Use desi cow ghee if available.",
        original_audio_s3_key="andaaz-se/notes/note_1.webm",
    )
    clarification = ClarificationItem(
        session_id=cooking_session.id,
        question="How much ghee did you add at 0:15?",
        suggested_value="approx. 2 tablespoons",
        status="pending",
        source="strands_agent",
    )
    recipe = Recipe(
        session_id=cooking_session.id,
        title="Gajar Ka Halwa",
        description="Slow-cooked traditional carrot halwa.",
        ingredients=[{"name": "carrots", "quantity": "1 kg"}],
        preparation_steps=[{"step": 1, "text": "Grate carrots."}],
        cooking_steps=[{"step": 1, "text": "Saute carrots in ghee."}],
        cooking_cues=[{"timestamp": 120.0, "cue": "carrots softened"}],
        uncertainties=[{"item": "ghee", "reason": "spoken as 'thoda sa'"}],
    )
    db_session.add_all([observation, note, clarification, recipe])
    db_session.commit()

    # Check ORM relationships on Session
    db_session.refresh(cooking_session)
    assert len(cooking_session.media_assets) == 1
    assert len(cooking_session.transcript_segments) == 1
    assert len(cooking_session.video_frames) == 1
    assert len(cooking_session.visual_observations) == 1
    assert cooking_session.visual_observations[0].frame_id == frame.id
    assert len(cooking_session.notes) == 1
    assert len(cooking_session.clarifications) == 1
    assert len(cooking_session.recipes) == 1

    # Check API endpoints return populated observations, clarifications, and detail
    obs_resp = client.get(f"/api/sessions/{cooking_session.id}/observations")
    assert obs_resp.status_code == 200
    assert len(obs_resp.json()) == 1
    assert obs_resp.json()[0]["frame_id"] == frame.id

    clar_resp = client.get(f"/api/sessions/{cooking_session.id}/clarifications")
    assert clar_resp.status_code == 200
    assert len(clar_resp.json()) == 1
    assert clar_resp.json()[0]["status"] == "pending"

    detail_resp = client.get(f"/api/sessions/{cooking_session.id}")
    assert detail_resp.status_code == 200
    detail = detail_resp.json()
    assert len(detail["recipes"]) == 1
    assert detail["recipes"][0]["ingredients"][0]["name"] == "carrots"

    # Deleting a VideoFrame referenced by a VisualObservation is RESTRICTED
    import pytest
    from sqlalchemy.exc import IntegrityError

    with pytest.raises(IntegrityError):
        db_session.delete(frame)
        db_session.flush()
    db_session.rollback()

    # Deleting the observation first allows deleting the frame cleanly
    obs_to_delete = db_session.get(VisualObservation, observation.id)
    frame_to_delete = db_session.get(VideoFrame, frame.id)
    assert obs_to_delete is not None and frame_to_delete is not None
    db_session.delete(obs_to_delete)
    db_session.flush()
    db_session.delete(frame_to_delete)
    db_session.commit()


def test_invalid_session_id_returns_422(client: TestClient) -> None:
    invalid_id = "not-a-valid-uuid"
    assert client.get(f"/api/sessions/{invalid_id}").status_code == 422
    assert client.patch(f"/api/sessions/{invalid_id}", json={"title": "Test"}).status_code == 422
    assert client.delete(f"/api/sessions/{invalid_id}").status_code == 422
    assert client.get(f"/api/sessions/{invalid_id}/notes").status_code == 422
    assert (
        client.post(
            f"/api/sessions/{invalid_id}/notes",
            json={"input_type": "text", "content": "note"},
        ).status_code
        == 422
    )
    assert client.get(f"/api/sessions/{invalid_id}/observations").status_code == 422
    assert client.get(f"/api/sessions/{invalid_id}/clarifications").status_code == 422


def test_missing_session_returns_404(client: TestClient) -> None:
    missing_id = str(uuid4())
    assert client.get(f"/api/sessions/{missing_id}").status_code == 404
    assert client.patch(f"/api/sessions/{missing_id}", json={"title": "Test"}).status_code == 404
    assert client.delete(f"/api/sessions/{missing_id}").status_code == 404
    assert client.get(f"/api/sessions/{missing_id}/notes").status_code == 404
    assert (
        client.post(
            f"/api/sessions/{missing_id}/notes",
            json={"input_type": "text", "content": "note"},
        ).status_code
        == 404
    )
    assert client.get(f"/api/sessions/{missing_id}/observations").status_code == 404
    assert client.get(f"/api/sessions/{missing_id}/clarifications").status_code == 404
