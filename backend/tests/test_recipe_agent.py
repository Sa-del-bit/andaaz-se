from __future__ import annotations

import copy
import json
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session as ORMSession, sessionmaker

import app.models  # noqa: F401
from app.agents import (
    NoUsableEvidenceError,
    RecipeAgentConfigurationError,
    RecipeAgentInvocationError,
    RecipeValidationError,
    build_bedrock_model,
    create_recipe_agent,
    load_session_evidence,
    load_session_evidence_bundle,
    synthesize_recipe,
    validate_recipe_draft,
    validate_recipe_draft_strict,
)
from app.agents.tools import reset_active_evidence_bundle, set_active_evidence_bundle
from app.core.config import Settings
from app.core.database import Base
from app.models import (
    ClarificationItem,
    MediaAsset,
    Session,
    TranscriptSegment,
    UserNote,
    VideoAnalysisJob,
    VideoFrame,
    VisualObservation,
)


def _make_isolated_db(tmp_path: Path):
    db_file = tmp_path / "phase5b.db"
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
    return engine, SessionFactory


def _seed_rich_session(db: ORMSession) -> dict[str, str]:
    sess = Session(title="Nani's Gajar Halwa")
    other = Session(title="Other Session")
    db.add_all([sess, other])
    db.flush()

    media = MediaAsset(
        session_id=sess.id,
        file_name="halwa.mp4",
        file_type="video/mp4",
        storage_type="local",
        s3_key="local/halwa.mp4",
        file_size=1024,
        upload_status="uploaded",
    )
    db.add(media)
    db.flush()

    # Older completed job (must be ignored in favor of latest completed job)
    old_job = VideoAnalysisJob(
        session_id=sess.id,
        media_asset_id=media.id,
        status="completed",
        mode="full_analysis",
        completed_at=datetime(2026, 1, 1, 10, 0, tzinfo=timezone.utc),
    )
    new_job = VideoAnalysisJob(
        session_id=sess.id,
        media_asset_id=media.id,
        status="completed",
        mode="full_analysis",
        completed_at=datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc),
    )
    db.add_all([old_job, new_job])
    db.flush()

    old_frame = VideoFrame(
        session_id=sess.id,
        media_asset_id=media.id,
        analysis_job_id=old_job.id,
        frame_index=0,
        timestamp=1.0,
        timestamp_source="fps_derived_estimate",
        timestamp_is_estimated=True,
        processing_status="completed",
    )
    frame = VideoFrame(
        session_id=sess.id,
        media_asset_id=media.id,
        analysis_job_id=new_job.id,
        frame_index=1,
        timestamp=12.5,
        timestamp_source="fps_derived_estimate",
        timestamp_is_estimated=True,
        processing_status="completed",
    )
    db.add_all([old_frame, frame])
    db.flush()

    old_obs = VisualObservation(
        session_id=sess.id,
        frame_id=old_frame.id,
        media_asset_id=media.id,
        analysis_job_id=old_job.id,
        category="gesture_measurement",
        observation_type="stale_obs",
        description="Stale observation from superseded job.",
        confidence=0.4,
        evidence_timestamp=1.0,
        evidence_timestamp_source="fps_derived_estimate",
    )
    obs = VisualObservation(
        session_id=sess.id,
        frame_id=frame.id,
        media_asset_id=media.id,
        analysis_job_id=new_job.id,
        category="gesture_measurement",
        observation_type="pouring_ghee",
        description="A steel spoon pours ghee into the kadhai.",
        confidence=0.82,
        evidence_timestamp=12.5,
        evidence_timestamp_source="fps_derived_estimate",
        metadata_json={
            "observed_utensil": "tablespoon",
            "observed_action": "pouring",
            "estimation_method": "visual_utensil_count",
            "estimated_min": 2,
            "estimated_max": 3,
            "unit": "tbsp",
            "is_uncertain": True,
        },
    )
    db.add_all([old_obs, obs])

    seg_orig = TranscriptSegment(
        session_id=sess.id,
        media_asset_id=media.id,
        start_time=0.0,
        end_time=6.0,
        text="Add two spoons of ghee and cook until a nice aroma comes.",
        confidence=0.95,
        speaker="spk_0",
        language="en-IN",
        source="original_media",
    )
    seg_approx = TranscriptSegment(
        session_id=sess.id,
        media_asset_id=media.id,
        start_time=6.0,
        end_time=12.0,
        text="Add thoda sa sugar andaaz se.",
        confidence=0.91,
        speaker="spk_0",
        language="en-IN",
        source="original_media",
    )
    seg_audio_note = TranscriptSegment(
        session_id=sess.id,
        start_time=0.0,
        end_time=4.0,
        text="My grandmother usually adds three spoons of ghee.",
        confidence=0.93,
        language="en-IN",
        source="audio_note",
    )
    seg_other = TranscriptSegment(
        session_id=other.id,
        start_time=0.0,
        end_time=5.0,
        text="Add 5 cups of water.",
        confidence=0.99,
        source="original_media",
    )
    db.add_all([seg_orig, seg_approx, seg_audio_note, seg_other])

    typed_note = UserNote(
        session_id=sess.id,
        input_type="text",
        note_type="tip",
        source="user_typed",
        content="Cook on low flame for 10 minutes until carrots soften.",
    )
    audio_note = UserNote(
        session_id=sess.id,
        input_type="audio",
        note_type="clarification",
        source="user_audio_note",
        content="She always uses full-fat milk.",
        original_audio_s3_key="local/note.webm",
    )
    db.add_all([typed_note, audio_note])

    clar_confirmed = ClarificationItem(
        session_id=sess.id,
        category="missing_quantity",
        field_reference="ingredients.carrots",
        question="How many grams of carrots?",
        user_response="500 g carrots",
        status="confirmed",
    )
    clar_kept = ClarificationItem(
        session_id=sess.id,
        category="uncertain_estimate",
        field_reference="ingredients.cardamom",
        question="How much cardamom?",
        suggested_value="a pinch",
        user_response="keep as a little pinch",
        status="kept_approx",
    )
    clar_pending = ClarificationItem(
        session_id=sess.id,
        category="source_conflict",
        field_reference="ingredients.ghee",
        question="Was it 2 or 3 spoons of ghee?",
        status="pending",
    )
    clar_dismissed = ClarificationItem(
        session_id=sess.id,
        category="other",
        field_reference="ingredients.raisins",
        question="Did she add raisins?",
        user_response="No, ignore that suggestion",
        status="dismissed",
    )
    db.add_all([clar_confirmed, clar_kept, clar_pending, clar_dismissed])
    db.commit()

    return {
        "session_id": sess.id,
        "other_session_id": other.id,
        "seg_orig": seg_orig.id,
        "seg_approx": seg_approx.id,
        "seg_audio_note": seg_audio_note.id,
        "seg_other": seg_other.id,
        "typed_note": typed_note.id,
        "audio_note": audio_note.id,
        "obs": obs.id,
        "old_obs": old_obs.id,
        "clar_confirmed": clar_confirmed.id,
        "clar_kept": clar_kept.id,
        "clar_pending": clar_pending.id,
        "clar_dismissed": clar_dismissed.id,
    }


