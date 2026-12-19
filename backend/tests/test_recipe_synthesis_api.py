from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session as ORMSession, sessionmaker

import app.models  # noqa: F401
from app.api.routes.recipe_synthesis import (
    get_synthesis_agent_factory,
    get_synthesis_session_factory,
)
from app.core.config import Settings, get_settings
from app.core.database import Base, get_db
from app.main import create_app
from app.models import (
    ClarificationItem,
    MediaAsset,
    Recipe,
    RecipeSynthesisJob,
    Session,
    UserNote,
    VideoAnalysisJob,
)
from app.repositories import recipe_repository as recipe_repo


def _make_test_app(tmp_path: Path, *, settings: Settings | None = None):
    db_file = tmp_path / "phase5c2_api.db"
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

    cfg = settings or Settings(
        bedrock_model_id="test.model",
        aws_region="us-west-2",
        database_url=f"sqlite:///{db_file.as_posix()}",
        local_storage_dir=str(tmp_path / "uploads"),
        temp_media_dir=str(tmp_path / "tmp"),
    )

    app = create_app()

    def override_get_db():
        db = SessionFactory()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_settings] = lambda: cfg
    app.dependency_overrides[get_synthesis_session_factory] = lambda: SessionFactory
    return app, engine, SessionFactory, cfg


def _seed_session_with_note(SessionFactory, title: str = "Gajar Halwa") -> tuple[str, str]:
    db = SessionFactory()
    try:
        sess = Session(title=title)
        db.add(sess)
        db.flush()
        note = UserNote(
            session_id=sess.id,
            input_type="text",
            note_type="tip",
            source="user_typed",
            content="Serves 4 people. Add 1 cup milk and a little ghee.",
        )
        db.add(note)
        db.commit()
        return sess.id, note.id
    finally:
        db.close()


def _valid_recipe_json(note_id: str, summary: dict, *, proposed=None, status="needs_clarification"):
    return json.dumps(
        {
            "title": "Nani's Gajar Halwa",
            "description": "Traditional slow-cooked carrot halwa.",
            "servings_text": "Serves 4",
            "servings_source_refs": [
                {"source_type": "typed_note", "source_id": note_id, "modality": "typed"}
            ],
            "status": status,
            "ingredients": [
                {
                    "name": "Milk",
                    "quantity_text": "1 cup",
                    "numeric_value": 1,
                    "estimated_min": None,
                    "estimated_max": None,
                    "unit": "cup",
                    "precision": "exact",
                    "is_uncertain": False,
                    "confidence": 0.95,
                    "conflict_note": None,
                    "source_refs": [
                        {"source_type": "typed_note", "source_id": note_id, "modality": "typed"}
                    ],
                },
                {
                    "name": "Ghee",
                    "quantity_text": "a little",
                    "numeric_value": None,
                    "estimated_min": None,
                    "estimated_max": None,
                    "unit": None,
                    "precision": "approximate",
                    "is_uncertain": True,
                    "confidence": None,
                    "conflict_note": None,
                    "source_refs": [
                        {"source_type": "typed_note", "source_id": note_id, "modality": "typed"}
                    ],
                },
            ],
            "preparation_steps": [],
            "cooking_steps": [
                {
                    "step_number": 1,
                    "instruction": "Add milk and cook gently.",
                    "duration_text": None,
                    "temperature_text": None,
                    "timestamp_start": None,
                    "timestamp_is_estimated": None,
                    "is_uncertain": False,
                    "confidence": 0.9,
                    "source_refs": [
                        {"source_type": "typed_note", "source_id": note_id, "modality": "typed"}
                    ],
                }
            ],
            "cooking_cues": [],
            "uncertainties": [],
            "proposed_clarifications": proposed if proposed is not None else [],
            "source_summary": summary,
        }
    )


