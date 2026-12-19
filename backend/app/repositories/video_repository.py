from __future__ import annotations

from sqlalchemy import delete, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session as ORMSession, selectinload

from app.core.database import utc_now
from app.core.config import Settings
from app.models import (
    VideoAnalysisJob,
    VideoFrame,
    VisualObservation,
    observation_evidence_frames,
)
from app.repositories.session_repository import RepositoryError
from app.services.storage_base import StorageError
from app.services.storage_factory import get_storage_provider_by_name

ACTIVE_JOB_STATUSES = ("queued", "extracting_frames", "analyzing")

ALLOWED_TRANSITIONS: dict[str, set[str]] = {
    "queued": {"extracting_frames", "failed"},
    "extracting_frames": {"analyzing", "completed", "failed"},
    "analyzing": {"completed", "failed"},
    "completed": set(),
    "failed": set(),
}


class InvalidJobTransitionError(Exception):
    """Raised when attempting an illegal VideoAnalysisJob state transition."""


def create_analysis_job(
    db: ORMSession,
    *,
    session_id: str,
    media_asset_id: str,
    mode: str,
    model_id: str | None,
    frame_interval_sec: int,
    max_frames: int,
) -> VideoAnalysisJob:
    try:
        job = VideoAnalysisJob(
            session_id=session_id,
            media_asset_id=media_asset_id,
            status="queued",
            mode=mode,
            model_id=model_id,
            frame_interval_sec=frame_interval_sec,
            max_frames=max_frames,
        )
        db.add(job)
        db.commit()
        db.refresh(job)
        return job
    except SQLAlchemyError as exc:
        db.rollback()
        raise RepositoryError("Failed to create video analysis job") from exc


def get_analysis_job(db: ORMSession, job_id: str) -> VideoAnalysisJob | None:
    try:
        return db.scalars(select(VideoAnalysisJob).where(VideoAnalysisJob.id == job_id)).first()
    except SQLAlchemyError as exc:
        raise RepositoryError("Failed to retrieve video analysis job") from exc


def get_active_job_for_media(db: ORMSession, media_asset_id: str) -> VideoAnalysisJob | None:
    try:
        stmt = (
            select(VideoAnalysisJob)
            .where(
                VideoAnalysisJob.media_asset_id == media_asset_id,
                VideoAnalysisJob.status.in_(ACTIVE_JOB_STATUSES),
            )
            .order_by(VideoAnalysisJob.created_at.desc())
        )
        return db.scalars(stmt).first()
    except SQLAlchemyError as exc:
        raise RepositoryError("Failed to check active analysis jobs") from exc


def get_completed_job_for_media(db: ORMSession, media_asset_id: str) -> VideoAnalysisJob | None:
    try:
        stmt = (
            select(VideoAnalysisJob)
            .where(
                VideoAnalysisJob.media_asset_id == media_asset_id,
                VideoAnalysisJob.status == "completed",
            )
            .order_by(
                VideoAnalysisJob.completed_at.desc().nullslast(),
                VideoAnalysisJob.created_at.desc(),
                VideoAnalysisJob.id.desc(),
            )
        )
        return db.scalars(stmt).first()
    except SQLAlchemyError as exc:
        raise RepositoryError("Failed to check completed analysis jobs") from exc


def list_analysis_jobs_by_session(db: ORMSession, session_id: str) -> list[VideoAnalysisJob]:
    try:
        stmt = (
            select(VideoAnalysisJob)
            .where(VideoAnalysisJob.session_id == session_id)
            .order_by(VideoAnalysisJob.created_at.desc())
        )
        return list(db.scalars(stmt).all())
    except SQLAlchemyError as exc:
        raise RepositoryError("Failed to list video analysis jobs") from exc


def list_stale_active_jobs(db: ORMSession) -> list[VideoAnalysisJob]:
    try:
        stmt = select(VideoAnalysisJob).where(VideoAnalysisJob.status.in_(ACTIVE_JOB_STATUSES))
        return list(db.scalars(stmt).all())
    except SQLAlchemyError as exc:
        raise RepositoryError("Failed to query stale active jobs") from exc