def _valid_payload(ids: dict[str, str], summary_dict: dict) -> dict:
    return {
        "title": "Nani's Gajar Halwa",
        "description": "Traditional slow-cooked carrot halwa preserving family notes.",
        "servings_text": None,
        "status": "needs_clarification",
        "ingredients": [
            {
                "name": "Carrots",
                "quantity_text": "500 g",
                "numeric_value": 500,
                "estimated_min": None,
                "estimated_max": None,
                "unit": "g",
                "precision": "exact",
                "is_uncertain": False,
                "confidence": 1.0,
                "conflict_note": None,
                "source_refs": [
                    {
                        "source_type": "clarification",
                        "source_id": ids["clar_confirmed"],
                        "modality": "user_confirmed",
                    }
                ],
            },
            {
                "name": "Ghee",
                "quantity_text": "2–3 tbsp (conflicting accounts)",
                "numeric_value": None,
                "estimated_min": 2,
                "estimated_max": 3,
                "unit": "tbsp",
                "precision": "estimated",
                "is_uncertain": True,
                "confidence": 0.82,
                "conflict_note": "Original transcript says 2 spoons; audio note says 3 spoons.",
                "source_refs": [
                    {
                        "source_type": "transcript_segment",
                        "source_id": ids["seg_orig"],
                        "modality": "spoken",
                    },
                    {
                        "source_type": "audio_note_transcript",
                        "source_id": ids["seg_audio_note"],
                        "modality": "spoken",
                    },
                    {
                        "source_type": "visual_observation",
                        "source_id": ids["obs"],
                        "modality": "visual",
                    },
                ],
            },
            {
                "name": "Sugar",
                "quantity_text": "thoda sa, andaaz se",
                "numeric_value": None,
                "estimated_min": None,
                "estimated_max": None,
                "unit": None,
                "precision": "approximate",
                "is_uncertain": True,
                "confidence": 0.9,
                "conflict_note": None,
                "source_refs": [
                    {
                        "source_type": "transcript_segment",
                        "source_id": ids["seg_approx"],
                        "modality": "spoken",
                    }
                ],
            },
            {
                "name": "Cardamom",
                "quantity_text": "a little pinch",
                "numeric_value": None,
                "estimated_min": None,
                "estimated_max": None,
                "unit": "pinch",
                "precision": "approximate",
                "is_uncertain": True,
                "confidence": None,
                "conflict_note": None,
                "source_refs": [
                    {
                        "source_type": "clarification",
                        "source_id": ids["clar_kept"],
                        "modality": "user_confirmed",
                    }
                ],
            },
            {
                "name": "Full-fat milk",
                "quantity_text": None,
                "numeric_value": None,
                "estimated_min": None,
                "estimated_max": None,
                "unit": None,
                "precision": "unknown",
                "is_uncertain": True,
                "confidence": None,
                "conflict_note": None,
                "source_refs": [
                    {
                        "source_type": "audio_note",
                        "source_id": ids["audio_note"],
                        "modality": "spoken",
                    }
                ],
            },
        ],
        "preparation_steps": [],
        "cooking_steps": [
            {
                "step_number": 1,
                "instruction": "Cook carrots in ghee on low flame for 10 minutes until softened.",
                "duration_text": "10 minutes",
                "temperature_text": "low flame",
                "timestamp_start": 12.5,
                "timestamp_is_estimated": True,
                "is_uncertain": False,
                "confidence": 0.9,
                "source_refs": [
                    {
                        "source_type": "typed_note",
                        "source_id": ids["typed_note"],
                        "modality": "typed",
                    },
                    {
                        "source_type": "visual_observation",
                        "source_id": ids["obs"],
                        "modality": "visual",
                    },
                ],
            }
        ],
        "cooking_cues": [
            {
                "cue": "Nice aroma comes from the cooking mixture.",
                "cue_type": "sensory_spoken",
                "modality": "spoken",
                "timestamp": None,
                "timestamp_is_estimated": None,
                "confidence": 0.95,
                "source_refs": [
                    {
                        "source_type": "transcript_segment",
                        "source_id": ids["seg_orig"],
                        "modality": "spoken",
                    }
                ],
            },
            {
                "cue": "Steel spoon pours ghee into the kadhai.",
                "cue_type": "visual",
                "modality": "visual",
                "timestamp": 12.5,
                "timestamp_is_estimated": True,
                "confidence": 0.82,
                "source_refs": [
                    {
                        "source_type": "visual_observation",
                        "source_id": ids["obs"],
                        "modality": "visual",
                    }
                ],
            },
        ],
        "uncertainties": [
            {
                "field_reference": "ingredients.ghee",
                "reason": "Sources disagree on whether 2 or 3 spoons of ghee are added.",
                "kind": "source_conflict",
                "conflicting_statements": [
                    "Add two spoons of ghee.",
                    "My grandmother usually adds three spoons of ghee.",
                ],
                "source_refs": [
                    {
                        "source_type": "transcript_segment",
                        "source_id": ids["seg_orig"],
                        "modality": "spoken",
                    },
                    {
                        "source_type": "audio_note_transcript",
                        "source_id": ids["seg_audio_note"],
                        "modality": "spoken",
                    },
                    {
                        "source_type": "clarification",
                        "source_id": ids["clar_pending"],
                        "modality": "user_confirmed",
                    },
                ],
            }
        ],
        "proposed_clarifications": [
            {
                "category": "missing_quantity",
                "field_reference": "ingredients.full_fat_milk",
                "question": "How much full-fat milk is used?",
                "suggested_value": None,
                "source_refs": [
                    {
                        "source_type": "audio_note",
                        "source_id": ids["audio_note"],
                        "modality": "spoken",
                    }
                ],
            }
        ],
        "source_summary": summary_dict,
    }


def test_load_evidence_separates_sources_and_excludes_dismissed_from_registry(
    tmp_path: Path,
) -> None:
    engine, SessionFactory = _make_isolated_db(tmp_path)
    db = SessionFactory()
    try:
        ids = _seed_rich_session(db)
        bundle = load_session_evidence_bundle(db, ids["session_id"])

        assert bundle.has_usable_evidence is True
        assert bundle.summary.original_transcript_count == 2
        assert bundle.summary.audio_note_transcript_count == 1
        assert bundle.summary.audio_note_count == 1
        assert bundle.summary.typed_note_count == 1
        # Only latest completed job observation is included (stale_obs excluded)
        assert bundle.summary.visual_observation_count == 1
        assert bundle.visual_observations[0]["source_id"] == ids["obs"]
        assert bundle.visual_observations[0]["timestamp_is_estimated"] is True
        assert bundle.summary.has_estimated_timestamps is True
        assert bundle.summary.partial_sources_used is False

        assert bundle.summary.confirmed_clarification_count == 1
        assert bundle.summary.kept_approx_clarification_count == 1
        assert bundle.summary.pending_clarification_count == 1
        assert bundle.summary.dismissed_clarification_count == 1

        # Foreign session segment never enters bundle
        assert ("transcript_segment", ids["seg_other"]) not in bundle.source_registry
        assert ("visual_observation", ids["old_obs"]) not in bundle.source_registry
        # Dismissed clarification stays historical only and excluded from accepted registry
        assert ("clarification", ids["clar_dismissed"]) not in bundle.source_registry
        assert ids["clar_dismissed"] in bundle.dismissed_clarification_ids

        # Verify @tool wrappers return expected JSON via context binding
        token = set_active_evidence_bundle(bundle)
        try:
            loaded = json.loads(load_session_evidence())
            assert loaded["session_id"] == ids["session_id"]
            assert len(loaded["clarifications"]["dismissed_historical_only"]) == 1

            payload = _valid_payload(ids, bundle.summary.model_dump())
            check = json.loads(validate_recipe_draft(json.dumps(payload)))
            assert check == {"valid": True, "errors": []}
        finally:
            reset_active_evidence_bundle(token)
    finally:
        db.close()
        engine.dispose()


