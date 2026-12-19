from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import MagicMock, patch
from uuid import uuid4

from botocore.exceptions import ClientError
import cv2
from fastapi.testclient import TestClient
import numpy as np
import pytest
from sqlalchemy import create_engine, event, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session as ORMSession, sessionmaker

import app.models  # noqa: F401
from app.api.routes.video_analysis import get_analysis_session_factory
from app.core.config import Settings, get_settings
from app.core.database import Base, get_db
from app.main import create_app
from app.models import (
    MediaAsset,
    TranscriptSegment,
    VideoAnalysisJob,
    VideoFrame,
    VisualObservation,
)
from app.pipeline.frame_extractor import (
    FrameExtractionError,
    build_sampling_plan,
    extract_key_frames,
)
from app.pipeline.video_coordinator import recover_stale_active_jobs, run_analysis_job
from app.repositories import video_repository as video_repo
from app.services.bedrock_service import (
    BedrockConfigurationError,
    BedrockMultimodalService,
    validate_bedrock_observations,
)
from app.services.local_storage import LocalStorageProvider
from app.services.storage_base import StorageError


def _make_synthetic_video(path: Path, *, num_frames: int = 90, fps: float = 10.0) -> Path:
    """Create a real valid MP4 video with distinct coloured textured frames using OpenCV."""
    fourcc = cv2.VideoWriter_fourcc(*"mp4v")
    writer = cv2.VideoWriter(str(path), fourcc, fps, (320, 240))
    assert writer.isOpened(), "OpenCV VideoWriter failed to open mp4v"
    for i in range(num_frames):
        frame = np.zeros((240, 320, 3), dtype=np.uint8)
        # Distinct shifting colour & high-contrast checkerboard so blur/dedup pass
        b = (i * 19) % 255
        g = (i * 37) % 255
        r = (i * 53) % 255
        frame[:, :] = (b, g, r)
        cv2.rectangle(frame, (10 + (i % 80), 10), (140 + (i % 80), 180), (255, 255, 255), 3)
        cv2.putText(frame, f"F{i}", (30, 120), cv2.FONT_HERSHEY_SIMPLEX, 1.5, (0, 0, 0), 3)
        writer.write(frame)
    writer.release()
    return path


def _make_test_env(tmp_path: Path, *, bedrock_model_id: str | None = None):
    db_file = tmp_path / "phase4_test.db"
    engine = create_engine(
        f"sqlite:///{db_file.as_posix()}",
        connect_args={"check_same_thread": False},
        future=True,
    )

    @event.listens_for(engine, "connect")
    def _fk(dbapi_conn, _rec) -> None:
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON")
        cur.close()

    Base.metadata.create_all(bind=engine)
    SessionFactory = sessionmaker(autocommit=False, autoflush=False, bind=engine, class_=ORMSession)
    settings = Settings(
        database_url=f"sqlite:///{db_file.as_posix()}",
        storage_mode="local",
        local_storage_dir=(tmp_path / "uploads").as_posix(),
        temp_media_dir=(tmp_path / "tmp").as_posix(),
        bedrock_model_id=bedrock_model_id,
        aws_access_key_id="TEST_ONLY" if bedrock_model_id else None,
        aws_secret_access_key="TEST_ONLY" if bedrock_model_id else None,
        frame_sample_interval_sec=2,
        max_frames_per_video=4,
        frame_blur_threshold=5.0,
        frame_batch_size=4,
    )
    return engine, SessionFactory, settings


def _seed_video_asset(
    db: ORMSession,
    settings: Settings,
    tmp_path: Path,
    *,
    session_id: str,
    file_name: str = "halwa.mp4",
    corrupt: bool = False,
) -> MediaAsset:
    storage = LocalStorageProvider(settings.local_storage_dir)
    media_id = str(uuid4())
    key = storage.build_key(session_id, media_id, file_name)
    if corrupt:
        data = b"not-a-real-video-file-at-all"
    else:
        vid_path = _make_synthetic_video(tmp_path / f"{media_id}_{file_name}")
        data = vid_path.read_bytes()
    storage.put_bytes(key, data, "video/mp4")
    asset = MediaAsset(
        id=media_id,
        session_id=session_id,
        file_name=file_name,
        file_type="video/mp4",
        storage_type="local",
        s3_key=key,
        file_size=len(data),
        upload_status="uploaded",
    )
    db.add(asset)
    db.commit()
    db.refresh(asset)
    return asset


