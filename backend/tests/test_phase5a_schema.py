from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine, event, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session as ORMSession, sessionmaker

import app.models  # noqa: F401
from app.core.config import Settings, get_settings
from app.core.database import Base
from app.main import create_app
from app.models import ClarificationItem, Recipe, RecipeSynthesisJob, Session


def _make_isolated_db(tmp_path: Path):
    db_file = tmp_path / "phase5a.db"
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


def test_config_defaults_and_no_strands_model_id() -> None:
    cfg = Settings()
    assert cfg.synthesis_max_tokens == 3000
    assert cfg.synthesis_allow_partial_sources is True
    assert not hasattr(cfg, "strands_model_id")


def test_recipe_synthesis_job_model_and_status_constraint(tmp_path: Path) -> None:
    engine, SessionFactory = _make_isolated_db(tmp_path)
    db = SessionFactory()
    try:
        sess = Session(title="Gajar Halwa")
        db.add(sess)
        db.commit()
        db.refresh(sess)

        job = RecipeSynthesisJob(
            session_id=sess.id,
            status="queued",
            model_id="example.model",
            input_snapshot_summary={"original_transcripts": 3, "typed_notes": 1},
        )
        db.add(job)
        db.commit()
        db.refresh(job)

        assert job.id
        assert job.status == "queued"
        assert job.created_at.tzinfo is not None
        assert job.updated_at.tzinfo is not None
        assert job.completed_at is None
        assert len(sess.recipe_synthesis_jobs) == 1

        # Invalid status rejected by CHECK constraint
        bad_job = RecipeSynthesisJob(session_id=sess.id, status="invalid_status")
        db.add(bad_job)
        with pytest.raises(IntegrityError):
            db.flush()
        db.rollback()
    finally:
        db.close()
        engine.dispose()


def test_recipe_and_clarification_extensions_and_constraints(tmp_path: Path) -> None:
    engine, SessionFactory = _make_isolated_db(tmp_path)
    db = SessionFactory()
    try:
        sess = Session(title="Dal Tadka")
        db.add(sess)
        db.flush()

        job = RecipeSynthesisJob(session_id=sess.id, status="completed", model_id="example.model")
        db.add(job)
        db.flush()

        # Preserve all 4 clarification statuses cleanly
        for status_val in ("pending", "confirmed", "kept_approx", "dismissed"):
            db.add(
                ClarificationItem(
                    session_id=sess.id,
                    synthesis_job_id=job.id,
                    category="missing_quantity",
                    field_reference="ingredient:ghee",
                    evidence_refs=[{"type": "typed_note", "id": "note-1"}],
                    question=f"Question for {status_val}?",
                    status=status_val,
                    source="strands_agent",
                )
            )

        recipe = Recipe(
            session_id=sess.id,
            synthesis_job_id=job.id,
            title="Mom's Dal Tadka",
            description="Traditional comforting yellow lentils.",
            status="needs_clarification",
            version=2,
            model_id="example.model",
            source_summary={"typed_notes": 1, "original_transcripts": 0},
            ingredients=[{"name": "toor dal"}],
            preparation_steps=[],
            cooking_steps=[],
            cooking_cues=[],
            uncertainties=[{"field": "ingredient:ghee"}],
        )
        db.add(recipe)
        db.commit()

        db.refresh(job)
        assert len(job.clarifications) == 4
        assert {c.status for c in job.clarifications} == {
            "pending",
            "confirmed",
            "kept_approx",
            "dismissed",
        }
        assert len(job.recipes) == 1
        assert job.recipes[0].status == "needs_clarification"
        assert job.recipes[0].version == 2

        # Deleting the synthesis job sets FKs to NULL without losing recipes/clarifications
        saved_recipe_id = recipe.id
        saved_clar_ids = [c.id for c in job.clarifications]
        db.delete(job)
        db.commit()
        refreshed_recipe = db.get(Recipe, saved_recipe_id)
        assert refreshed_recipe is not None
        assert refreshed_recipe.synthesis_job_id is None
        for cid in saved_clar_ids:
            refreshed_clar = db.get(ClarificationItem, cid)
            assert refreshed_clar is not None
            assert refreshed_clar.synthesis_job_id is None

        # Invalid recipe status rejected by CHECK constraint
        bad_recipe = Recipe(session_id=sess.id, title="Bad", status="unknown")
        db.add(bad_recipe)
        with pytest.raises(IntegrityError):
            db.flush()
        db.rollback()
    finally:
        db.close()
        engine.dispose()