def test_validator_accepts_grounded_recipe_with_all_source_rules(tmp_path: Path) -> None:
    engine, SessionFactory = _make_isolated_db(tmp_path)
    db = SessionFactory()
    try:
        ids = _seed_rich_session(db)
        bundle = load_session_evidence_bundle(db, ids["session_id"])
        payload = _valid_payload(ids, bundle.summary.model_dump())

        output = validate_recipe_draft_strict(json.dumps(payload), bundle)
        assert output.status == "needs_clarification"
        assert output.servings_text is None
        assert len(output.ingredients) == 5
        assert output.ingredients[2].quantity_text == "thoda sa, andaaz se"
        assert output.ingredients[4].precision == "unknown"
        assert output.ingredients[4].is_uncertain is True
        assert output.cooking_cues[0].cue_type == "sensory_spoken"
    finally:
        db.close()
        engine.dispose()


@pytest.mark.parametrize("bad_confidence", [1.2, -0.1])
def test_validator_rejects_invalid_confidence_without_clamping(
    tmp_path: Path, bad_confidence: float
) -> None:
    engine, SessionFactory = _make_isolated_db(tmp_path)
    db = SessionFactory()
    try:
        ids = _seed_rich_session(db)
        bundle = load_session_evidence_bundle(db, ids["session_id"])
        payload = _valid_payload(ids, bundle.summary.model_dump())
        payload["ingredients"][0]["confidence"] = bad_confidence

        with pytest.raises(RecipeValidationError, match="confidence"):
            validate_recipe_draft_strict(json.dumps(payload), bundle)
    finally:
        db.close()
        engine.dispose()


def test_validator_rejects_session_leak_type_mismatch_and_duplicate_refs(tmp_path: Path) -> None:
    engine, SessionFactory = _make_isolated_db(tmp_path)
    db = SessionFactory()
    try:
        ids = _seed_rich_session(db)
        bundle = load_session_evidence_bundle(db, ids["session_id"])

        # Foreign session source ID
        p_foreign = _valid_payload(ids, bundle.summary.model_dump())
        p_foreign["ingredients"][2]["source_refs"] = [
            {"source_type": "transcript_segment", "source_id": ids["seg_other"], "modality": "spoken"}
        ]
        with pytest.raises(RecipeValidationError, match="does not exist in session"):
            validate_recipe_draft_strict(json.dumps(p_foreign), bundle)

        # Source type mismatch (typed_note ID labelled as transcript_segment)
        p_mismatch = _valid_payload(ids, bundle.summary.model_dump())
        p_mismatch["cooking_steps"][0]["source_refs"][0]["source_type"] = "transcript_segment"
        p_mismatch["cooking_steps"][0]["source_refs"][0]["modality"] = "spoken"
        with pytest.raises(RecipeValidationError, match="has type 'typed_note'"):
            validate_recipe_draft_strict(json.dumps(p_mismatch), bundle)

        # Duplicate SourceRef on same item
        p_dup = _valid_payload(ids, bundle.summary.model_dump())
        dup_ref = copy.deepcopy(p_dup["ingredients"][2]["source_refs"][0])
        p_dup["ingredients"][2]["source_refs"].append(dup_ref)
        with pytest.raises(RecipeValidationError, match="duplicate source_ref"):
            validate_recipe_draft_strict(json.dumps(p_dup), bundle)
    finally:
        db.close()
        engine.dispose()


def test_validator_rejects_dismissed_and_unresolved_clarification_misuse(tmp_path: Path) -> None:
    engine, SessionFactory = _make_isolated_db(tmp_path)
    db = SessionFactory()
    try:
        ids = _seed_rich_session(db)
        bundle = load_session_evidence_bundle(db, ids["session_id"])

        # Dismissed clarification cited on accepted ingredient -> rejected
        p_dismissed = _valid_payload(ids, bundle.summary.model_dump())
        p_dismissed["ingredients"][4]["source_refs"] = [
            {
                "source_type": "clarification",
                "source_id": ids["clar_dismissed"],
                "modality": "user_confirmed",
            }
        ]
        with pytest.raises(RecipeValidationError, match="dismissed clarification"):
            validate_recipe_draft_strict(json.dumps(p_dismissed), bundle)

        # Dismissed clarification cited strictly inside uncertainties -> allowed as history
        p_hist = _valid_payload(ids, bundle.summary.model_dump())
        p_hist["uncertainties"][0]["source_refs"].append(
            {
                "source_type": "clarification",
                "source_id": ids["clar_dismissed"],
                "modality": "user_confirmed",
            }
        )
        validate_recipe_draft_strict(json.dumps(p_hist), bundle)

        # kept_approx cannot be marked non-uncertain or exact
        p_kept = _valid_payload(ids, bundle.summary.model_dump())
        p_kept["ingredients"][3]["is_uncertain"] = False
        with pytest.raises(RecipeValidationError, match="is_uncertain must be true"):
            validate_recipe_draft_strict(json.dumps(p_kept), bundle)

        p_kept_exact = _valid_payload(ids, bundle.summary.model_dump())
        p_kept_exact["ingredients"][3]["precision"] = "exact"
        p_kept_exact["ingredients"][3]["is_uncertain"] = False
        with pytest.raises(RecipeValidationError, match="kept_approx"):
            validate_recipe_draft_strict(json.dumps(p_kept_exact), bundle)

        # pending clarification cannot be treated as resolved on an ingredient
        p_pending = _valid_payload(ids, bundle.summary.model_dump())
        p_pending["ingredients"][4]["is_uncertain"] = False
        p_pending["ingredients"][4]["precision"] = "exact"
        p_pending["ingredients"][4]["numeric_value"] = 2
        p_pending["ingredients"][4]["quantity_text"] = "2 cups"
        p_pending["ingredients"][4]["unit"] = "cups"
        p_pending["ingredients"][4]["source_refs"] = [
            {
                "source_type": "clarification",
                "source_id": ids["clar_pending"],
                "modality": "user_confirmed",
            }
        ]
        with pytest.raises(RecipeValidationError, match="pending clarification"):
            validate_recipe_draft_strict(json.dumps(p_pending), bundle)
    finally:
        db.close()
        engine.dispose()