def test_sampling_plan_enforces_hard_cap_with_transcript_priority() -> None:
    plan = build_sampling_plan(
        duration_sec=60.0,
        interval_sec=2,
        max_frames=4,
        transcript_timestamps=[5.0, 12.0, 20.0, 35.0, 50.0],
    )
    assert len(plan) == 4
    assert all(p.reason == "transcript_cue" for p in plan)
    assert [p.timestamp for p in plan] == [5.0, 12.0, 20.0, 35.0]


def test_frame_extraction_timestamp_provenance_and_corrupt_video(tmp_path: Path) -> None:
    video_path = _make_synthetic_video(tmp_path / "good.mp4", num_frames=60, fps=10.0)

    # Normal extraction
    frames = extract_key_frames(video_path, interval_sec=2, max_frames=4, blur_threshold=5.0)
    assert 1 <= len(frames) <= 4
    assert all(f.jpeg_bytes.startswith(b"\xff\xd8") for f in frames)
    assert all(f.timestamp_source in {"decoder_reported", "fps_derived_estimate"} for f in frames)

    # Simulated missing PTS must label timestamps explicitly as fps_derived_estimate
    est_frames = extract_key_frames(
        video_path,
        interval_sec=2,
        max_frames=3,
        blur_threshold=5.0,
        simulate_missing_pts=True,
    )
    assert len(est_frames) >= 1
    assert all(f.timestamp_source == "fps_derived_estimate" for f in est_frames)
    assert all(f.timestamp_is_estimated is True for f in est_frames)

    # Corrupt video fails cleanly
    bad_path = tmp_path / "bad.mp4"
    bad_path.write_bytes(b"corrupt")
    with pytest.raises(FrameExtractionError):
        extract_key_frames(bad_path)


def test_strict_bedrock_validation_rejects_bad_confidence_modality_and_foreign_ids() -> None:
    allowed_frames = {"frame-a", "frame-b"}
    allowed_segs = {"seg-1"}

    payload = {
        "observations": [
            # 1. Valid gesture observation (uncertain, conflicting with transcript)
            {
                "category": "gesture_measurement",
                "observation_type": "utensil_addition",
                "description": "A spoon is visible pouring ghee into the pan.",
                "evidence_modality": "visual",
                "confidence": 0.72,
                "primary_frame_id": "frame-a",
                "supporting_frame_ids": ["frame-a", "frame-b"],
                "transcript_segment_id": "seg-1",
                "is_uncertain": True,
                "observed_utensil": "spoon",
                "observed_action": "pouring",
                "estimation_method": "visual_utensil_count",
                "estimated_min": 1,
                "estimated_max": 2,
                "unit": "spoon",
                "conflicts_with_transcript": True,
                "conflict_note": "Spoken instruction said 'a little ghee'.",
            },
            # 2. REJECTED: out-of-range confidence (must NOT be clamped!)
            {
                "category": "thickening",
                "observation_type": "readiness_cue",
                "description": "Mixture looks thicker.",
                "evidence_modality": "visual",
                "confidence": 1.5,
                "primary_frame_id": "frame-a",
                "supporting_frame_ids": ["frame-a"],
                "is_uncertain": False,
            },
            # 3. REJECTED: non-visual evidence_modality
            {
                "category": "stage_transition",
                "observation_type": "readiness_cue",
                "description": "Dish appears ready.",
                "evidence_modality": "smell",
                "confidence": 0.8,
                "primary_frame_id": "frame-a",
                "supporting_frame_ids": ["frame-a"],
                "is_uncertain": False,
            },
            # 4. REJECTED: foreign frame_id
            {
                "category": "milk_reduction",
                "observation_type": "readiness_cue",
                "description": "Milk has reduced by half.",
                "evidence_modality": "visual",
                "confidence": 0.85,
                "primary_frame_id": "foreign-frame-999",
                "supporting_frame_ids": ["foreign-frame-999"],
                "is_uncertain": False,
            },
            # 5. REJECTED: foreign transcript_segment_id
            {
                "category": "color_texture",
                "observation_type": "readiness_cue",
                "description": "Carrots look darker orange.",
                "evidence_modality": "visual",
                "confidence": 0.8,
                "primary_frame_id": "frame-a",
                "supporting_frame_ids": ["frame-a"],
                "transcript_segment_id": "foreign-seg-777",
                "is_uncertain": False,
            },
            # 6. REJECTED: unknown estimation_method WITH invented numeric range
            {
                "category": "gesture_measurement",
                "observation_type": "unclear_addition",
                "description": "Hand partially obscures spice addition.",
                "evidence_modality": "visual",
                "confidence": 0.4,
                "primary_frame_id": "frame-a",
                "supporting_frame_ids": ["frame-a"],
                "is_uncertain": True,
                "estimation_method": "unknown",
                "estimated_min": 2,
                "estimated_max": 3,
                "unit": "spoon",
            },
            # 7. Valid insufficient-evidence observation (null range)
            {
                "category": "gesture_measurement",
                "observation_type": "unclear_addition",
                "description": "Hand adds something off-center; exact tool is occluded.",
                "evidence_modality": "visual",
                "confidence": 0.35,
                "primary_frame_id": "frame-b",
                "supporting_frame_ids": ["frame-b"],
                "is_uncertain": True,
                "estimation_method": "insufficient_evidence",
                "estimated_min": None,
                "estimated_max": None,
                "unit": None,
            },
            # 8. REJECTED: sensory description phrase even when modality says visual
            {
                "category": "stage_transition",
                "observation_type": "readiness_cue",
                "description": "The spice aroma smells fully roasted now.",
                "evidence_modality": "visual",
                "confidence": 0.7,
                "primary_frame_id": "frame-a",
                "supporting_frame_ids": ["frame-a"],
                "is_uncertain": False,
            },
        ]
    }

    accepted, rejected = validate_bedrock_observations(
        json.dumps(payload),
        allowed_frame_ids=allowed_frames,
        allowed_segment_ids=allowed_segs,
    )
    assert len(accepted) == 2
    assert len(rejected) == 6
    assert accepted[0].conflicts_with_transcript is True
    assert accepted[1].estimation_method == "insufficient_evidence"
    assert accepted[1].estimated_min is None


