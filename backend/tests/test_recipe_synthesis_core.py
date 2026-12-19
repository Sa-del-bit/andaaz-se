from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

from alembic import command
from alembic.config import Config
from pydantic import ValidationError
import pytest
from sqlalchemy import create_engine, event, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session as ORMSession, sessionmaker

import app.models  # noqa: F401
from app.core.config import Settings, get_settings
from app.core.database import Base
from app.models import ClarificationItem, Recipe, RecipeSynthesisJob, Session, UserNote
from app.pipeline.recipe_coordinator import recover_stale_synthesis_jobs, run_synthesis_job
from app.repositories import recipe_repository as recipe_repo
from app.repositories.recipe_repository import (
    InvalidClarificationTransitionError,
    InvalidSynthesisTransitionError,
)
from app.schemas.recipe import ProposedClarification, SourceRef
from app.schemas.synthesis import (
    ClarificationRespondRequest,
    RecipeDetailResponse,
    RecipeSynthesisJobResponse,
)


def _make_isolated_db(tmp_path: Path):
    db_file = tmp_path / "phase5c1.db"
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


def _seed_session_with_note(db: ORMSession, *, title: str = "Dal Tadka") -> tuple[str, str]:
    sess = Session(title=title)
    db.add(sess)
    db.flush()
    note = UserNote(
        session_id=sess.id,
        input_type="text",
        note_type="tip",
        source="user_typed",
        content="Serves 4 people. Add 1 cup toor dal and cook until soft.",
    )
    db.add(note)
    db.commit()
    return sess.id, note.id


