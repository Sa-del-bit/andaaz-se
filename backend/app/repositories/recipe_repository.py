"""Database repository for Phase 5C recipe synthesis jobs, recipes, and clarifications."""

from __future__ import annotations

import re
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session as ORMSession

from app.core.database import utc_now
from app.models import ClarificationItem, Recipe, RecipeSynthesisJob, Session
from app.repositories.session_repository import RepositoryError
from app.schemas.recipe import ProposedClarification, RecipeSynthesisOutput

ACTIVE_SYNTHESIS_JOB_STATUSES = ("queued", "running")

ALLOWED_SYNTHESIS_TRANSITIONS: dict[str, set[str]] = {
    "queued": {"running", "failed"},
    "running": {"completed", "failed"},
    "completed": set(),
    "failed": set(),
}

_NORMALIZE_SPACE_RE = re.compile(r"\s+")
_NORMALIZE_PUNCT_RE = re.compile(r"[^a-z0-9\s]+")


class InvalidSynthesisTransitionError(Exception):
    """Raised when attempting an illegal RecipeSynthesisJob state transition."""


class InvalidClarificationTransitionError(Exception):
    """Raised when attempting an invalid clarification response update."""


def _normalize_key_text(value: str | None) -> str:
    if not value:
        return ""
    lowered = value.strip().lower()
    stripped = _NORMALIZE_PUNCT_RE.sub(" ", lowered)
    return _NORMALIZE_SPACE_RE.sub(" ", stripped).strip()


def _clarification_identity(
    *,
    category: str | None,
    field_reference: str | None,
    question: str,
) -> tuple[tuple[str, str] | None, str]:
    """Build normalized deduplication keys: (category, field_reference) and normalized question."""
    norm_cat = _normalize_key_text(category)
    norm_ref = _normalize_key_text(field_reference)
    pair = (norm_cat, norm_ref) if (norm_cat and norm_ref) else None
    norm_q = _normalize_key_text(question)
    return pair, norm_q


# ---------------------------------------------------------------------------
# Synthesis job operations
# ---------------------------------------------------------------------------


def create_synthesis_job(
    db: ORMSession,
    *,
    session_id: str,
    model_id: str | None,
    input_snapshot_summary: dict[str, Any] | None = None,
) -> RecipeSynthesisJob:
    try:
        job = RecipeSynthesisJob(
            session_id=session_id,
            status="queued",
            model_id=model_id,
            input_snapshot_summary=input_snapshot_summary,
        )
        db.add(job)
        db.commit()
        db.refresh(job)
        return job
    except SQLAlchemyError as exc:
        db.rollback()
        raise RepositoryError("Failed to create recipe synthesis job") from exc


def get_synthesis_job(db: ORMSession, job_id: str) -> RecipeSynthesisJob | None:
    try:
        return db.scalars(
            select(RecipeSynthesisJob).where(RecipeSynthesisJob.id == job_id)
        ).first()
    except SQLAlchemyError as exc:
        raise RepositoryError("Failed to retrieve recipe synthesis job") from exc


def get_session_synthesis_job(
    db: ORMSession, session_id: str, job_id: str
) -> RecipeSynthesisJob | None:
    try:
        return db.scalars(
            select(RecipeSynthesisJob).where(
                RecipeSynthesisJob.id == job_id,
                RecipeSynthesisJob.session_id == session_id,
            )
        ).first()
    except SQLAlchemyError as exc:
        raise RepositoryError("Failed to retrieve session synthesis job") from exc


def get_active_synthesis_job_for_session(
    db: ORMSession, session_id: str
) -> RecipeSynthesisJob | None:
    try:
        stmt = (
            select(RecipeSynthesisJob)
            .where(
                RecipeSynthesisJob.session_id == session_id,
                RecipeSynthesisJob.status.in_(ACTIVE_SYNTHESIS_JOB_STATUSES),
            )
            .order_by(RecipeSynthesisJob.created_at.desc())
        )
        return db.scalars(stmt).first()
    except SQLAlchemyError as exc:
        raise RepositoryError("Failed to check active recipe synthesis jobs") from exc


def list_synthesis_jobs_by_session(
    db: ORMSession, session_id: str
) -> list[RecipeSynthesisJob]:
    try:
        stmt = (
            select(RecipeSynthesisJob)
            .where(RecipeSynthesisJob.session_id == session_id)
            .order_by(RecipeSynthesisJob.created_at.desc(), RecipeSynthesisJob.id.desc())
        )
        return list(db.scalars(stmt).all())
    except SQLAlchemyError as exc:
        raise RepositoryError("Failed to list recipe synthesis jobs") from exc