def test_full_analysis_lifecycle_force_restart_failure_preservation_and_evidence(
    tmp_path: Path,
) -> None:
    engine, SessionFactory, settings = _make_test_env(
        tmp_path, bedrock_model_id="test.multimodal.model"
    )
    db = SessionFactory()

    # Build a mock Bedrock service returning valid JSON referencing exact prompt frame IDs
    def _mock_bedrock_factory(_settings: Settings) -> BedrockMultimodalService:
        mock_client = MagicMock()

        def _converse(**kwargs):
            blocks = kwargs["messages"][0]["content"]
            prompt_frame_ids = [
                b["text"].removeprefix("Frame ID: ").strip()
                for b in blocks
                if "text" in b and b["text"].startswith("Frame ID: ")
            ]
            system_text = kwargs["system"][0]["text"]
            fid = prompt_frame_ids[0]
            if "Gesture-to-Measurement" in system_text:
                body = {
                    "observations": [
                        {
                            "category": "gesture_measurement",
                            "observation_type": "utensil_addition",
                            "description": "Visible spoon pouring ghee into pan.",
                            "evidence_modality": "visual",
                            "confidence": 0.78,
                            "primary_frame_id": fid,
                            "supporting_frame_ids": [fid],
                            "is_uncertain": True,
                            "observed_utensil": "spoon",
                            "observed_action": "pouring",
                            "estimation_method": "visual_utensil_count",
                            "estimated_min": 1,
                            "estimated_max": 2,
                            "unit": "spoon",
                        }
                    ]
                }
            else:
                body = {
                    "observations": [
                        {
                            "category": "milk_reduction",
                            "observation_type": "readiness_cue",
                            "description": "Milk level visibly reduced near the pan rim.",
                            "evidence_modality": "visual",
                            "confidence": 0.88,
                            "primary_frame_id": fid,
                            "supporting_frame_ids": [fid],
                            "is_uncertain": False,
                        }
                    ]
                }
            return {"output": {"message": {"content": [{"text": json.dumps(body)}]}}}

        mock_client.converse.side_effect = _converse
        return BedrockMultimodalService(client=mock_client, model_id="test.multimodal.model")

    def _override_get_db():
        req_db = SessionFactory()
        try:
            yield req_db
        finally:
            req_db.close()

    app = create_app()
    app.dependency_overrides[get_db] = _override_get_db
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_analysis_session_factory] = lambda: SessionFactory

    try:
        with TestClient(app) as client:
            sess_a = client.post("/api/sessions", json={"title": "Session A"}).json()["id"]
            sess_b = client.post("/api/sessions", json={"title": "Session B"}).json()["id"]
            asset = _seed_video_asset(db, settings, tmp_path, session_id=sess_a)

            # Seed a transcript segment to test alignment
            seg = TranscriptSegment(
                session_id=sess_a,
                start_time=0.0,
                end_time=4.0,
                text="Add a little ghee.",
                source="original_media",
            )
            db.add(seg)
            db.commit()

            # Run first full analysis via coordinator directly
            job1 = video_repo.create_analysis_job(
                db,
                session_id=sess_a,
                media_asset_id=asset.id,
                mode="full_analysis",
                model_id=settings.bedrock_model_id,
                frame_interval_sec=2,
                max_frames=4,
            )
            job1_id = job1.id
            run_analysis_job(
                job1_id,
                settings=settings,
                session_factory=SessionFactory,
                bedrock_factory=_mock_bedrock_factory,
            )

            # Check completion, temp dir cleanup, frames & observations
            job1_resp = client.get(f"/api/analysis-jobs/{job1_id}").json()
            assert job1_resp["status"] == "completed"
            assert job1_resp["frames_extracted"] >= 1
            assert job1_resp["observations_created"] == 2
            assert not (Path(settings.temp_media_dir) / f"analysis_{job1_id}").exists()

            # Duplicate analysis without force_restart -> 409
            dup = client.post(
                f"/api/sessions/{sess_a}/media/{asset.id}/analyze",
                json={"mode": "full_analysis"},
            )
            assert dup.status_code == 409

            # Verify frames, observations, estimates, and evidence endpoints
            frames = client.get(f"/api/sessions/{sess_a}/frames").json()
            obs = client.get(f"/api/sessions/{sess_a}/observations").json()
            estimates = client.get(f"/api/sessions/{sess_a}/estimates").json()
            assert len(frames) == job1_resp["frames_extracted"]
            assert len(obs) == 2
            assert len(estimates) == 1

            ev_resp = client.get(
                f"/api/observations/{obs[0]['id']}/evidence?session_id={sess_a}"
            )
            assert ev_resp.status_code == 200
            assert ev_resp.json()["primary_frame"]["id"] == obs[0]["frame_id"]

            # Session isolation check: Session B cannot access Session A's frame/observation
            assert (
                client.get(
                    f"/api/observations/{obs[0]['id']}/evidence?session_id={sess_b}"
                ).status_code
                == 404
            )
            assert (
                client.get(f"/api/frames/{frames[0]['id']}/url?session_id={sess_b}").status_code
                == 404
            )

            # RESTRICT check: deleting a referenced VideoFrame raises IntegrityError
            f_row = db.get(VideoFrame, frames[0]["id"])
            with pytest.raises(IntegrityError):
                db.delete(f_row)
                db.flush()
            db.rollback()

            # Failed force_restart MUST preserve job1's completed observations and frames!
            def _failing_bedrock_factory(_settings: Settings) -> BedrockMultimodalService:
                c = MagicMock()
                c.converse.side_effect = ClientError(
                    {"Error": {"Code": "ThrottlingException", "Message": "Slow down"}},
                    "Converse",
                )
                return BedrockMultimodalService(
                    client=c, model_id="test.multimodal.model", max_retries=0
                )

            job_fail = video_repo.create_analysis_job(
                db,
                session_id=sess_a,
                media_asset_id=asset.id,
                mode="full_analysis",
                model_id=settings.bedrock_model_id,
                frame_interval_sec=2,
                max_frames=4,
            )
            run_analysis_job(
                job_fail.id,
                settings=settings,
                session_factory=SessionFactory,
                bedrock_factory=_failing_bedrock_factory,
                supersede_completed=True,
            )
            assert client.get(f"/api/analysis-jobs/{job_fail.id}").json()["status"] == "failed"
            # Failed job's partial frames cleaned up
            fail_frames = db.scalars(
                select(VideoFrame).where(VideoFrame.analysis_job_id == job_fail.id)
            ).all()
            assert fail_frames == []
            # Original completed job STILL intact!
            assert len(client.get(f"/api/sessions/{sess_a}/observations").json()) == 2

            # Successful force_restart replaces old completed job cleanly (no duplicates!)
            job2 = video_repo.create_analysis_job(
                db,
                session_id=sess_a,
                media_asset_id=asset.id,
                mode="full_analysis",
                model_id=settings.bedrock_model_id,
                frame_interval_sec=2,
                max_frames=4,
            )
            run_analysis_job(
                job2.id,
                settings=settings,
                session_factory=SessionFactory,
                bedrock_factory=_mock_bedrock_factory,
                supersede_completed=True,
            )
            assert client.get(f"/api/analysis-jobs/{job2.id}").json()["status"] == "completed"
            assert client.get(f"/api/analysis-jobs/{job1_id}").status_code == 404
            assert len(client.get(f"/api/sessions/{sess_a}/observations").json()) == 2
    finally:
        app.dependency_overrides.clear()
        db.close()
        engine.dispose()