def _build_valid_recipe_json(note_id: str, summary_dict: dict, *, proposed=None, status="needs_clarification", uncertainties=None):
    return json.dumps(
        {
            "title": "Mom's Dal Tadka",
            "description": "Comforting yellow lentils.",
            "servings_text": "Serves 4",
            "servings_source_refs": [
                {"source_type": "typed_note", "source_id": note_id, "modality": "typed"}
            ],
            "status": status,
            "ingredients": [
                {
                    "name": "Toor dal",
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
                }
            ],
            "preparation_steps": [],
            "cooking_steps": [
                {
                    "step_number": 1,
                    "instruction": "Cook toor dal until soft.",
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
            "uncertainties": uncertainties if uncertainties is not None else [],
            "proposed_clarifications": proposed if proposed is not None else [],
            "source_summary": summary_dict,
        }
    )


def test_migration_0005_upgrade_preserves_data_and_downgrades_cleanly(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db_file = tmp_path / "phase5c1_mig.db"
    db_url = f"sqlite:///{db_file.as_posix()}"
    backend_dir = Path(__file__).resolve().parent.parent

    cfg = Config(str(backend_dir / "alembic.ini"))
    cfg.set_main_option("script_location", str(backend_dir / "alembic"))

    monkeypatch.setenv("DATABASE_URL", db_url)
    get_settings.cache_clear()
    try:
        command.upgrade(cfg, "0004_phase5_recipe_synthesis")
        eng = create_engine(db_url, future=True)
        try:
            with eng.begin() as conn:
                conn.execute(
                    text(
                        "INSERT INTO sessions (id, title, status, created_at, updated_at) "
                        "VALUES ('s-1', 'Kheer', 'created', CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"
                    )
                )
                conn.execute(
                    text(
                        "INSERT INTO recipes "
                        "(id, session_id, title, status, version, ingredients, preparation_steps, "
                        "cooking_steps, cooking_cues, uncertainties, created_at, updated_at) "
                        "VALUES ('r-1', 's-1', 'Classic Kheer', 'draft', 1, '[]', '[]', '[]', "
                        "'[]', '[]', CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"
                    )
                )
        finally:
            eng.dispose()

        command.upgrade(cfg, "0005_phase5c_recipe_servings")
        eng = create_engine(db_url, future=True)
        try:
            with eng.connect() as conn:
                row = conn.execute(
                    text(
                        "SELECT title, servings_text, servings_source_refs "
                        "FROM recipes WHERE id='r-1'"
                    )
                ).one()
                assert row == ("Classic Kheer", None, None)
        finally:
            eng.dispose()

        command.downgrade(cfg, "0004_phase5_recipe_synthesis")
        eng = create_engine(db_url, future=True)
        try:
            with eng.connect() as conn:
                assert conn.execute(text("SELECT COUNT(*) FROM recipes")).scalar_one() == 1
        finally:
            eng.dispose()

        command.upgrade(cfg, "head")
    finally:
        monkeypatch.delenv("DATABASE_URL", raising=False)
        get_settings.cache_clear()


def test_job_transitions_and_clarification_response_schemas(tmp_path: Path) -> None:
    engine, SessionFactory = _make_isolated_db(tmp_path)
    db = SessionFactory()
    try:
        sess_id, _ = _seed_session_with_note(db)
        job = recipe_repo.create_synthesis_job(db, session_id=sess_id, model_id="test.model")
        assert job.status == "queued"
        assert recipe_repo.get_active_synthesis_job_for_session(db, sess_id).id == job.id

        # Illegal queued -> completed transition rejected
        with pytest.raises(InvalidSynthesisTransitionError):
            recipe_repo.transition_synthesis_job_status(db, job, "completed")

        recipe_repo.transition_synthesis_job_status(db, job, "running")
        recipe_repo.transition_synthesis_job_status(db, job, "completed")
        assert job.completed_at is not None
        assert recipe_repo.get_active_synthesis_job_for_session(db, sess_id) is None

        # Terminal completed -> running rejected
        with pytest.raises(InvalidSynthesisTransitionError):
            recipe_repo.transition_synthesis_job_status(db, job, "running")

        job_resp = RecipeSynthesisJobResponse.model_validate(job)
        assert job_resp.status == "completed"

        # Clarification response schema validation
        with pytest.raises(ValidationError):
            ClarificationRespondRequest(status="confirmed", user_response="   ")
        req_ok = ClarificationRespondRequest(status="kept_approx", user_response=None)
        assert req_ok.status == "kept_approx"

        clar = ClarificationItem(
            session_id=sess_id,
            category="missing_quantity",
            field_reference="ingredients.ghee",
            question="How much ghee?",
            status="pending",
        )
        db.add(clar)
        db.commit()
        with pytest.raises(InvalidClarificationTransitionError):
            recipe_repo.update_clarification_response(
                db, clar, new_status="confirmed", user_response=""
            )
    finally:
        db.close()
        engine.dispose()


def test_successful_synthesis_servings_roundtrip_and_version_increment(tmp_path: Path) -> None:
    engine, SessionFactory = _make_isolated_db(tmp_path)
    db = SessionFactory()
    settings = Settings(bedrock_model_id="test.model", aws_region="us-west-2")
    try:
        sess_id, note_id = _seed_session_with_note(db)

        from app.agents.tools import load_session_evidence_bundle

        # Run 1 -> version 1 with servings + 1 new pending clarification
        bundle1 = load_session_evidence_bundle(db, sess_id)
        job1 = recipe_repo.create_synthesis_job(db, session_id=sess_id, model_id="test.model")
        payload1 = _build_valid_recipe_json(
            note_id,
            bundle1.summary.model_dump(),
            status="needs_clarification",
            proposed=[
                {
                    "category": "missing_quantity",
                    "field_reference": "ingredients.ghee",
                    "question": "How much ghee should be used?",
                    "suggested_value": None,
                    "source_refs": [
                        {"source_type": "typed_note", "source_id": note_id, "modality": "typed"}
                    ],
                }
            ],
        )
        run_synthesis_job(
            job1.id,
            settings=settings,
            session_factory=SessionFactory,
            agent_factory=lambda _cfg: (lambda _p: payload1),
        )

        db.expire_all()
        job1_ref = recipe_repo.get_synthesis_job(db, job1.id)
        assert job1_ref.status == "completed"
        assert job1_ref.completed_at is not None

        r1 = recipe_repo.get_latest_recipe_for_session(db, sess_id)
        assert r1 is not None
        assert r1.version == 1
        assert r1.servings_text == "Serves 4"
        assert r1.servings_source_refs == [
            {
                "source_type": "typed_note",
                "source_id": note_id,
                "modality": "typed",
                "label": None,
            }
        ]
        assert r1.status == "needs_clarification"
        detail = RecipeDetailResponse.model_validate(r1)
        assert detail.servings_text == "Serves 4"

        sess_ref = db.get(Session, sess_id)
        assert sess_ref.status == "awaiting_clarification"

        clars = recipe_repo.list_clarifications_ordered(db, sess_id)
        assert len(clars) == 1
        assert clars[0].status == "pending"

        # Run 2 -> version 2 (servings preserved, duplicate clarification NOT added)
        bundle2 = load_session_evidence_bundle(db, sess_id)
        job2 = recipe_repo.create_synthesis_job(db, session_id=sess_id, model_id="test.model")
        payload2 = _build_valid_recipe_json(
            note_id,
            bundle2.summary.model_dump(),
            status="needs_clarification",
            proposed=[
                {
                    "category": "missing_quantity",
                    "field_reference": "ingredients.ghee",
                    "question": "How much ghee should be used?",
                    "suggested_value": None,
                    "source_refs": [],
                }
            ],
        )
        run_synthesis_job(
            job2.id,
            settings=settings,
            session_factory=SessionFactory,
            agent_factory=lambda _cfg: (lambda _p: payload2),
        )

        db.expire_all()
        recipes = recipe_repo.list_recipes_by_session(db, sess_id)
        assert [r.version for r in recipes] == [2, 1]
        assert len(recipe_repo.list_clarifications_ordered(db, sess_id)) == 1
    finally:
        db.close()
        engine.dispose()


def test_clarification_deduplication_across_all_four_statuses(tmp_path: Path) -> None:
    engine, SessionFactory = _make_isolated_db(tmp_path)
    db = SessionFactory()
    try:
        sess_id, note_id = _seed_session_with_note(db)
        job = recipe_repo.create_synthesis_job(db, session_id=sess_id, model_id="test.model")

        # Seed one existing record for each of the 4 statuses
        existing_specs = [
            ("confirmed", "missing_quantity", "ingredients.salt", "How much salt?", "1 tsp"),
            ("kept_approx", "uncertain_estimate", "ingredients.sugar", "How much sugar?", "approx"),
            ("dismissed", "other", "ingredients.raisins", "Add raisins?", "No"),
            ("pending", "timing", "steps.cook", "How long to cook?", None),
        ]
        for st, cat, ref, q, resp in existing_specs:
            db.add(
                ClarificationItem(
                    session_id=sess_id,
                    category=cat,
                    field_reference=ref,
                    question=q,
                    user_response=resp,
                    status=st,
                )
            )
        db.commit()

        proposed = [
            # Duplicate by (category, field_reference) against each status
            ProposedClarification(
                category="missing_quantity",
                field_reference="ingredients.salt",
                question="Exact salt amount?",
            ),
            ProposedClarification(
                category="uncertain_estimate",
                field_reference="ingredients.sugar",
                question="Sugar estimate?",
            ),
            ProposedClarification(
                category="other",
                field_reference="ingredients.raisins",
                question="Should raisins be included?",
            ),
            # Duplicate by normalized question
            ProposedClarification(
                category="other",
                field_reference="other.field",
                question="  how long to cook?!  ",
            ),
            # Genuinely new item + duplicate inside same batch
            ProposedClarification(
                category="missing_quantity",
                field_reference="ingredients.water",
                question="How much water?",
                source_refs=[
                    SourceRef(source_type="typed_note", source_id=note_id, modality="typed")
                ],
            ),
            ProposedClarification(
                category="missing_quantity",
                field_reference="ingredients.water",
                question="Water quantity?",
            ),
        ]

        new_rows = recipe_repo.build_deduplicated_clarifications(
            db, session_id=sess_id, synthesis_job_id=job.id, proposed=proposed
        )
        assert len(new_rows) == 1
        assert new_rows[0].field_reference == "ingredients.water"
        assert new_rows[0].status == "pending"

        # Existing records remain completely unchanged
        all_existing = recipe_repo.list_clarifications_ordered(db, sess_id)
        assert len(all_existing) == 4
        by_status = {c.status: c.user_response for c in all_existing}
        assert by_status == {
            "confirmed": "1 tsp",
            "kept_approx": "approx",
            "dismissed": "No",
            "pending": None,
        }
    finally:
        db.close()
        engine.dispose()


def test_failed_agent_sanitized_and_persistence_rollback(tmp_path: Path) -> None:
    engine, SessionFactory = _make_isolated_db(tmp_path)
    db = SessionFactory()
    settings = Settings(bedrock_model_id="test.model", aws_region="us-west-2")
    try:
        sess_id, note_id = _seed_session_with_note(db)

        # Case 1: Agent crashes with internal secret -> sanitized & no recipe persisted
        job_err = recipe_repo.create_synthesis_job(db, session_id=sess_id, model_id="test.model")

        def crash_agent(_cfg):
            def invoke(_p):
                raise RuntimeError("SECRET_TOKEN=should_never_persist")

            return invoke

        run_synthesis_job(
            job_err.id,
            settings=settings,
            session_factory=SessionFactory,
            agent_factory=crash_agent,
        )
        db.expire_all()
        failed_job = recipe_repo.get_synthesis_job(db, job_err.id)
        assert failed_job.status == "failed"
        assert "SECRET_TOKEN" not in (failed_job.error_message or "")
        assert recipe_repo.list_recipes_by_session(db, sess_id) == []

        # Case 2: Persistence failure rolls back recipe + clarifications & marks job failed
        from app.agents.tools import load_session_evidence_bundle

        bundle = load_session_evidence_bundle(db, sess_id)
        job_db_err = recipe_repo.create_synthesis_job(db, session_id=sess_id, model_id="test.model")
        valid_json = _build_valid_recipe_json(
            note_id,
            bundle.summary.model_dump(),
            status="needs_clarification",
            proposed=[
                {
                    "category": "missing_quantity",
                    "field_reference": "ingredients.water",
                    "question": "How much water?",
                    "suggested_value": None,
                    "source_refs": [],
                }
            ],
        )

        with patch(
            "app.pipeline.recipe_coordinator.recipe_repo.allocate_next_recipe_version",
            side_effect=OperationalError("stmt", {}, Exception("db write error")),
        ):
            run_synthesis_job(
                job_db_err.id,
                settings=settings,
                session_factory=SessionFactory,
                agent_factory=lambda _cfg: (lambda _p: valid_json),
            )

        db.expire_all()
        failed_db_job = recipe_repo.get_synthesis_job(db, job_db_err.id)
        assert failed_db_job.status == "failed"
        assert "database error" in (failed_db_job.error_message or "").lower()
        assert recipe_repo.list_recipes_by_session(db, sess_id) == []
        assert recipe_repo.list_clarifications_ordered(db, sess_id) == []
    finally:
        db.close()
        engine.dispose()


def test_stale_worker_cannot_overwrite_recovered_job_and_startup_recovery(
    tmp_path: Path,
) -> None:
    engine, SessionFactory = _make_isolated_db(tmp_path)
    db = SessionFactory()
    settings = Settings(bedrock_model_id="test.model", aws_region="us-west-2")
    try:
        sess_id, note_id = _seed_session_with_note(db)
        from app.agents.tools import load_session_evidence_bundle

        # Startup recovery marks both queued and running jobs as failed
        j_queued = recipe_repo.create_synthesis_job(db, session_id=sess_id, model_id="test.model")
        j_running = recipe_repo.create_synthesis_job(db, session_id=sess_id, model_id="test.model")
        recipe_repo.transition_synthesis_job_status(db, j_running, "running")
        recovered = recover_stale_synthesis_jobs(SessionFactory)
        assert recovered == 2
        db.expire_all()
        assert recipe_repo.get_synthesis_job(db, j_queued.id).status == "failed"
        assert recipe_repo.get_synthesis_job(db, j_running.id).status == "failed"

        # Stale worker: job is marked failed externally while agent is running
        job_stale = recipe_repo.create_synthesis_job(db, session_id=sess_id, model_id="test.model")
        bundle = load_session_evidence_bundle(db, sess_id)
        valid_json = _build_valid_recipe_json(note_id, bundle.summary.model_dump(), status="draft")

        def agent_interrupted_externally(_cfg):
            def invoke(_p: str):
                other_db = SessionFactory()
                try:
                    other_job = recipe_repo.get_synthesis_job(other_db, job_stale.id)
                    recipe_repo.transition_synthesis_job_status(
                        other_db,
                        other_job,
                        "failed",
                        error_message="Externally interrupted.",
                    )
                finally:
                    other_db.close()
                return valid_json

            return invoke

        run_synthesis_job(
            job_stale.id,
            settings=settings,
            session_factory=SessionFactory,
            agent_factory=agent_interrupted_externally,
        )

        db.expire_all()
        stale_ref = recipe_repo.get_synthesis_job(db, job_stale.id)
        assert stale_ref.status == "failed"
        assert stale_ref.error_message == "Externally interrupted."
        assert recipe_repo.list_recipes_by_session(db, sess_id) == []
    finally:
        db.close()
        engine.dispose()