def transition_job_status(
    db: ORMSession,
    job: VideoAnalysisJob,
    new_status: str,
    *,
    error_message: str | None = None,
    frames_extracted: int | None = None,
    observations_created: int | None = None,
    commit: bool = True,
) -> VideoAnalysisJob:
    allowed = ALLOWED_TRANSITIONS.get(job.status, set())
    if new_status not in allowed:
        raise InvalidJobTransitionError(
            f"Illegal VideoAnalysisJob transition: '{job.status}' -> '{new_status}'."
        )
    try:
        job.status = new_status
        if error_message is not None:
            job.error_message = error_message
        if frames_extracted is not None:
            job.frames_extracted = frames_extracted
        if observations_created is not None:
            job.observations_created = observations_created
        job.updated_at = utc_now()
        if new_status in {"completed", "failed"}:
            job.completed_at = utc_now()
        db.add(job)
        if commit:
            db.commit()
            db.refresh(job)
        return job
    except SQLAlchemyError as exc:
        if commit:
            db.rollback()
        raise RepositoryError("Failed to transition video analysis job status") from exc


def latest_completed_job_ids_for_session(db: ORMSession, session_id: str) -> list[str]:
    """Return the latest completed analysis_job_id per media_asset_id in a session (for frames)."""
    stmt = (
        select(VideoAnalysisJob)
        .where(
            VideoAnalysisJob.session_id == session_id,
            VideoAnalysisJob.status == "completed",
        )
        .order_by(
            VideoAnalysisJob.completed_at.desc().nullslast(),
            VideoAnalysisJob.created_at.desc(),
            VideoAnalysisJob.id.desc(),
        )
    )
    seen_media: set[str] = set()
    job_ids: list[str] = []
    for job in db.scalars(stmt).all():
        if job.media_asset_id not in seen_media:
            seen_media.add(job.media_asset_id)
            job_ids.append(job.id)
    return job_ids


def latest_completed_full_analysis_job_ids_for_session(
    db: ORMSession, session_id: str
) -> list[str]:
    """Return the latest completed ``full_analysis`` job_id per media_asset_id.

    Prevents a newer completed ``frames_only`` job from masking visual observations
    produced by an earlier completed ``full_analysis`` job. Matches Phase 5B's
    ``load_session_evidence_bundle`` selection rules and uses ``.nullslast()`` for
    SQLite/PostgreSQL parity.
    """
    stmt = (
        select(VideoAnalysisJob)
        .where(
            VideoAnalysisJob.session_id == session_id,
            VideoAnalysisJob.status == "completed",
            VideoAnalysisJob.mode == "full_analysis",
        )
        .order_by(
            VideoAnalysisJob.completed_at.desc().nullslast(),
            VideoAnalysisJob.created_at.desc(),
            VideoAnalysisJob.id.desc(),
        )
    )
    seen_media: set[str] = set()
    job_ids: list[str] = []
    for job in db.scalars(stmt).all():
        if job.media_asset_id not in seen_media:
            seen_media.add(job.media_asset_id)
            job_ids.append(job.id)
    return job_ids


def list_frames_for_session(
    db: ORMSession,
    session_id: str,
    *,
    analysis_job_id: str | None = None,
    media_asset_id: str | None = None,
    latest_only: bool = True,
) -> list[VideoFrame]:
    try:
        stmt = select(VideoFrame).where(VideoFrame.session_id == session_id)
        if analysis_job_id:
            stmt = stmt.where(VideoFrame.analysis_job_id == analysis_job_id)
        elif media_asset_id:
            job = get_completed_job_for_media(db, media_asset_id)
            if job is None:
                return []
            stmt = stmt.where(VideoFrame.analysis_job_id == job.id)
        elif latest_only:
            job_ids = latest_completed_job_ids_for_session(db, session_id)
            if not job_ids:
                return []
            stmt = stmt.where(VideoFrame.analysis_job_id.in_(job_ids))
        stmt = stmt.order_by(VideoFrame.frame_index.asc(), VideoFrame.timestamp.asc().nulls_last())
        return list(db.scalars(stmt).all())
    except SQLAlchemyError as exc:
        raise RepositoryError("Failed to list video frames") from exc


def get_frame(db: ORMSession, frame_id: str) -> VideoFrame | None:
    try:
        return db.scalars(select(VideoFrame).where(VideoFrame.id == frame_id)).first()
    except SQLAlchemyError as exc:
        raise RepositoryError("Failed to retrieve video frame") from exc