def test_corrupt_video_active_delete_guard_retryable_cleanup_and_missing_bedrock(
    tmp_path: Path,
) -> None:
    engine, SessionFactory, settings = _make_test_env(tmp_path, bedrock_model_id=None)
    db = SessionFactory()

    def _override_get_db():
        req_db = SessionFactory()
        try:
            yield req_db
        finally:
            req_db.close()

    app = create_app()
    app.dependency_overrides[get_db] = _override_get_db
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_analysis_session_factory] = lambda: SessionFactory

    try:
        with TestClient(app) as client:
            sess_id = client.post("/api/sessions", json={"title": "Cleanup Test"}).json()["id"]
            corrupt_asset = _seed_video_asset(
                db, settings, tmp_path, session_id=sess_id, file_name="bad.mp4", corrupt=True
            )

            # full_analysis without BEDROCK_MODEL_ID returns 503 (never fake observations)
            no_bedrock = client.post(
                f"/api/sessions/{sess_id}/media/{corrupt_asset.id}/analyze",
                json={"mode": "full_analysis"},
            )
            assert no_bedrock.status_code == 503

            # Corrupt video fails cleanly with temp dir deleted
            bad_job = video_repo.create_analysis_job(
                db,
                session_id=sess_id,
                media_asset_id=corrupt_asset.id,
                mode="frames_only",
                model_id=None,
                frame_interval_sec=2,
                max_frames=4,
            )
            run_analysis_job(bad_job.id, settings=settings, session_factory=SessionFactory)
            bad_status = client.get(f"/api/analysis-jobs/{bad_job.id}").json()
            assert bad_status["status"] == "failed"
            assert not (Path(settings.temp_media_dir) / f"analysis_{bad_job.id}").exists()

            # Concurrent media deletion guard: 409 while job is active
            active_job = video_repo.create_analysis_job(
                db,
                session_id=sess_id,
                media_asset_id=corrupt_asset.id,
                mode="frames_only",
                model_id=None,
                frame_interval_sec=2,
                max_frames=4,
            )
            assert client.delete(f"/api/media/{corrupt_asset.id}").status_code == 409

            # Stale job recovery transitions stranded active job to failed
            recovered = recover_stale_active_jobs(SessionFactory)
            assert recovered == 1
            assert client.get(f"/api/analysis-jobs/{active_job.id}").json()["status"] == "failed"

            # Illegal transition check
            refreshed_job = db.get(VideoAnalysisJob, active_job.id)
            assert refreshed_job is not None
            with pytest.raises(video_repo.InvalidJobTransitionError):
                video_repo.transition_job_status(db, refreshed_job, "analyzing")

            # Retryable storage cleanup: simulate delete_object failure preserving DB rows
            good_asset = _seed_video_asset(db, settings, tmp_path, session_id=sess_id)
            frame_job = video_repo.create_analysis_job(
                db,
                session_id=sess_id,
                media_asset_id=good_asset.id,
                mode="frames_only",
                model_id=None,
                frame_interval_sec=2,
                max_frames=3,
            )
            run_analysis_job(frame_job.id, settings=settings, session_factory=SessionFactory)
            frames = client.get(f"/api/sessions/{sess_id}/frames").json()
            assert len(frames) >= 1

            failing_storage = MagicMock()
            failing_storage.delete_object.side_effect = StorageError("Simulated S3 outage")
            with patch(
                "app.repositories.video_repository.get_storage_provider_by_name",
                return_value=failing_storage,
            ):
                fail_del = client.delete(f"/api/media/{good_asset.id}")
                assert fail_del.status_code == 502

            # DB frame rows MUST still exist with cleanup_status='failed' for retry
            remaining = db.scalars(
                select(VideoFrame).where(VideoFrame.analysis_job_id == frame_job.id)
            ).all()
            assert len(remaining) >= 1
            assert all(f.cleanup_status == "failed" for f in remaining)

            # Retry DELETE succeeds once storage recovers
            ok_del = client.delete(f"/api/media/{good_asset.id}")
            assert ok_del.status_code == 204
            assert client.get(f"/api/media/{good_asset.id}").status_code == 404
    finally:
        app.dependency_overrides.clear()
        db.close()
        engine.dispose()