def test_validator_rejects_visual_sensory_attribution_and_hallucinated_numbers(
    tmp_path: Path,
) -> None:
    engine, SessionFactory = _make_isolated_db(tmp_path)
    db = SessionFactory()
    try:
        ids = _seed_rich_session(db)
        bundle = load_session_evidence_bundle(db, ids["session_id"])

        # Spoken smell/aroma attributed to visual modality
        p_sensory = _valid_payload(ids, bundle.summary.model_dump())
        p_sensory["cooking_cues"][0] = {
            "cue": "A pleasant aroma develops in the pan.",
            "cue_type": "visual",
            "modality": "visual",
            "timestamp": 12.5,
            "timestamp_is_estimated": True,
            "confidence": 0.7,
            "source_refs": [
                {"source_type": "visual_observation", "source_id": ids["obs"], "modality": "visual"}
            ],
        }
        with pytest.raises(RecipeValidationError, match="sensory cue"):
            validate_recipe_draft_strict(json.dumps(p_sensory), bundle)

        # Unsupported exact numeric quantity ("thoda sa" turned into 4 tbsp)
        p_qty = _valid_payload(ids, bundle.summary.model_dump())
        p_qty["ingredients"][2]["precision"] = "exact"
        p_qty["ingredients"][2]["numeric_value"] = 4
        p_qty["ingredients"][2]["quantity_text"] = "4 tbsp"
        p_qty["ingredients"][2]["is_uncertain"] = False
        with pytest.raises(RecipeValidationError, match="exact quantity value 4"):
            validate_recipe_draft_strict(json.dumps(p_qty), bundle)

        # Unsupported duration (30 minutes instead of 10 minutes)
        p_dur = _valid_payload(ids, bundle.summary.model_dump())
        p_dur["cooking_steps"][0]["duration_text"] = "30 minutes"
        with pytest.raises(RecipeValidationError, match="duration_text"):
            validate_recipe_draft_strict(json.dumps(p_dur), bundle)

        # Unsupported temperature (180°C never mentioned)
        p_temp = _valid_payload(ids, bundle.summary.model_dump())
        p_temp["cooking_steps"][0]["temperature_text"] = "180°C"
        with pytest.raises(RecipeValidationError, match="temperature_text"):
            validate_recipe_draft_strict(json.dumps(p_temp), bundle)

        # Estimated timestamp falsely marked exact
        p_ts = _valid_payload(ids, bundle.summary.model_dump())
        p_ts["cooking_steps"][0]["timestamp_is_estimated"] = False
        with pytest.raises(RecipeValidationError, match="timestamp_is_estimated"):
            validate_recipe_draft_strict(json.dumps(p_ts), bundle)
    finally:
        db.close()
        engine.dispose()


def test_synthesize_recipe_single_repair_succeeds_and_double_failure_raises(
    tmp_path: Path,
) -> None:
    engine, SessionFactory = _make_isolated_db(tmp_path)
    db = SessionFactory()
    try:
        ids = _seed_rich_session(db)
        bundle = load_session_evidence_bundle(db, ids["session_id"])
        valid_json = json.dumps(_valid_payload(ids, bundle.summary.model_dump()))
        bad_payload = _valid_payload(ids, bundle.summary.model_dump())
        bad_payload["cooking_steps"][0]["temperature_text"] = "220°C"
        bad_json = json.dumps(bad_payload)

        settings = Settings(bedrock_model_id="test.model", aws_region="us-west-2")

        # Case 1: first call invalid, single repair returns AgentResult-like valid JSON
        calls_ok: list[str] = []

        def fake_agent_recover(prompt: str):
            calls_ok.append(prompt)
            text = bad_json if len(calls_ok) == 1 else valid_json
            return SimpleNamespace(message={"content": [{"text": f"```json\n{text}\n```"}]})

        output, returned_bundle = synthesize_recipe(
            db, ids["session_id"], settings, agent_factory=lambda _cfg: fake_agent_recover
        )
        assert len(calls_ok) == 2
        assert "220" in calls_ok[1]
        assert output.title == "Nani's Gajar Halwa"
        assert returned_bundle.session_id == ids["session_id"]

        # Case 2: both primary and repair invalid -> raises RecipeValidationError (never returns draft)
        calls_fail: list[str] = []

        def fake_agent_always_bad(prompt: str):
            calls_fail.append(prompt)
            return bad_json

        with pytest.raises(RecipeValidationError, match="temperature_text"):
            synthesize_recipe(
                db, ids["session_id"], settings, agent_factory=lambda _cfg: fake_agent_always_bad
            )
        assert len(calls_fail) == 2
    finally:
        db.close()
        engine.dispose()


def test_synthesize_recipe_empty_session_and_bedrock_configuration(tmp_path: Path) -> None:
    engine, SessionFactory = _make_isolated_db(tmp_path)
    db = SessionFactory()
    try:
        empty = Session(title="Empty Session")
        db.add(empty)
        db.commit()
        db.refresh(empty)

        called = False

        def never_called(_cfg):
            nonlocal called
            called = True
            return lambda _p: "{}"

        settings = Settings(bedrock_model_id="test.model", aws_region="us-west-2")
        with pytest.raises(NoUsableEvidenceError):
            synthesize_recipe(db, empty.id, settings, agent_factory=never_called)
        assert called is False

        # Missing BEDROCK_MODEL_ID raises RecipeAgentConfigurationError before any boto3 call
        no_model_settings = Settings(bedrock_model_id=None, aws_region="us-west-2")
        with pytest.raises(RecipeAgentConfigurationError, match="BEDROCK_MODEL_ID"):
            build_bedrock_model(no_model_settings)

        # Missing AWS credentials raises RecipeAgentConfigurationError
        mock_boto_sess = MagicMock()
        mock_boto_sess.get_credentials.return_value = None
        with patch("app.agents.recipe_agent.boto3.Session", return_value=mock_boto_sess):
            with pytest.raises(RecipeAgentConfigurationError, match="AWS credentials"):
                build_bedrock_model(settings)

        # Passing boto_session MUST NOT also pass region_name to BedrockModel
        captured_kwargs: dict = {}

        def fake_bedrock_model_cls(**kwargs):
            captured_kwargs.update(kwargs)
            return object()

        creds_session = MagicMock()
        build_bedrock_model(
            Settings(
                bedrock_model_id="example.nova-pro",
                aws_region="ap-south-1",
                synthesis_max_tokens=2048,
                bedrock_max_retries=3,
            ),
            boto_session=creds_session,
            bedrock_model_cls=fake_bedrock_model_cls,
        )
        assert captured_kwargs["boto_session"] is creds_session
        assert "region_name" not in captured_kwargs
        assert captured_kwargs["model_id"] == "example.nova-pro"
        assert captured_kwargs["max_tokens"] == 2048
        assert captured_kwargs["temperature"] == 0.0
        assert captured_kwargs["streaming"] is False
        assert captured_kwargs["boto_client_config"].read_timeout == 90
        assert captured_kwargs["boto_client_config"].connect_timeout == 10
        assert captured_kwargs["boto_client_config"].retries["max_attempts"] == 4
    finally:
        db.close()
        engine.dispose()