def test_start_synthesis_valid_worker_execution_and_job_recipe_endpoints(tmp_path: Path) -> None:
    app, engine, SessionFactory, _cfg = _make_test_app(tmp_path)
    try:
        sess_id, note_id = _seed_session_with_note(SessionFactory)
        other_id, _ = _seed_session_with_note(SessionFactory, title="Other Session")

        def make_fake_agent(_settings):
            def invoke(_prompt: str):
                db = SessionFactory()
                try:
                    from app.agents.tools import load_session_evidence_bundle

                    b = load_session_evidence_bundle(db, sess_id)
                    return _valid_recipe_json(
                        note_id,
                        b.summary.model_dump(),
                        status="needs_clarification",
                        proposed=[
                            {
                                "category": "uncertain_estimate",
                                "field_reference": "ingredients.ghee",
                                "question": "How much ghee should be used?",
                                "suggested_value": "a little",
                                "source_refs": [
                                    {
                                        "source_type": "typed_note",
                                        "source_id": note_id,
                                        "modality": "typed",
                                    }
                                ],
                            }
                        ],
                    )
                finally:
                    db.close()

            return invoke

        app.dependency_overrides[get_synthesis_agent_factory] = lambda: make_fake_agent

        with (
            patch("app.api.routes.recipe_synthesis.build_bedrock_model", return_value=MagicMock()),
            patch("app.main.recover_stale_active_jobs", return_value=0),
            patch("app.main.recover_stale_synthesis_jobs", return_value=0),
            TestClient(app) as client,
        ):
            # 1. Start synthesis -> 202 Accepted (BackgroundTasks executes synchronously in TestClient)
            resp = client.post(f"/api/sessions/{sess_id}/recipes/synthesize", json={})
            assert resp.status_code == 202, resp.text
            job_body = resp.json()
            assert job_body["session_id"] == sess_id
            job_id = job_body["id"]

            # 2. List & detail jobs
            jobs_list = client.get(f"/api/sessions/{sess_id}/synthesis-jobs")
            assert jobs_list.status_code == 200
            assert len(jobs_list.json()) == 1
            assert jobs_list.json()[0]["status"] == "completed"

            job_detail = client.get(f"/api/synthesis-jobs/{job_id}?session_id={sess_id}")
            assert job_detail.status_code == 200
            assert job_detail.json()["status"] == "completed"

            # Cross-session job check returns 404
            assert client.get(f"/api/synthesis-jobs/{job_id}?session_id={other_id}").status_code == 404

            # Missing job returns 404
            assert (
                client.get("/api/synthesis-jobs/00000000-0000-0000-0000-000000000099").status_code
                == 404
            )

            # 3. Recipe list / latest / detail
            recipes = client.get(f"/api/sessions/{sess_id}/recipes")
            assert recipes.status_code == 200
            assert len(recipes.json()) == 1
            recipe_id = recipes.json()[0]["id"]
            assert recipes.json()[0]["version"] == 1
            assert recipes.json()[0]["servings_text"] == "Serves 4"

            latest = client.get(f"/api/sessions/{sess_id}/recipes/latest")
            assert latest.status_code == 200
            assert latest.json()["id"] == recipe_id
            assert len(latest.json()["servings_source_refs"]) == 1

            detail = client.get(f"/api/sessions/{sess_id}/recipes/{recipe_id}")
            assert detail.status_code == 200
            assert detail.json()["title"] == "Nani's Gajar Halwa"

            # Cross-session recipe access rejected
            assert client.get(f"/api/sessions/{other_id}/recipes/{recipe_id}").status_code == 404
            assert client.get(f"/api/sessions/{other_id}/recipes/latest").status_code == 404
    finally:
        engine.dispose()