def test_bedrock_config_error_without_model_id() -> None:
    with pytest.raises(BedrockConfigurationError):
        BedrockMultimodalService.from_settings(Settings(bedrock_model_id=None))


def test_delete_session_with_phase4_data_active_guard_and_storage_failure(
    tmp_path: Path,
) -> None:
    engine, SessionFactory, settings = _make_test_env(
        tmp_path, bedrock_model_id="test.multimodal.model"
    )
    db = SessionFactory()
    storage = LocalStorageProvider(settings.local_storage_dir)

    def _override_get_db():
        req_db = SessionFactory()
        try:
            yield req_db
        finally:
            req_db.close()

    def _mock_bedrock_factory(_settings: Settings) -> BedrockMultimodalService:
        mock_client = MagicMock()

        def _converse(**kwargs):
            blocks = kwargs["messages"][0]["content"]
            prompt_frame_ids = [
                b["text"].removeprefix("Frame ID: ").strip()
                for b in blocks
                if "text" in b and b["text"].startswith("Frame ID: ")
            ]
            system_text = kwargs["system"][0]["text"]
            fid = prompt_frame_ids[0]
            if "Gesture-to-Measurement" in system_text:
                body = {"observations": []}
            else:
                body = {
                    "observations": [
                        {
                            "category": "thickening",
                            "observation_type": "readiness_cue",
                            "description": "Mixture looks thicker around the edges.",
                            "evidence_modality": "visual",
                            "confidence": 0.82,
                            "primary_frame_id": fid,
                            "supporting_frame_ids": [fid],
                            "is_uncertain": False,
                        }
                    ]
                }
            return {"output": {"message": {"content": [{"text": json.dumps(body)}]}}}

        mock_client.converse.side_effect = _converse
        return BedrockMultimodalService(client=mock_client, model_id="test.multimodal.model")

    app = create_app()
    app.dependency_overrides[get_db] = _override_get_db
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_analysis_session_factory] = lambda: SessionFactory

    try:
        with TestClient(app) as client:
            sess_id = client.post("/api/sessions", json={"title": "Delete Me"}).json()["id"]
            asset = _seed_video_asset(db, settings, tmp_path, session_id=sess_id)
            media_path = storage.resolve_local_path(asset.s3_key or "")
            assert media_path.is_file()

            # 1. Completed Phase 4 job with frame + observation + evidence association
            job = video_repo.create_analysis_job(
                db,
                session_id=sess_id,
                media_asset_id=asset.id,
                mode="full_analysis",
                model_id=settings.bedrock_model_id,
                frame_interval_sec=2,
                max_frames=3,
            )
            run_analysis_job(
                job.id,
                settings=settings,
                session_factory=SessionFactory,
                bedrock_factory=_mock_bedrock_factory,
            )
            frames = client.get(f"/api/sessions/{sess_id}/frames").json()
            observations = client.get(f"/api/sessions/{sess_id}/observations").json()
            assert len(frames) >= 1
            assert len(observations) == 1
            frame_paths = [storage.resolve_local_path(f["s3_key"]) for f in frames]
            assert all(p.is_file() for p in frame_paths)

            # 2. Active job blocks session deletion with 409 Conflict
            active_job = video_repo.create_analysis_job(
                db,
                session_id=sess_id,
                media_asset_id=asset.id,
                mode="frames_only",
                model_id=None,
                frame_interval_sec=2,
                max_frames=3,
            )
            active_job_id = active_job.id
            assert client.delete(f"/api/sessions/{sess_id}").status_code == 409
            recover_stale_active_jobs(SessionFactory)
            assert client.get(f"/api/analysis-jobs/{active_job_id}").json()["status"] == "failed"

            # 3. Storage failure during session delete preserves ALL DB rows (zero partial deletion)
            failing_storage = MagicMock()
            failing_storage.delete_object.side_effect = StorageError("Simulated outage")
            with patch(
                "app.api.routes.sessions.get_storage_provider_by_name",
                return_value=failing_storage,
            ):
                fail_resp = client.delete(f"/api/sessions/{sess_id}")
                assert fail_resp.status_code == 502

            # Session, observations, frames, jobs, and media ALL still exist!
            assert client.get(f"/api/sessions/{sess_id}").status_code == 200
            assert len(client.get(f"/api/sessions/{sess_id}/observations").json()) == 1
            assert len(client.get(f"/api/sessions/{sess_id}/frames").json()) >= 1
            check_db = SessionFactory()
            try:
                assert (
                    check_db.scalars(
                        select(VideoFrame).where(
                            VideoFrame.session_id == sess_id,
                            VideoFrame.cleanup_status == "failed",
                        )
                    ).first()
                    is not None
                )
            finally:
                check_db.close()

            # 4. Retry succeeds once storage recovers; removes DB rows AND all files on disk
            ok_resp = client.delete(f"/api/sessions/{sess_id}")
            assert ok_resp.status_code == 204
            assert client.get(f"/api/sessions/{sess_id}").status_code == 404
            assert not media_path.exists()
            assert all(not p.exists() for p in frame_paths)
    finally:
        app.dependency_overrides.clear()
        db.close()
        engine.dispose()