def test_audit_servings_provenance_and_free_text_numeric_grounding(tmp_path: Path) -> None:
    engine, SessionFactory = _make_isolated_db(tmp_path)
    db = SessionFactory()
    try:
        ids = _seed_rich_session(db)
        note_servings = UserNote(
            session_id=ids["session_id"],
            input_type="text",
            note_type="tip",
            source="user_typed",
            content="Serves 4 people generously.",
        )
        db.add(note_servings)
        db.commit()
        db.refresh(note_servings)

        bundle = load_session_evidence_bundle(db, ids["session_id"])

        # Servings with no source_refs rejected
        p_no_ref = _valid_payload(ids, bundle.summary.model_dump())
        p_no_ref["servings_text"] = "Serves 4"
        with pytest.raises(RecipeValidationError, match="servings_source_refs"):
            validate_recipe_draft_strict(json.dumps(p_no_ref), bundle)

        # Servings citing unrelated source rejected
        p_bad_ref = _valid_payload(ids, bundle.summary.model_dump())
        p_bad_ref["servings_text"] = "Serves 4"
        p_bad_ref["servings_source_refs"] = [
            {"source_type": "typed_note", "source_id": ids["typed_note"], "modality": "typed"}
        ]
        with pytest.raises(RecipeValidationError, match="serving count"):
            validate_recipe_draft_strict(json.dumps(p_bad_ref), bundle)

        # Servings citing valid supporting note accepted
        p_ok = _valid_payload(ids, bundle.summary.model_dump())
        p_ok["servings_text"] = "Serves 4"
        p_ok["servings_source_refs"] = [
            {"source_type": "typed_note", "source_id": note_servings.id, "modality": "typed"}
        ]
        validate_recipe_draft_strict(json.dumps(p_ok), bundle)

        # Unsupported number hidden in description rejected
        p_desc = _valid_payload(ids, bundle.summary.model_dump())
        p_desc["description"] = "A traditional halwa cooked in 45 minutes."
        with pytest.raises(RecipeValidationError, match="description"):
            validate_recipe_draft_strict(json.dumps(p_desc), bundle)

        # Unsupported temperature/duration hidden in instruction with null structured fields
        p_inst = _valid_payload(ids, bundle.summary.model_dump())
        p_inst["cooking_steps"][0]["duration_text"] = None
        p_inst["cooking_steps"][0]["temperature_text"] = None
        p_inst["cooking_steps"][0]["instruction"] = "Bake at 180°C for 25 minutes until golden."
        with pytest.raises(RecipeValidationError, match="instruction"):
            validate_recipe_draft_strict(json.dumps(p_inst), bundle)
    finally:
        db.close()
        engine.dispose()


def test_audit_ingredient_unit_association_estimates_and_kept_approx_bypass(
    tmp_path: Path,
) -> None:
    engine, SessionFactory = _make_isolated_db(tmp_path)
    db = SessionFactory()
    try:
        ids = _seed_rich_session(db)
        seg_mixed = TranscriptSegment(
            session_id=ids["session_id"],
            start_time=20.0,
            end_time=25.0,
            text="Add two spoons ghee, a little sugar.",
            confidence=0.95,
            source="original_media",
        )
        db.add(seg_mixed)
        db.commit()
        db.refresh(seg_mixed)

        bundle = load_session_evidence_bundle(db, ids["session_id"])

        # 1. "cook for 10 minutes" cannot justify "Sugar: 10 cups" (exact)
        p_unit = _valid_payload(ids, bundle.summary.model_dump())
        p_unit["ingredients"][2] = {
            "name": "Sugar",
            "quantity_text": "10 cups",
            "numeric_value": 10,
            "estimated_min": None,
            "estimated_max": None,
            "unit": "cups",
            "precision": "exact",
            "is_uncertain": False,
            "confidence": 0.9,
            "conflict_note": None,
            "source_refs": [
                {"source_type": "typed_note", "source_id": ids["typed_note"], "modality": "typed"}
            ],
        }
        with pytest.raises(RecipeValidationError, match="exact quantity"):
            validate_recipe_draft_strict(json.dumps(p_unit), bundle)

        # 2. "two spoons ghee, a little sugar" cannot justify "Sugar: 2 spoons" (exact)
        p_borrow = _valid_payload(ids, bundle.summary.model_dump())
        p_borrow["ingredients"][2] = {
            "name": "Sugar",
            "quantity_text": "2 spoons",
            "numeric_value": 2,
            "estimated_min": None,
            "estimated_max": None,
            "unit": "spoons",
            "precision": "exact",
            "is_uncertain": False,
            "confidence": 0.9,
            "conflict_note": None,
            "source_refs": [
                {
                    "source_type": "transcript_segment",
                    "source_id": seg_mixed.id,
                    "modality": "spoken",
                }
            ],
        }
        with pytest.raises(RecipeValidationError, match="exact quantity"):
            validate_recipe_draft_strict(json.dumps(p_borrow), bundle)

        # 3. Adding an unrelated second source cannot upgrade kept_approx to exact
        p_kept_bypass = _valid_payload(ids, bundle.summary.model_dump())
        p_kept_bypass["ingredients"][3] = {
            "name": "Cardamom",
            "quantity_text": "2 spoons",
            "numeric_value": 2,
            "estimated_min": None,
            "estimated_max": None,
            "unit": "spoons",
            "precision": "exact",
            "is_uncertain": False,
            "confidence": 0.9,
            "conflict_note": None,
            "source_refs": [
                {
                    "source_type": "clarification",
                    "source_id": ids["clar_kept"],
                    "modality": "user_confirmed",
                },
                {
                    "source_type": "transcript_segment",
                    "source_id": ids["seg_orig"],
                    "modality": "spoken",
                },
            ],
        }
        with pytest.raises(RecipeValidationError, match="kept_approx"):
            validate_recipe_draft_strict(json.dumps(p_kept_bypass), bundle)

        # 4. Unsupported estimated_min/estimated_max rejected
        p_est = _valid_payload(ids, bundle.summary.model_dump())
        p_est["ingredients"][1]["estimated_min"] = 7
        p_est["ingredients"][1]["estimated_max"] = 9
        p_est["ingredients"][1]["quantity_text"] = "7-9 tbsp"
        with pytest.raises(RecipeValidationError, match="estimated_min=7"):
            validate_recipe_draft_strict(json.dumps(p_est), bundle)

        # 5. Independent confirmed clarification CAN override kept_approx with exact value
        clar_confirm_cardamom = ClarificationItem(
            session_id=ids["session_id"],
            category="missing_quantity",
            field_reference="ingredients.cardamom",
            question="Confirm exact cardamom quantity",
            user_response="1/2 tsp cardamom",
            status="confirmed",
        )
        db.add(clar_confirm_cardamom)
        db.commit()
        db.refresh(clar_confirm_cardamom)

        bundle2 = load_session_evidence_bundle(db, ids["session_id"])
        p_override = _valid_payload(ids, bundle2.summary.model_dump())
        p_override["ingredients"][3] = {
            "name": "Cardamom",
            "quantity_text": "1/2 tsp",
            "numeric_value": 0.5,
            "estimated_min": None,
            "estimated_max": None,
            "unit": "tsp",
            "precision": "exact",
            "is_uncertain": False,
            "confidence": 1.0,
            "conflict_note": None,
            "source_refs": [
                {
                    "source_type": "clarification",
                    "source_id": clar_confirm_cardamom.id,
                    "modality": "user_confirmed",
                }
            ],
        }
        out = validate_recipe_draft_strict(json.dumps(p_override), bundle2)
        assert out.ingredients[3].numeric_value == 0.5
    finally:
        db.close()
        engine.dispose()