def test_start_synthesis_guards_empty_config_and_duplicate_active(tmp_path: Path) -> None:
    no_model_cfg = Settings(
        bedrock_model_id=None,
        aws_region="us-west-2",
        database_url=f"sqlite:///{(tmp_path / 'phase5c2_api.db').as_posix()}",
        local_storage_dir=str(tmp_path / "uploads"),
        temp_media_dir=str(tmp_path / "tmp"),
    )
    app, engine, SessionFactory, _cfg = _make_test_app(tmp_path, settings=no_model_cfg)
    try:
        db = SessionFactory()
        empty = Session(title="Empty Session")
        db.add(empty)
        db.commit()
        empty_id = empty.id
        db.close()

        sess_id, _ = _seed_session_with_note(SessionFactory)

        with (
            patch("app.main.recover_stale_active_jobs", return_value=0),
            patch("app.main.recover_stale_synthesis_jobs", return_value=0),
            TestClient(app) as client,
        ):
            # Missing session -> 404
            assert (
                client.post(
                    "/api/sessions/00000000-0000-0000-0000-000000000099/recipes/synthesize"
                ).status_code
                == 404
            )
            assert (
                client.get(
                    "/api/sessions/00000000-0000-0000-0000-000000000099/synthesis-jobs"
                ).status_code
                == 404
            )

            # Empty session (no usable evidence) -> 400
            r_empty = client.post(f"/api/sessions/{empty_id}/recipes/synthesize")
            assert r_empty.status_code == 400

            # Missing BEDROCK_MODEL_ID -> 503
            r_cfg = client.post(f"/api/sessions/{sess_id}/recipes/synthesize")
            assert r_cfg.status_code == 503

            # Missing Strands SDK -> 503
            with patch("app.api.routes.recipe_synthesis._is_strands_available", return_value=False):
                r_strands = client.post(f"/api/sessions/{sess_id}/recipes/synthesize")
                assert r_strands.status_code == 503

            # Active queued job blocks duplicate request with 409 (even if force_resynthesize=True)
            db = SessionFactory()
            active = recipe_repo.create_synthesis_job(db, session_id=sess_id, model_id="test.model")
            db.close()
            r_dup = client.post(
                f"/api/sessions/{sess_id}/recipes/synthesize",
                json={"force_resynthesize": True},
            )
            assert r_dup.status_code == 409
            assert active.id in r_dup.json()["detail"]
    finally:
        engine.dispose()