def list_stale_active_synthesis_jobs(db: ORMSession) -> list[RecipeSynthesisJob]:
    try:
        stmt = select(RecipeSynthesisJob).where(
            RecipeSynthesisJob.status.in_(ACTIVE_SYNTHESIS_JOB_STATUSES)
        )
        return list(db.scalars(stmt).all())
    except SQLAlchemyError as exc:
        raise RepositoryError("Failed to query stale active recipe synthesis jobs") from exc


def transition_synthesis_job_status(
    db: ORMSession,
    job: RecipeSynthesisJob,
    new_status: str,
    *,
    error_message: str | None = None,
    input_snapshot_summary: dict[str, Any] | None = None,
    commit: bool = True,
) -> RecipeSynthesisJob:
    allowed = ALLOWED_SYNTHESIS_TRANSITIONS.get(job.status, set())
    if new_status not in allowed:
        raise InvalidSynthesisTransitionError(
            f"Illegal RecipeSynthesisJob transition: '{job.status}' -> '{new_status}'."
        )
    try:
        job.status = new_status
        if error_message is not None:
            job.error_message = error_message
        if input_snapshot_summary is not None:
            job.input_snapshot_summary = input_snapshot_summary
        now = utc_now()
        job.updated_at = now
        if new_status in {"completed", "failed"}:
            job.completed_at = now
        db.add(job)
        if commit:
            db.commit()
            db.refresh(job)
        return job
    except SQLAlchemyError as exc:
        if commit:
            db.rollback()
        raise RepositoryError("Failed to transition recipe synthesis job status") from exc


# ---------------------------------------------------------------------------
# Recipe persistence & version allocation
# ---------------------------------------------------------------------------


def lock_session_for_versioning(db: ORMSession, session_id: str) -> Session | None:
    """Lock the parent session row inside the active transaction where supported.

    Uses ``SELECT ... FOR UPDATE`` on PostgreSQL (and other row-locking dialects).
    SQLite ignores ``FOR UPDATE`` and serializes writes at the database transaction level.
    """
    stmt = select(Session).where(Session.id == session_id)
    bind = db.get_bind()
    if bind is not None and bind.dialect.name != "sqlite":
        stmt = stmt.with_for_update()
    return db.scalars(stmt).first()


def allocate_next_recipe_version(db: ORMSession, session_id: str) -> int:
    """Allocate ``MAX(version) + 1`` for ``session_id`` within the caller's transaction."""
    try:
        current_max = db.scalar(
            select(func.max(Recipe.version)).where(Recipe.session_id == session_id)
        )
        return int(current_max or 0) + 1
    except SQLAlchemyError as exc:
        raise RepositoryError("Failed to allocate next recipe version") from exc


def build_recipe_from_output(
    *,
    session_id: str,
    synthesis_job_id: str,
    model_id: str | None,
    version: int,
    output: RecipeSynthesisOutput,
) -> Recipe:
    """Convert a validated ``RecipeSynthesisOutput`` into an unsaved ``Recipe`` ORM row."""
    return Recipe(
        session_id=session_id,
        synthesis_job_id=synthesis_job_id,
        title=output.title,
        description=output.description,
        servings_text=output.servings_text,
        servings_source_refs=(
            [ref.model_dump() for ref in output.servings_source_refs]
            if output.servings_source_refs
            else None
        ),
        status=output.status,
        version=version,
        model_id=model_id,
        source_summary=output.source_summary.model_dump(),
        ingredients=[item.model_dump() for item in output.ingredients],
        preparation_steps=[item.model_dump() for item in output.preparation_steps],
        cooking_steps=[item.model_dump() for item in output.cooking_steps],
        cooking_cues=[item.model_dump() for item in output.cooking_cues],
        uncertainties=[item.model_dump() for item in output.uncertainties],
    )


def list_recipes_by_session(db: ORMSession, session_id: str) -> list[Recipe]:
    try:
        stmt = (
            select(Recipe)
            .where(Recipe.session_id == session_id)
            .order_by(Recipe.version.desc(), Recipe.created_at.desc())
        )
        return list(db.scalars(stmt).all())
    except SQLAlchemyError as exc:
        raise RepositoryError("Failed to list recipes") from exc


