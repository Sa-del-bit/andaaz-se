"""Worker-independent coordinator for Phase 5C Strands recipe synthesis jobs.

Note on durability:
When executed via FastAPI ``BackgroundTasks``, synthesis jobs run in-process
and are NOT durable across backend restarts. Call ``recover_stale_synthesis_jobs``
during application startup to mark interrupted ``queued``/``running`` jobs failed.
"""

from __future__ import annotations

from collections.abc import Callable
import logging
from typing import Any

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session as ORMSession

from app.agents.recipe_agent import (
    NoUsableEvidenceError,
    RecipeAgentConfigurationError,
    RecipeAgentError,
    RecipeAgentInvocationError,
    synthesize_recipe,
)
from app.agents.tools import RecipeValidationError, load_session_evidence_bundle
from app.core.config import Settings
from app.core.database import utc_now
from app.repositories import recipe_repository as recipe_repo
from app.repositories.session_repository import RepositoryError

logger = logging.getLogger(__name__)

MAX_PERSISTED_ERROR_LEN = 1000


def _sanitize_error(exc: Exception) -> str:
    """Return a safe, bounded error message suitable for DB persistence and API responses."""
    if isinstance(exc, (RecipeAgentConfigurationError, NoUsableEvidenceError)):
        msg = str(exc)
    elif isinstance(exc, RecipeAgentInvocationError):
        msg = str(exc)
    elif isinstance(exc, RecipeValidationError):
        msg = str(exc)
    elif isinstance(exc, RecipeAgentError):
        msg = f"Recipe synthesis failed ({type(exc).__name__})."
    elif isinstance(exc, (SQLAlchemyError, RepositoryError)):
        msg = "Failed to persist synthesized recipe due to a database error."
    else:
        msg = f"Unexpected error during recipe synthesis ({type(exc).__name__})."
    return msg[:MAX_PERSISTED_ERROR_LEN]


def recover_stale_synthesis_jobs(session_factory: Callable[[], ORMSession]) -> int:
    """Mark ``queued``/``running`` synthesis jobs stranded by a restart as ``failed``."""
    db = session_factory()
    try:
        stale = recipe_repo.list_stale_active_synthesis_jobs(db)
        for job in stale:
            recipe_repo.transition_synthesis_job_status(
                db,
                job,
                "failed",
                error_message=(
                    "Interrupted by backend restart; trigger recipe synthesis again to retry."
                ),
            )
        return len(stale)
    finally:
        db.close()


def _mark_job_failed_safely(
    session_factory: Callable[[], ORMSession],
    job_id: str,
    error_message: str,
) -> None:
    """Transition a job to ``failed`` in a dedicated clean transaction."""
    fail_db = session_factory()
    try:
        job = recipe_repo.get_synthesis_job(fail_db, job_id)
        if job is None or job.status not in recipe_repo.ACTIVE_SYNTHESIS_JOB_STATUSES:
            return
        recipe_repo.transition_synthesis_job_status(
            fail_db,
            job,
            "failed",
            error_message=error_message,
        )
    except Exception:
        fail_db.rollback()
        logger.exception("Failed to mark synthesis job %s as failed", job_id)
    finally:
        fail_db.close()


def run_synthesis_job(
    job_id: str,
    *,
    settings: Settings,
    session_factory: Callable[[], ORMSession],
    agent_factory: Callable[[Settings], Any] | None = None,
) -> None:
    """Execute one queued ``RecipeSynthesisJob`` with strict atomic persistence.

    Opens a dedicated DB session via ``session_factory()``, transitions
    ``queued -> running -> completed`` (or ``failed``), checks stale-worker
    ownership before committing, deduplicates proposed clarifications without
    mutating existing ones, and rolls back cleanly on any persistence error.
    """
    db = session_factory()
    try:
        job = recipe_repo.get_synthesis_job(db, job_id)
        if job is None or job.status != "queued":
            return

        session_id = job.session_id
        session_row = recipe_repo.lock_session_for_versioning(db, session_id)
        if session_row is None:
            recipe_repo.transition_synthesis_job_status(
                db,
                job,
                "failed",
                error_message="Parent cooking session no longer exists.",
            )
            return

        # Pre-flight evidence snapshot (read-only) before transitioning to running
        try:
            evidence_bundle = load_session_evidence_bundle(db, session_id)
        except ValueError:
            recipe_repo.transition_synthesis_job_status(
                db,
                job,
                "failed",
                error_message="Parent cooking session no longer exists.",
            )
            return

        # Transition: queued -> running
        recipe_repo.transition_synthesis_job_status(
            db,
            job,
            "running",
            input_snapshot_summary=evidence_bundle.summary.model_dump(),
        )

        # Invoke single Strands coordinator + deterministic zero-trust validator
        output, _bundle = synthesize_recipe(
            db,
            session_id,
            settings,
            agent_factory=agent_factory,
        )

        # Atomic persistence transaction with stale-worker protection
        db.expire_all()
        locked_session = recipe_repo.lock_session_for_versioning(db, session_id)
        if locked_session is None:
            db.rollback()
            logger.warning(
                "Aborting synthesis job %s: parent session %s was deleted.", job_id, session_id
            )
            return

        fresh_job = recipe_repo.get_synthesis_job(db, job_id)
        if fresh_job is None or fresh_job.status != "running":
            db.rollback()
            logger.warning(
                "Aborting stale synthesis job %s: current status is '%s'.",
                job_id,
                fresh_job.status if fresh_job is not None else "deleted",
            )
            return

        next_version = recipe_repo.allocate_next_recipe_version(db, session_id)
        new_clarifications = recipe_repo.build_deduplicated_clarifications(
            db,
            session_id=session_id,
            synthesis_job_id=job_id,
            proposed=output.proposed_clarifications,
        )
        recipe_row = recipe_repo.build_recipe_from_output(
            session_id=session_id,
            synthesis_job_id=job_id,
            model_id=fresh_job.model_id or settings.bedrock_model_id,
            version=next_version,
            output=output,
        )

        existing_pending = recipe_repo.list_clarifications_ordered(
            db, session_id, status="pending"
        )
        if (new_clarifications or existing_pending) and recipe_row.status == "draft":
            recipe_row.status = "needs_clarification"

        db.add(recipe_row)
        if new_clarifications:
            db.add_all(new_clarifications)

        recipe_repo.transition_synthesis_job_status(
            db,
            fresh_job,
            "completed",
            commit=False,
        )

        locked_session.status = (
            "awaiting_clarification"
            if recipe_row.status == "needs_clarification" or new_clarifications or existing_pending
            else "completed"
        )
        locked_session.updated_at = utc_now()
        db.add(locked_session)

        db.commit()
    except (
        RecipeAgentConfigurationError,
        NoUsableEvidenceError,
        RecipeAgentInvocationError,
        RecipeValidationError,
        RecipeAgentError,
    ) as exc:
        db.rollback()
        logger.warning("Synthesis job %s failed: %s", job_id, type(exc).__name__)
        _mark_job_failed_safely(session_factory, job_id, _sanitize_error(exc))
    except Exception as exc:
        db.rollback()
        logger.exception("Synthesis job %s failed unexpectedly during execution or persistence", job_id)
        _mark_job_failed_safely(session_factory, job_id, _sanitize_error(exc))
    finally:
        db.close()