def test_clarifications_lifecycle_filtering_and_finalization_policy(tmp_path: Path) -> None:
    app, engine, SessionFactory, _cfg = _make_test_app(tmp_path)
    try:
        sess_id, note_id = _seed_session_with_note(SessionFactory)
        other_id, _ = _seed_session_with_note(SessionFactory, title="Other")

        db = SessionFactory()
        recipe = Recipe(
            session_id=sess_id,
            title="Halwa",
            status="needs_clarification",
            version=1,
            ingredients=[
                {
                    "name": "Ghee",
                    "quantity_text": "a little",
                    "precision": "approximate",
                    "is_uncertain": True,
                }
            ],
            preparation_steps=[],
            cooking_steps=[],
            cooking_cues=[],
            uncertainties=[{"field_reference": "ingredients.ghee", "reason": "Approx"}],
        )
        c1 = ClarificationItem(
            session_id=sess_id,
            category="uncertain_estimate",
            field_reference="ingredients.ghee",
            question="How much ghee?",
            status="pending",
        )
        c2 = ClarificationItem(
            session_id=sess_id,
            category="missing_quantity",
            field_reference="ingredients.sugar",
            question="How much sugar?",
            status="pending",
        )
        c3 = ClarificationItem(
            session_id=sess_id,
            category="other",
            field_reference="ingredients.raisins",
            question="Add raisins?",
            status="pending",
        )
        db.add_all([recipe, c1, c2, c3])
        db.commit()
        recipe_id, c1_id, c2_id, c3_id = recipe.id, c1.id, c2.id, c3.id
        db.close()

        with (
            patch("app.main.recover_stale_active_jobs", return_value=0),
            patch("app.main.recover_stale_synthesis_jobs", return_value=0),
            TestClient(app) as client,
        ):
            # Status filtering returns deterministic creation order
            pending_list = client.get(f"/api/sessions/{sess_id}/clarifications?status=pending")
            assert pending_list.status_code == 200
            assert [c["id"] for c in pending_list.json()] == [c1_id, c2_id, c3_id]

            # Confirmed requires non-empty user_response -> 422
            bad_conf = client.patch(
                f"/api/sessions/{sess_id}/clarifications/{c2_id}",
                json={"status": "confirmed", "user_response": "   "},
            )
            assert bad_conf.status_code == 422

            # Cross-session clarification PATCH rejected -> 404
            assert (
                client.patch(
                    f"/api/sessions/{other_id}/clarifications/{c2_id}",
                    json={"status": "dismissed"},
                ).status_code
                == 404
            )

            # Finalize blocked while pending clarifications exist -> 409 structured blockers
            fin_blocked = client.post(f"/api/sessions/{sess_id}/recipes/{recipe_id}/finalize")
            assert fin_blocked.status_code == 409
            assert fin_blocked.json()["detail"]["pending_count"] == 3

            # Respond to all 3: kept_approx, confirmed, dismissed
            assert (
                client.patch(
                    f"/api/sessions/{sess_id}/clarifications/{c1_id}",
                    json={"status": "kept_approx", "user_response": "Keep as andaaz se"},
                ).status_code
                == 200
            )
            assert (
                client.patch(
                    f"/api/sessions/{sess_id}/clarifications/{c2_id}",
                    json={"status": "confirmed", "user_response": "100 g sugar"},
                ).status_code
                == 200
            )
            assert (
                client.patch(
                    f"/api/sessions/{sess_id}/clarifications/{c3_id}",
                    json={"status": "dismissed", "user_response": "Ignore raisins"},
                ).status_code
                == 200
            )

            assert (
                client.get(f"/api/sessions/{sess_id}/clarifications?status=kept_approx").json()[0][
                    "id"
                ]
                == c1_id
            )
            assert (
                client.get(f"/api/sessions/{sess_id}/clarifications?status=dismissed").json()[0][
                    "id"
                ]
                == c3_id
            )

            # Finalize blocked while synthesis job is active -> 409
            db = SessionFactory()
            active_synth = recipe_repo.create_synthesis_job(
                db, session_id=sess_id, model_id="test.model"
            )
            db.close()
            fin_active = client.post(f"/api/sessions/{sess_id}/recipes/{recipe_id}/finalize")
            assert fin_active.status_code == 409
            assert fin_active.json()["detail"]["active_job_id"] == active_synth.id

            # Mark synthesis failed so finalize can proceed
            db = SessionFactory()
            job_row = recipe_repo.get_synthesis_job(db, active_synth.id)
            recipe_repo.transition_synthesis_job_status(db, job_row, "failed", error_message="done")
            db.close()

            # Finalize allowed with kept_approx and retains uncertainties visibly
            fin_ok = client.post(f"/api/sessions/{sess_id}/recipes/{recipe_id}/finalize")
            assert fin_ok.status_code == 200
            body = fin_ok.json()
            assert body["recipe"]["status"] == "finalized"
            assert body["session_status"] == "completed"
            assert body["retained_approximation_count"] == 1
            assert len(body["recipe"]["uncertainties"]) == 1
            assert body["recipe"]["ingredients"][0]["precision"] == "approximate"

            # Idempotent repeat finalize
            fin_repeat = client.post(f"/api/sessions/{sess_id}/recipes/{recipe_id}/finalize")
            assert fin_repeat.status_code == 200
            assert fin_repeat.json()["recipe"]["status"] == "finalized"

            # Finalized recipe blocks redundant synthesis without force_resynthesize
            with patch(
                "app.api.routes.recipe_synthesis.build_bedrock_model", return_value=MagicMock()
            ):
                r_fin_dup = client.post(f"/api/sessions/{sess_id}/recipes/synthesize", json={})
                assert r_fin_dup.status_code == 409
    finally:
        engine.dispose()


def test_session_delete_guards_active_synthesis_and_video_jobs_and_startup_recovery(
    tmp_path: Path,
) -> None:
    app, engine, SessionFactory, _cfg = _make_test_app(tmp_path)
    try:
        sess_synth_id, _ = _seed_session_with_note(SessionFactory, title="Active Synth")
        sess_video_id, _ = _seed_session_with_note(SessionFactory, title="Active Video")

        db = SessionFactory()
        synth_job = RecipeSynthesisJob(session_id=sess_synth_id, status="running")
        media = MediaAsset(
            session_id=sess_video_id,
            file_name="clip.mp4",
            file_type="video/mp4",
            storage_type="local",
            s3_key="local/clip.mp4",
            file_size=128,
            upload_status="uploaded",
        )
        db.add_all([synth_job, media])
        db.flush()
        video_job = VideoAnalysisJob(
            session_id=sess_video_id,
            media_asset_id=media.id,
            status="analyzing",
            mode="full_analysis",
        )
        db.add(video_job)
        db.commit()
        db.close()

        with (
            patch("app.main.recover_stale_active_jobs", return_value=0) as mock_vid_rec,
            patch("app.main.recover_stale_synthesis_jobs", return_value=0) as mock_synth_rec,
            TestClient(app) as client,
        ):
            # Both startup recovery hooks invoked
            assert mock_vid_rec.call_count == 1
            assert mock_synth_rec.call_count == 1

            # Active synthesis blocks DELETE /api/sessions/{id} -> 409
            del_synth = client.delete(f"/api/sessions/{sess_synth_id}")
            assert del_synth.status_code == 409
            assert "recipe synthesis job" in del_synth.json()["detail"].lower()

            # Existing active video-analysis guard remains intact -> 409
            del_video = client.delete(f"/api/sessions/{sess_video_id}")
            assert del_video.status_code == 409
            assert "video analysis job" in del_video.json()["detail"].lower()

        # Startup does not crash even if recovery hook raises
        with (
            patch("app.main.recover_stale_active_jobs", return_value=0),
            patch(
                "app.main.recover_stale_synthesis_jobs",
                side_effect=RuntimeError("recovery boom"),
            ),
            TestClient(app) as client2,
        ):
            assert client2.get("/api/health").status_code == 200
    finally:
        engine.dispose()