def test_force_restart_logs_cleanup_failures_and_keeps_new_job_completed(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    engine, SessionFactory, settings = _make_test_env(
        tmp_path, bedrock_model_id=None
    )
    db = SessionFactory()
    try:
        from app.models import Session as CookingSession

        sess = CookingSession(title="Log Test")
        db.add(sess)
        db.commit()
        db.refresh(sess)
        asset = _seed_video_asset(db, settings, tmp_path, session_id=sess.id)

        job1 = video_repo.create_analysis_job(
            db,
            session_id=sess.id,
            media_asset_id=asset.id,
            mode="frames_only",
            model_id=None,
            frame_interval_sec=2,
            max_frames=2,
        )
        run_analysis_job(job1.id, settings=settings, session_factory=SessionFactory)

        job2 = video_repo.create_analysis_job(
            db,
            session_id=sess.id,
            media_asset_id=asset.id,
            mode="frames_only",
            model_id=None,
            frame_interval_sec=2,
            max_frames=2,
        )
        with (
            patch(
                "app.pipeline.video_coordinator.video_repo.cleanup_jobs_and_artifacts",
                return_value=[("frame-xyz", "S3 delete failed")],
            ),
            caplog.at_level("WARNING"),
        ):
            run_analysis_job(
                job2.id,
                settings=settings,
                session_factory=SessionFactory,
                supersede_completed=True,
            )

        check_db = SessionFactory()
        try:
            refreshed = check_db.get(VideoAnalysisJob, job2.id)
            assert refreshed is not None and refreshed.status == "completed"
        finally:
            check_db.close()
        assert any("frame-xyz" in rec.message and "Post-completion cleanup failed" in rec.message for rec in caplog.records)
    finally:
        db.close()
        engine.dispose()


def test_migration_0003_rejects_legacy_null_frame_id_observation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from alembic import command
    from alembic.config import Config
    from sqlalchemy import text

    db_file = tmp_path / "legacy_0002.db"
    db_url = f"sqlite:///{db_file.as_posix()}"
    backend_dir = Path(__file__).resolve().parent.parent

    cfg = Config(str(backend_dir / "alembic.ini"))
    cfg.set_main_option("script_location", str(backend_dir / "alembic"))

    monkeypatch.setenv("DATABASE_URL", db_url)
    get_settings.cache_clear()
    try:
        command.upgrade(cfg, "0002_phase3_transcription_notes")

        legacy_engine = create_engine(db_url, future=True)
        try:
            with legacy_engine.begin() as conn:
                conn.execute(
                    text(
                        "INSERT INTO sessions (id, title, status, created_at, updated_at) "
                        "VALUES ('sess-1', 'Legacy', 'created', CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"
                    )
                )
                conn.execute(
                    text(
                        "INSERT INTO visual_observations "
                        "(id, session_id, frame_id, observation_type, description, source) "
                        "VALUES ('obs-null', 'sess-1', NULL, 'legacy_cue', 'Old row', 'manual')"
                    )
                )
        finally:
            legacy_engine.dispose()

        with pytest.raises(RuntimeError, match="frame_id IS NULL"):
            command.upgrade(cfg, "0003_phase4_video_intelligence")
    finally:
        monkeypatch.delenv("DATABASE_URL", raising=False)
        get_settings.cache_clear()


def test_newer_frames_only_job_does_not_hide_full_analysis_observations(
    tmp_path: Path,
) -> None:
    """Phase 6B regression: observations stay visible across APIs & recipe evidence loader."""
    from datetime import datetime, timezone

    from app.agents.tools import load_session_evidence_bundle
    from app.models import Session as SessionModel

    engine, SessionFactory, settings = _make_test_env(tmp_path)
    db = SessionFactory()
    try:
        sess = SessionModel(title="Halwa Observations")
        db.add(sess)
        db.flush()
        asset = _seed_video_asset(db, settings, tmp_path, session_id=sess.id)

        full_job = VideoAnalysisJob(
            session_id=sess.id,
            media_asset_id=asset.id,
            status="completed",
            mode="full_analysis",
            completed_at=datetime(2026, 2, 1, 10, 0, tzinfo=timezone.utc),
        )
        frames_only_job = VideoAnalysisJob(
            session_id=sess.id,
            media_asset_id=asset.id,
            status="completed",
            mode="frames_only",
            completed_at=datetime(2026, 2, 2, 10, 0, tzinfo=timezone.utc),
        )
        db.add_all([full_job, frames_only_job])
        db.flush()

        # Newer full_analysis job with completed_at=NULL must NOT beat dated full_analysis job
        null_full_job = VideoAnalysisJob(
            session_id=sess.id,
            media_asset_id=asset.id,
            status="completed",
            mode="full_analysis",
            created_at=datetime(2026, 2, 3, 10, 0, tzinfo=timezone.utc),
            completed_at=None,
        )
        db.add(null_full_job)
        db.flush()

        frame_full = VideoFrame(
            session_id=sess.id,
            media_asset_id=asset.id,
            analysis_job_id=full_job.id,
            frame_index=0,
            timestamp=4.0,
            timestamp_source="decoder_reported",
            timestamp_is_estimated=False,
            processing_status="completed",
        )
        frame_only = VideoFrame(
            session_id=sess.id,
            media_asset_id=asset.id,
            analysis_job_id=frames_only_job.id,
            frame_index=0,
            timestamp=2.0,
            timestamp_source="decoder_reported",
            timestamp_is_estimated=False,
            processing_status="completed",
        )
        frame_null = VideoFrame(
            session_id=sess.id,
            media_asset_id=asset.id,
            analysis_job_id=null_full_job.id,
            frame_index=0,
            timestamp=8.0,
            timestamp_source="decoder_reported",
            timestamp_is_estimated=False,
            processing_status="completed",
        )
        db.add_all([frame_full, frame_only, frame_null])
        db.flush()

        obs_full = VisualObservation(
            session_id=sess.id,
            frame_id=frame_full.id,
            media_asset_id=asset.id,
            analysis_job_id=full_job.id,
            category="gesture_measurement",
            observation_type="pouring_ghee",
            description="Spoon pours ghee.",
            confidence=0.8,
            evidence_timestamp=4.0,
            evidence_timestamp_source="decoder_reported",
        )
        obs_null = VisualObservation(
            session_id=sess.id,
            frame_id=frame_null.id,
            media_asset_id=asset.id,
            analysis_job_id=null_full_job.id,
            category="thickening",
            observation_type="should_not_win",
            description="Should not beat dated completed job.",
            confidence=0.5,
            evidence_timestamp=8.0,
            evidence_timestamp_source="decoder_reported",
        )
        obs_legacy = VisualObservation(
            session_id=sess.id,
            frame_id=frame_full.id,
            media_asset_id=asset.id,
            analysis_job_id=None,
            category="color_texture",
            observation_type="legacy_cue",
            description="Legacy observation preserved.",
            confidence=0.7,
            evidence_timestamp=1.0,
            evidence_timestamp_source="decoder_reported",
        )
        db.add_all([obs_full, obs_null, obs_legacy])
        db.commit()

        # Frame listing still selects the latest completed job (frames_only_job)
        latest_frames = video_repo.list_frames_for_session(db, sess.id)
        assert [f.id for f in latest_frames] == [frame_only.id]

        # Observations & estimates preserve full_analysis + legacy NULL job consistently
        app = create_app()

        def override_get_db():
            s = SessionFactory()
            try:
                yield s
            finally:
                s.close()

        app.dependency_overrides[get_db] = override_get_db
        app.dependency_overrides[get_settings] = lambda: settings
        with (
            patch("app.main.recover_stale_active_jobs", return_value=0),
            patch("app.main.recover_stale_synthesis_jobs", return_value=0),
            TestClient(app) as client,
        ):
            obs_api = client.get(f"/api/sessions/{sess.id}/observations")
            assert obs_api.status_code == 200
            assert {o["id"] for o in obs_api.json()} == {obs_full.id, obs_legacy.id}

            est_api = client.get(f"/api/sessions/{sess.id}/estimates")
            assert est_api.status_code == 200
            assert [o["id"] for o in est_api.json()] == [obs_full.id]

            sources_api = client.get(f"/api/sessions/{sess.id}/sources")
            assert sources_api.status_code == 200
            assert {o["id"] for o in sources_api.json()["visual_observations"]} == {
                obs_full.id,
                obs_legacy.id,
            }

        bundle = load_session_evidence_bundle(db, sess.id)
        assert {o["source_id"] for o in bundle.visual_observations} == {
            obs_full.id,
            obs_legacy.id,
        }
    finally:
        db.close()
        engine.dispose()