def list_observations_for_session(
    db: ORMSession,
    session_id: str,
    *,
    analysis_job_id: str | None = None,
    category: str | None = None,
    observation_type: str | None = None,
    latest_only: bool = True,
) -> list[VisualObservation]:
    try:
        stmt = (
            select(VisualObservation)
            .where(VisualObservation.session_id == session_id)
            .options(selectinload(VisualObservation.supporting_frames))
        )
        if analysis_job_id:
            stmt = stmt.where(VisualObservation.analysis_job_id == analysis_job_id)
        elif latest_only:
            job_ids = latest_completed_full_analysis_job_ids_for_session(db, session_id)
            if job_ids:
                stmt = stmt.where(
                    VisualObservation.analysis_job_id.is_(None)
                    | VisualObservation.analysis_job_id.in_(job_ids)
                )
            else:
                stmt = stmt.where(VisualObservation.analysis_job_id.is_(None))
        if category:
            stmt = stmt.where(VisualObservation.category == category)
        if observation_type:
            stmt = stmt.where(VisualObservation.observation_type == observation_type)
        stmt = stmt.order_by(
            VisualObservation.evidence_timestamp.asc().nulls_last(),
            VisualObservation.created_at.asc(),
        )
        return list(db.scalars(stmt).all())
    except SQLAlchemyError as exc:
        raise RepositoryError("Failed to list visual observations") from exc


def get_observation_with_evidence(
    db: ORMSession,
    observation_id: str,
    *,
    session_id: str | None = None,
) -> VisualObservation | None:
    try:
        stmt = (
            select(VisualObservation)
            .where(VisualObservation.id == observation_id)
            .options(
                selectinload(VisualObservation.frame),
                selectinload(VisualObservation.supporting_frames),
                selectinload(VisualObservation.transcript_segment),
            )
        )
        if session_id is not None:
            stmt = stmt.where(VisualObservation.session_id == session_id)
        return db.scalars(stmt).first()
    except SQLAlchemyError as exc:
        raise RepositoryError("Failed to retrieve observation evidence") from exc


def cleanup_jobs_and_artifacts(
    db: ORMSession,
    *,
    jobs: list[VideoAnalysisJob],
    settings: Settings,
    storage_provider_override=None,
) -> list[tuple[str, str]]:
    """Explicit ordered cleanup: observations -> frame storage -> frame rows -> jobs.

    If ANY frame storage deletion fails, keeps that VideoFrame row marked
    `cleanup_status='failed'` (and its parent job row) so cleanup can be retried safely.
    Returns a list of `(frame_id, error_message)` failures.
    """
    failures: list[tuple[str, str]] = []
    if not jobs:
        return failures

    for job in jobs:
        # Step 1: Delete VisualObservation rows first (satisfies RESTRICT on frames; cascades join table)
        obs_ids = list(
            db.scalars(
                select(VisualObservation.id).where(VisualObservation.analysis_job_id == job.id)
            ).all()
        )
        if obs_ids:
            db.execute(
                delete(observation_evidence_frames).where(
                    observation_evidence_frames.c.observation_id.in_(obs_ids)
                )
            )
            db.execute(delete(VisualObservation).where(VisualObservation.analysis_job_id == job.id))
            db.commit()

        # Step 2 & 3: Delete each VideoFrame storage object; only remove DB row if storage succeeds
        frames = list(
            db.scalars(select(VideoFrame).where(VideoFrame.analysis_job_id == job.id)).all()
        )
        job_has_failures = False
        for frame in frames:
            if frame.s3_key:
                try:
                    provider = storage_provider_override or get_storage_provider_by_name(
                        frame.storage_type, settings
                    )
                    provider.delete_object(frame.s3_key)
                except StorageError as exc:
                    job_has_failures = True
                    frame.cleanup_status = "failed"
                    frame.cleanup_error = str(exc)
                    db.add(frame)
                    db.commit()
                    failures.append((frame.id, str(exc)))
                    continue
            db.delete(frame)
            db.commit()

        # Step 4: Only remove VideoAnalysisJob once all child frames are gone
        if not job_has_failures:
            db.delete(job)
            db.commit()

    return failures