def test_route_precedence_partial_evidence_modes_and_session_locking(tmp_path: Path) -> None:
    from app.models import TranscriptSegment, VideoFrame, VisualObservation

    app, engine, SessionFactory, _cfg = _make_test_app(tmp_path)
    try:
        db = SessionFactory()
        s_audio = Session(title="Audio Note Transcript Only")
        s_visual = Session(title="Visual Observation Only")
        db.add_all([s_audio, s_visual])
        db.flush()

        db.add(
            TranscriptSegment(
                session_id=s_audio.id,
                start_time=0.0,
                end_time=4.0,
                text="Grandmother says add a little cardamom.",
                confidence=0.9,
                source="audio_note",
            )
        )
        frame = VideoFrame(
            session_id=s_visual.id,
            frame_index=0,
            timestamp=3.0,
            timestamp_source="fps_derived_estimate",
            timestamp_is_estimated=True,
            processing_status="completed",
        )
        db.add(frame)
        db.flush()
        db.add(
            VisualObservation(
                session_id=s_visual.id,
                frame_id=frame.id,
                category="thickening",
                observation_type="milk_reduced",
                description="Milk appears reduced and thickened.",
                confidence=0.85,
                evidence_timestamp=3.0,
                evidence_timestamp_source="fps_derived_estimate",
            )
        )
        db.commit()
        audio_id, visual_id = s_audio.id, s_visual.id
        db.close()

        app.dependency_overrides[get_synthesis_agent_factory] = lambda: (
            lambda _cfg: (lambda _p: "not valid json")
        )

        with (
            patch("app.api.routes.recipe_synthesis.build_bedrock_model", return_value=MagicMock()),
            patch("app.main.recover_stale_active_jobs", return_value=0),
            patch("app.main.recover_stale_synthesis_jobs", return_value=0),
            patch(
                "app.api.routes.recipe_synthesis.recipe_repo.lock_session_for_versioning",
                wraps=recipe_repo.lock_session_for_versioning,
            ) as mock_lock,
            TestClient(app) as client,
        ):
            # /recipes/latest returns 404 (not 422 UUID validation error from /{recipe_id})
            r_latest_missing = client.get(f"/api/sessions/{audio_id}/recipes/latest")
            assert r_latest_missing.status_code == 404

            # audio_note_transcript-only session accepted (202); invalid agent output fails safely
            r_audio = client.post(f"/api/sessions/{audio_id}/recipes/synthesize", json={})
            assert r_audio.status_code == 202
            assert (
                client.get(f"/api/synthesis-jobs/{r_audio.json()['id']}").json()["status"]
                == "failed"
            )

            # visual_observation-only session accepted (202)
            r_visual = client.post(f"/api/sessions/{visual_id}/recipes/synthesize", json={})
            assert r_visual.status_code == 202
            assert (
                client.get(f"/api/synthesis-jobs/{r_visual.json()['id']}").json()["status"]
                == "failed"
            )

            # lock_session_for_versioning called on both synthesize requests
            assert mock_lock.call_count >= 2
    finally:
        engine.dispose()