def test_audit_frames_only_job_does_not_hide_full_analysis_and_null_completed_at(
    tmp_path: Path,
) -> None:
    engine, SessionFactory = _make_isolated_db(tmp_path)
    db = SessionFactory()
    try:
        ids = _seed_rich_session(db)
        media = db.query(MediaAsset).filter(MediaAsset.session_id == ids["session_id"]).first()
        assert media is not None

        # Newer completed frames_only job with zero observations must NOT mask full_analysis
        frames_only_job = VideoAnalysisJob(
            session_id=ids["session_id"],
            media_asset_id=media.id,
            status="completed",
            mode="frames_only",
            completed_at=datetime(2026, 2, 1, 12, 0, tzinfo=timezone.utc),
        )
        # Completed full_analysis job with completed_at=NULL must sort AFTER dated completed job
        null_completed_full_job = VideoAnalysisJob(
            session_id=ids["session_id"],
            media_asset_id=media.id,
            status="completed",
            mode="full_analysis",
            created_at=datetime(2026, 3, 1, 12, 0, tzinfo=timezone.utc),
            completed_at=None,
        )
        db.add_all([frames_only_job, null_completed_full_job])
        db.flush()

        null_frame = VideoFrame(
            session_id=ids["session_id"],
            media_asset_id=media.id,
            analysis_job_id=null_completed_full_job.id,
            frame_index=0,
            timestamp=5.0,
            timestamp_source="decoder_reported",
            timestamp_is_estimated=False,
            processing_status="completed",
        )
        db.add(null_frame)
        db.flush()
        db.add(
            VisualObservation(
                session_id=ids["session_id"],
                frame_id=null_frame.id,
                media_asset_id=media.id,
                analysis_job_id=null_completed_full_job.id,
                category="thickening",
                observation_type="should_not_win",
                description="Observation from job with NULL completed_at.",
                confidence=0.5,
                evidence_timestamp=5.0,
                evidence_timestamp_source="decoder_reported",
            )
        )
        db.commit()

        bundle = load_session_evidence_bundle(db, ids["session_id"])
        assert bundle.summary.visual_observation_count == 1
        assert bundle.visual_observations[0]["source_id"] == ids["obs"]
    finally:
        db.close()
        engine.dispose()


def test_audit_null_estimated_timestamp_and_pending_clarification_on_all_items(
    tmp_path: Path,
) -> None:
    engine, SessionFactory = _make_isolated_db(tmp_path)
    db = SessionFactory()
    try:
        ids = _seed_rich_session(db)
        bundle = load_session_evidence_bundle(db, ids["session_id"])

        # timestamp_is_estimated=None must be rejected when citing estimated observation
        p_null_ts = _valid_payload(ids, bundle.summary.model_dump())
        p_null_ts["cooking_steps"][0]["timestamp_is_estimated"] = None
        with pytest.raises(RecipeValidationError, match="timestamp_is_estimated"):
            validate_recipe_draft_strict(json.dumps(p_null_ts), bundle)

        p_null_cue_ts = _valid_payload(ids, bundle.summary.model_dump())
        p_null_cue_ts["cooking_cues"][1]["timestamp_is_estimated"] = None
        with pytest.raises(RecipeValidationError, match="timestamp_is_estimated"):
            validate_recipe_draft_strict(json.dumps(p_null_cue_ts), bundle)

        # Pending clarification on preparation_steps (is_uncertain=False) rejected
        p_prep = _valid_payload(ids, bundle.summary.model_dump())
        p_prep["preparation_steps"] = [
            {
                "step_number": 1,
                "instruction": "Grate the carrots.",
                "duration_text": None,
                "temperature_text": None,
                "timestamp_start": None,
                "timestamp_is_estimated": None,
                "is_uncertain": False,
                "confidence": 0.7,
                "source_refs": [
                    {
                        "source_type": "clarification",
                        "source_id": ids["clar_pending"],
                        "modality": "user_confirmed",
                    }
                ],
            }
        ]
        with pytest.raises(RecipeValidationError, match="pending clarification"):
            validate_recipe_draft_strict(json.dumps(p_prep), bundle)

        # Pending clarification on cooking_steps (is_uncertain=False) rejected
        p_cook = _valid_payload(ids, bundle.summary.model_dump())
        p_cook["cooking_steps"][0]["source_refs"].append(
            {
                "source_type": "clarification",
                "source_id": ids["clar_pending"],
                "modality": "user_confirmed",
            }
        )
        with pytest.raises(RecipeValidationError, match="pending clarification"):
            validate_recipe_draft_strict(json.dumps(p_cook), bundle)

        # Pending clarification on cooking_cues rejected
        p_cue = _valid_payload(ids, bundle.summary.model_dump())
        p_cue["cooking_cues"][0]["source_refs"].append(
            {
                "source_type": "clarification",
                "source_id": ids["clar_pending"],
                "modality": "user_confirmed",
            }
        )
        with pytest.raises(RecipeValidationError, match="pending clarification"):
            validate_recipe_draft_strict(json.dumps(p_cue), bundle)
    finally:
        db.close()
        engine.dispose()


def test_audit_repair_uses_fresh_agent_without_history_duplication_and_sanitizes_errors(
    tmp_path: Path,
) -> None:
    engine, SessionFactory = _make_isolated_db(tmp_path)
    db = SessionFactory()
    try:
        ids = _seed_rich_session(db)
        bundle = load_session_evidence_bundle(db, ids["session_id"])
        valid_json = json.dumps(_valid_payload(ids, bundle.summary.model_dump()))
        bad_payload = _valid_payload(ids, bundle.summary.model_dump())
        bad_payload["cooking_steps"][0]["temperature_text"] = "220°C"
        bad_json = json.dumps(bad_payload)

        created_agents: list[list[str]] = []

        def fresh_agent_factory(_cfg):
            history: list[str] = []
            created_agents.append(history)

            def invoke(prompt: str):
                history.append(prompt)
                return bad_json if len(created_agents) == 1 else valid_json

            return invoke

        settings = Settings(bedrock_model_id="test.model", aws_region="us-west-2")
        out, _ = synthesize_recipe(db, ids["session_id"], settings, agent_factory=fresh_agent_factory)
        assert out.title == "Nani's Gajar Halwa"
        # Two separate fresh Agent instances, each holding exactly 1 prompt (no history duplication)
        assert len(created_agents) == 2
        assert len(created_agents[0]) == 1
        assert len(created_agents[1]) == 1

        # Unexpected exception details must NOT leak raw internal message
        def crashing_factory(_cfg):
            def invoke(_prompt: str):
                raise RuntimeError("INTERNAL_SECRET_DSN=postgres://admin:pw@host/db")

            return invoke

        with pytest.raises(RecipeAgentInvocationError) as exc_info:
            synthesize_recipe(db, ids["session_id"], settings, agent_factory=crashing_factory)
        assert "INTERNAL_SECRET_DSN" not in str(exc_info.value)
        assert "RuntimeError" in str(exc_info.value)

        # create_recipe_agent constructs real Strands Agent with tools=[] and null_callback_handler
        from strands.handlers.callback_handler import null_callback_handler

        with patch("app.agents.recipe_agent.build_bedrock_model", return_value=MagicMock()):
            real_agent = create_recipe_agent(settings)
            assert real_agent.callback_handler is null_callback_handler
            assert list(real_agent.tool_names) == []
    finally:
        db.close()
        engine.dispose()