def get_latest_recipe_for_session(db: ORMSession, session_id: str) -> Recipe | None:
    try:
        stmt = (
            select(Recipe)
            .where(Recipe.session_id == session_id)
            .order_by(Recipe.version.desc(), Recipe.created_at.desc())
            .limit(1)
        )
        return db.scalars(stmt).first()
    except SQLAlchemyError as exc:
        raise RepositoryError("Failed to retrieve latest recipe") from exc


def get_session_recipe(db: ORMSession, session_id: str, recipe_id: str) -> Recipe | None:
    try:
        return db.scalars(
            select(Recipe).where(Recipe.id == recipe_id, Recipe.session_id == session_id)
        ).first()
    except SQLAlchemyError as exc:
        raise RepositoryError("Failed to retrieve recipe") from exc


# ---------------------------------------------------------------------------
# Clarifications & deduplication
# ---------------------------------------------------------------------------


def list_clarifications_ordered(
    db: ORMSession,
    session_id: str,
    *,
    status: str | None = None,
) -> list[ClarificationItem]:
    try:
        stmt = select(ClarificationItem).where(ClarificationItem.session_id == session_id)
        if status is not None:
            stmt = stmt.where(ClarificationItem.status == status)
        stmt = stmt.order_by(ClarificationItem.created_at.asc(), ClarificationItem.id.asc())
        return list(db.scalars(stmt).all())
    except SQLAlchemyError as exc:
        raise RepositoryError("Failed to list clarifications") from exc


def get_session_clarification(
    db: ORMSession, session_id: str, clarification_id: str
) -> ClarificationItem | None:
    try:
        return db.scalars(
            select(ClarificationItem).where(
                ClarificationItem.id == clarification_id,
                ClarificationItem.session_id == session_id,
            )
        ).first()
    except SQLAlchemyError as exc:
        raise RepositoryError("Failed to retrieve clarification item") from exc


def update_clarification_response(
    db: ORMSession,
    item: ClarificationItem,
    *,
    new_status: str,
    user_response: str | None,
) -> ClarificationItem:
    if new_status not in {"confirmed", "kept_approx", "dismissed"}:
        raise InvalidClarificationTransitionError(
            f"Unsupported clarification response status: '{new_status}'."
        )
    if new_status == "confirmed" and not (user_response and user_response.strip()):
        raise InvalidClarificationTransitionError(
            "user_response is required when confirming a clarification."
        )
    try:
        item.status = new_status
        item.user_response = user_response.strip() if user_response else None
        item.updated_at = utc_now()
        db.add(item)
        db.commit()
        db.refresh(item)
        return item
    except SQLAlchemyError as exc:
        db.rollback()
        raise RepositoryError("Failed to update clarification response") from exc


def build_deduplicated_clarifications(
    db: ORMSession,
    *,
    session_id: str,
    synthesis_job_id: str,
    proposed: list[ProposedClarification],
) -> list[ClarificationItem]:
    """Create unsaved ``ClarificationItem`` rows only for genuinely new questions.

    Deduplicates against ALL existing session clarifications (``confirmed``,
    ``kept_approx``, ``dismissed``, and ``pending``) AND within the incoming batch
    using normalized ``(category, field_reference)`` or normalized ``question``.
    Never modifies existing clarification records.
    """
    existing = list_clarifications_ordered(db, session_id)
    seen_pairs: set[tuple[str, str]] = set()
    seen_questions: set[str] = set()

    for item in existing:
        pair, norm_q = _clarification_identity(
            category=item.category,
            field_reference=item.field_reference,
            question=item.question,
        )
        if pair is not None:
            seen_pairs.add(pair)
        if norm_q:
            seen_questions.add(norm_q)

    new_rows: list[ClarificationItem] = []
    for prop in proposed:
        pair, norm_q = _clarification_identity(
            category=prop.category,
            field_reference=prop.field_reference,
            question=prop.question,
        )
        if (pair is not None and pair in seen_pairs) or (norm_q and norm_q in seen_questions):
            continue

        if pair is not None:
            seen_pairs.add(pair)
        if norm_q:
            seen_questions.add(norm_q)

        new_rows.append(
            ClarificationItem(
                session_id=session_id,
                synthesis_job_id=synthesis_job_id,
                category=prop.category,
                field_reference=prop.field_reference,
                evidence_refs=(
                    [ref.model_dump() for ref in prop.source_refs] if prop.source_refs else None
                ),
                question=prop.question,
                suggested_value=prop.suggested_value,
                user_response=None,
                status="pending",
                source="strands_agent",
            )
        )

    return new_rows