def test_migration_0004_upgrade_preserves_data_and_downgrades_cleanly(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db_file = tmp_path / "phase5a_mig.db"
    db_url = f"sqlite:///{db_file.as_posix()}"
    backend_dir = Path(__file__).resolve().parent.parent

    cfg = Config(str(backend_dir / "alembic.ini"))
    cfg.set_main_option("script_location", str(backend_dir / "alembic"))

    monkeypatch.setenv("DATABASE_URL", db_url)
    get_settings.cache_clear()
    try:
        # Start at Phase 4 revision 0003 and seed pre-existing clarification & recipe rows
        command.upgrade(cfg, "0003_phase4_video_intelligence")
        mig_engine = create_engine(db_url, future=True)
        try:
            with mig_engine.begin() as conn:
                conn.execute(
                    text(
                        "INSERT INTO sessions (id, title, status, created_at, updated_at) "
                        "VALUES ('s-1', 'Kheer', 'created', CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"
                    )
                )
                conn.execute(
                    text(
                        "INSERT INTO clarification_items "
                        "(id, session_id, question, status, source) "
                        "VALUES ('c-1', 's-1', 'How much sugar?', 'confirmed', 'strands_agent')"
                    )
                )
                conn.execute(
                    text(
                        "INSERT INTO recipes "
                        "(id, session_id, title, ingredients, preparation_steps, cooking_steps, "
                        "cooking_cues, uncertainties, created_at, updated_at) "
                        "VALUES ('r-1', 's-1', 'Classic Kheer', '[]', '[]', '[]', '[]', '[]', "
                        "CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"
                    )
                )
        finally:
            mig_engine.dispose()

        # Upgrade to 0004 -> existing rows preserved with safe defaults
        command.upgrade(cfg, "0004_phase5_recipe_synthesis")
        mig_engine = create_engine(db_url, future=True)
        try:
            with mig_engine.connect() as conn:
                clar = conn.execute(
                    text("SELECT status, synthesis_job_id FROM clarification_items WHERE id='c-1'")
                ).one()
                assert clar[0] == "confirmed"
                assert clar[1] is None
                rec = conn.execute(
                    text("SELECT title, status, version FROM recipes WHERE id='r-1'")
                ).one()
                assert rec == ("Classic Kheer", "draft", 1)
        finally:
            mig_engine.dispose()

        # Downgrade to 0003 -> existing rows still preserved!
        command.downgrade(cfg, "0003_phase4_video_intelligence")
        mig_engine = create_engine(db_url, future=True)
        try:
            with mig_engine.connect() as conn:
                assert (
                    conn.execute(text("SELECT COUNT(*) FROM clarification_items")).scalar_one()
                    == 1
                )
                assert conn.execute(text("SELECT COUNT(*) FROM recipes")).scalar_one() == 1
        finally:
            mig_engine.dispose()

        # Clean upgrade back to head
        command.upgrade(cfg, "head")
    finally:
        monkeypatch.delenv("DATABASE_URL", raising=False)
        get_settings.cache_clear()


def test_health_config_reports_strands_available_and_unavailable() -> None:
    app = create_app()
    with TestClient(app) as client:
        resp = client.get("/api/health/config")
        assert resp.status_code == 200
        body = resp.json()
        assert body["strands_available"] is True
        assert "aws_secret_access_key" not in body

        with patch("app.api.routes.health._is_strands_available", return_value=False):
            resp2 = client.get("/api/health/config")
            assert resp2.status_code == 200
            assert resp2.json()["strands_available"] is False