def test_audit_sensory_regex_schema_consistency_nan_and_fractions(tmp_path: Path) -> None:
    engine, SessionFactory = _make_isolated_db(tmp_path)
    db = SessionFactory()
    try:
        ids = _seed_rich_session(db)
        bundle = load_session_evidence_bundle(db, ids["session_id"])

        # Expanded sensory terms rejected on visual modality
        for phrase in ("Sweet flavor develops", "Starts sizzling loudly", "Strong mahak rises"):
            p = _valid_payload(ids, bundle.summary.model_dump())
            p["cooking_cues"][1]["cue"] = phrase
            with pytest.raises(RecipeValidationError, match="sensory cue"):
                validate_recipe_draft_strict(json.dumps(p), bundle)

        # Ordinary visual cue accepted
        p_vis = _valid_payload(ids, bundle.summary.model_dump())
        p_vis["cooking_cues"][1]["cue"] = "Mixture turns golden brown and thickened."
        validate_recipe_draft_strict(json.dumps(p_vis), bundle)

        # Contradictory cue_type='visual' with modality='spoken' rejected
        p_contra = _valid_payload(ids, bundle.summary.model_dump())
        p_contra["cooking_cues"][1]["modality"] = "spoken"
        with pytest.raises(RecipeValidationError, match="Contradictory"):
            validate_recipe_draft_strict(json.dumps(p_contra), bundle)

        # precision='exact' with estimated bounds rejected
        p_exact_bounds = _valid_payload(ids, bundle.summary.model_dump())
        p_exact_bounds["ingredients"][0]["estimated_min"] = 450
        p_exact_bounds["ingredients"][0]["estimated_max"] = 550
        with pytest.raises(RecipeValidationError, match="estimated_min/estimated_max"):
            validate_recipe_draft_strict(json.dumps(p_exact_bounds), bundle)

        # Empty recipe rejected
        p_empty = _valid_payload(ids, bundle.summary.model_dump())
        p_empty["ingredients"] = []
        p_empty["preparation_steps"] = []
        p_empty["cooking_steps"] = []
        with pytest.raises(RecipeValidationError, match="at least one ingredient"):
            validate_recipe_draft_strict(json.dumps(p_empty), bundle)

        # status='draft' rejected when uncertainties or uncertain ingredients exist
        p_draft = _valid_payload(ids, bundle.summary.model_dump())
        p_draft["status"] = "draft"
        with pytest.raises(RecipeValidationError, match="needs_clarification"):
            validate_recipe_draft_strict(json.dumps(p_draft), bundle)

        # Non-standard JSON NaN / Infinity rejected at parse time
        raw_nan = json.dumps(_valid_payload(ids, bundle.summary.model_dump())).replace(
            '"confidence": 1.0', '"confidence": NaN'
        )
        with pytest.raises(RecipeValidationError, match="NaN"):
            validate_recipe_draft_strict(raw_nan, bundle)

        # Fraction handling: "1/2 cup" matches 0.5, NOT 1 or 2
        frac_note = UserNote(
            session_id=ids["session_id"],
            input_type="text",
            note_type="tip",
            source="user_typed",
            content="Add 1/2 cup jaggery.",
        )
        db.add(frac_note)
        db.commit()
        db.refresh(frac_note)
        bundle_f = load_session_evidence_bundle(db, ids["session_id"])

        p_frac_ok = _valid_payload(ids, bundle_f.summary.model_dump())
        p_frac_ok["ingredients"].append(
            {
                "name": "Jaggery",
                "quantity_text": "1/2 cup",
                "numeric_value": 0.5,
                "estimated_min": None,
                "estimated_max": None,
                "unit": "cup",
                "precision": "exact",
                "is_uncertain": False,
                "confidence": 0.9,
                "conflict_note": None,
                "source_refs": [
                    {"source_type": "typed_note", "source_id": frac_note.id, "modality": "typed"}
                ],
            }
        )
        validate_recipe_draft_strict(json.dumps(p_frac_ok), bundle_f)

        p_frac_bad = copy.deepcopy(p_frac_ok)
        p_frac_bad["ingredients"][-1]["numeric_value"] = 2
        p_frac_bad["ingredients"][-1]["quantity_text"] = "2 cups"
        with pytest.raises(RecipeValidationError, match="exact quantity"):
            validate_recipe_draft_strict(json.dumps(p_frac_bad), bundle_f)
    finally:
        db.close()
        engine.dispose()


def test_audit_typed_notes_only_and_missing_session(tmp_path: Path) -> None:
    engine, SessionFactory = _make_isolated_db(tmp_path)
    db = SessionFactory()
    try:
        with pytest.raises(ValueError, match="not found"):
            load_session_evidence_bundle(db, "00000000-0000-0000-0000-000000000000")

        sess = Session(title="Notes Only Khichdi")
        db.add(sess)
        db.flush()
        note = UserNote(
            session_id=sess.id,
            input_type="text",
            note_type="tip",
            source="user_typed",
            content="Add 1 cup rice and cook until soft.",
        )
        db.add(note)
        db.commit()

        bundle = load_session_evidence_bundle(db, sess.id)
        assert bundle.has_usable_evidence is True
        assert bundle.summary.partial_sources_used is True
        assert bundle.summary.typed_note_count == 1
        assert bundle.summary.original_transcript_count == 0
        assert bundle.summary.visual_observation_count == 0
    finally:
        db.close()
        engine.dispose()


def test_fix1_duration_ranges_not_misclassified_as_servings(tmp_path: Path) -> None:
    from app.agents.tools import _extract_numeric_claims

    # Case A: hyphenated range after generic "for"
    claims_a = _extract_numeric_claims("Cook for 20-25 minutes on low flame.")
    assert [(c.value, c.unit) for c in claims_a] == [(20.0, "min"), (25.0, "min")]

    # Case B: "to" range
    claims_b = _extract_numeric_claims("Simmer 10 to 15 minutes.")
    assert [(c.value, c.unit) for c in claims_b] == [(10.0, "min"), (15.0, "min")]

    # Genuine serving ranges still work
    claims_s = _extract_numeric_claims("Serves 4-6")
    assert [(c.value, c.unit) for c in claims_s] == [(4.0, "serving"), (6.0, "serving")]
    claims_y = _extract_numeric_claims("Yields 6 servings")
    assert [(c.value, c.unit) for c in claims_y] == [(6.0, "serving")]

    # End-to-end validator check: "Cook for 20-25 minutes" rejects servings=20, accepts 20 minutes
    engine, SessionFactory = _make_isolated_db(tmp_path)
    db = SessionFactory()
    try:
        sess = Session(title="Range Test")
        db.add(sess)
        db.flush()
        note = UserNote(
            session_id=sess.id,
            input_type="text",
            note_type="tip",
            source="user_typed",
            content="Cook for 20-25 minutes on low flame.",
        )
        db.add(note)
        db.commit()
        db.refresh(note)

        bundle = load_session_evidence_bundle(db, sess.id)
        base = {
            "title": "Range Test",
            "description": None,
            "servings_text": None,
            "servings_source_refs": [],
            "status": "draft",
            "ingredients": [],
            "preparation_steps": [],
            "cooking_steps": [
                {
                    "step_number": 1,
                    "instruction": "Cook for 20 minutes on low flame.",
                    "duration_text": "20 minutes",
                    "temperature_text": "low flame",
                    "timestamp_start": None,
                    "timestamp_is_estimated": None,
                    "is_uncertain": False,
                    "confidence": 0.9,
                    "source_refs": [
                        {"source_type": "typed_note", "source_id": note.id, "modality": "typed"}
                    ],
                }
            ],
            "cooking_cues": [],
            "uncertainties": [],
            "proposed_clarifications": [],
            "source_summary": bundle.summary.model_dump(),
        }
        # 20 minutes from "20-25 minutes" MUST be accepted (no false reject)
        validate_recipe_draft_strict(json.dumps(base), bundle)

        # servings_text="Serves 20" MUST be rejected (no false accept)
        bad_servings = copy.deepcopy(base)
        bad_servings["servings_text"] = "Serves 20"
        bad_servings["servings_source_refs"] = [
            {"source_type": "typed_note", "source_id": note.id, "modality": "typed"}
        ]
        with pytest.raises(RecipeValidationError, match="serving count"):
            validate_recipe_draft_strict(json.dumps(bad_servings), bundle)
    finally:
        db.close()
        engine.dispose()


def test_fix2_clause_splitting_with_plus_and_colon_prevents_borrowing() -> None:
    from app.agents.tools import SourceRecord, _record_supports_numeric_claim, _split_clauses

    # Word boundaries preserved (within/without/surplus not split)
    assert _split_clauses("Cook within 10 minutes without salt") == [
        "Cook within 10 minutes without salt"
    ]

    # 1. "with" separates two ingredient claims
    rec_with = SourceRecord(
        "transcript_segment", "t1", "spoken", "Add 2 tbsp ghee with 1 tsp cumin seeds"
    )
    assert _record_supports_numeric_claim(rec_with, 2.0, "tbsp", ingredient_name="Ghee") is True
    assert _record_supports_numeric_claim(rec_with, 1.0, "tsp", ingredient_name="Cumin") is True
    assert _record_supports_numeric_claim(rec_with, 2.0, "tbsp", ingredient_name="Cumin") is False

    # 2. "plus" separates two ingredient claims
    rec_plus = SourceRecord(
        "transcript_segment", "t2", "spoken", "Add 2 tbsp ghee plus 1 tsp cumin seeds"
    )
    assert _record_supports_numeric_claim(rec_plus, 2.0, "tbsp", ingredient_name="Ghee") is True
    assert _record_supports_numeric_claim(rec_plus, 1.0, "tsp", ingredient_name="Cumin") is True
    assert _record_supports_numeric_claim(rec_plus, 2.0, "tbsp", ingredient_name="Cumin") is False

    # 3. Colon-separated descriptions (both pure "Entity: qty" and multi-claim colon)
    rec_colon_pairs = SourceRecord("typed_note", "n1", "typed", "Ghee: 2 tbsp; Cumin: 1 tsp")
    assert _record_supports_numeric_claim(rec_colon_pairs, 2.0, "tbsp", ingredient_name="Ghee") is True
    assert _record_supports_numeric_claim(rec_colon_pairs, 1.0, "tsp", ingredient_name="Cumin") is True
    assert _record_supports_numeric_claim(rec_colon_pairs, 2.0, "tbsp", ingredient_name="Cumin") is False

    rec_colon_split = SourceRecord("typed_note", "n2", "typed", "Add 2 tbsp ghee: 1 tsp cumin seeds")
    assert _record_supports_numeric_claim(rec_colon_split, 2.0, "tbsp", ingredient_name="Ghee") is True
    assert _record_supports_numeric_claim(rec_colon_split, 1.0, "tsp", ingredient_name="Cumin") is True
    assert _record_supports_numeric_claim(rec_colon_split, 2.0, "tbsp", ingredient_name="Cumin") is False

    # 4. Mismatched unit stays rejected
    assert _record_supports_numeric_claim(rec_with, 1.0, "tbsp", ingredient_name="Cumin") is False


def test_fix3_schema_and_validator_status_parity_for_pending_clarifications(
    tmp_path: Path,
) -> None:
    from pydantic import ValidationError
    from app.schemas.recipe import RecipeSynthesisOutput

    engine, SessionFactory = _make_isolated_db(tmp_path)
    db = SessionFactory()
    try:
        sess = Session(title="Parity Test")
        db.add(sess)
        db.flush()
        note = UserNote(
            session_id=sess.id,
            input_type="text",
            note_type="tip",
            source="user_typed",
            content="Add 1 cup rice.",
        )
        clar = ClarificationItem(
            session_id=sess.id,
            category="missing_quantity",
            field_reference="ingredients.water",
            question="How much water?",
            status="pending",
        )
        db.add_all([note, clar])
        db.commit()
        db.refresh(note)

        bundle = load_session_evidence_bundle(db, sess.id)
        assert bundle.summary.pending_clarification_count == 1

        payload = {
            "title": "Parity Test",
            "description": None,
            "servings_text": None,
            "servings_source_refs": [],
            "status": "draft",
            "ingredients": [
                {
                    "name": "Rice",
                    "quantity_text": "1 cup",
                    "numeric_value": 1,
                    "estimated_min": None,
                    "estimated_max": None,
                    "unit": "cup",
                    "precision": "exact",
                    "is_uncertain": False,
                    "confidence": 1.0,
                    "conflict_note": None,
                    "source_refs": [
                        {"source_type": "typed_note", "source_id": note.id, "modality": "typed"}
                    ],
                }
            ],
            "preparation_steps": [],
            "cooking_steps": [],
            "cooking_cues": [],
            "uncertainties": [],
            "proposed_clarifications": [],
            "source_summary": bundle.summary.model_dump(),
        }

        # 1. Both Pydantic schema AND deterministic validator reject status="draft"
        with pytest.raises(ValidationError, match="needs_clarification"):
            RecipeSynthesisOutput.model_validate(payload)
        with pytest.raises(RecipeValidationError, match="needs_clarification"):
            validate_recipe_draft_strict(json.dumps(payload), bundle)

        # 2. Both accept status="needs_clarification"
        payload["status"] = "needs_clarification"
        schema_out = RecipeSynthesisOutput.model_validate(payload)
        val_out = validate_recipe_draft_strict(json.dumps(payload), bundle)
        assert schema_out.status == "needs_clarification"
        assert val_out.status == "needs_clarification"
    finally:
        db.close()
        engine.dispose()
