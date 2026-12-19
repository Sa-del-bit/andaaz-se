from __future__ import annotations

from sqlalchemy import delete, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session as ORMSession

from app.core.database import utc_now
from app.models import TranscriptSegment, TranscriptionJob
from app.repositories.session_repository import RepositoryError
from app.services.transcribe_service import ParsedTranscript


def create_transcription_job(
    db: ORMSession,
    *,
    session_id: str,
    media_asset_id: str,
    job_name: str,
    source_type: str,
    status: str,
    language_code: str | None,
    identify_language: bool,
    detected_language: str | None = None,
    transcript_s3_key: str | None = None,
) -> TranscriptionJob:
    try:
        job = TranscriptionJob(
            session_id=session_id,
            media_asset_id=media_asset_id,
            job_name=job_name,
            source_type=source_type,
            status=status,
            language_code=language_code,
            identify_language=identify_language,
            detected_language=detected_language,
            transcript_s3_key=transcript_s3_key,
        )
        db.add(job)
        db.commit()
        db.refresh(job)
        return job
    except SQLAlchemyError as exc:
        db.rollback()
        raise RepositoryError("Failed to create transcription job record") from exc


def get_transcription_job(db: ORMSession, job_id: str) -> TranscriptionJob | None:
    try:
        return db.scalars(select(TranscriptionJob).where(TranscriptionJob.id == job_id)).first()
    except SQLAlchemyError as exc:
        raise RepositoryError("Failed to retrieve transcription job") from exc


def get_existing_job_for_media(
    db: ORMSession,
    media_asset_id: str,
    *,
    statuses: tuple[str, ...] = ("queued", "in_progress", "completed"),
) -> TranscriptionJob | None:
    try:
        stmt = (
            select(TranscriptionJob)
            .where(
                TranscriptionJob.media_asset_id == media_asset_id,
                TranscriptionJob.status.in_(statuses),
            )
            .order_by(TranscriptionJob.created_at.desc())
        )
        return db.scalars(stmt).first()
    except SQLAlchemyError as exc:
        raise RepositoryError("Failed to check existing transcription jobs") from exc


def list_transcription_jobs_by_session(
    db: ORMSession,
    session_id: str,
    *,
    source_type: str | None = None,
) -> list[TranscriptionJob]:
    try:
        stmt = select(TranscriptionJob).where(TranscriptionJob.session_id == session_id)
        if source_type:
            stmt = stmt.where(TranscriptionJob.source_type == source_type)
        stmt = stmt.order_by(TranscriptionJob.created_at.desc())
        return list(db.scalars(stmt).all())
    except SQLAlchemyError as exc:
        raise RepositoryError("Failed to list transcription jobs") from exc


def update_transcription_job_status(
    db: ORMSession,
    job: TranscriptionJob,
    *,
    status: str,
    detected_language: str | None = None,
    error_message: str | None = None,
) -> TranscriptionJob:
    try:
        job.status = status
        if detected_language is not None:
            job.detected_language = detected_language
        job.error_message = error_message
        job.updated_at = utc_now()
        if status in {"completed", "failed"}:
            job.completed_at = utc_now()
        db.add(job)
        db.commit()
        db.refresh(job)
        return job
    except SQLAlchemyError as exc:
        db.rollback()
        raise RepositoryError("Failed to update transcription job status") from exc


def save_completed_transcript(
    db: ORMSession,
    job: TranscriptionJob,
    parsed: ParsedTranscript,
    *,
    detected_language: str | None = None,
) -> tuple[TranscriptionJob, list[TranscriptSegment]]:
    """Atomically store verbatim segments for a completed job without touching other sources."""
    try:
        db.execute(
            delete(TranscriptSegment).where(TranscriptSegment.transcription_job_id == job.id)
        )

        new_segments: list[TranscriptSegment] = []
        effective_lang = detected_language or parsed.language_code or job.language_code
        for seg in parsed.segments:
            segment_row = TranscriptSegment(
                session_id=job.session_id,
                media_asset_id=job.media_asset_id,
                transcription_job_id=job.id,
                start_time=seg.start_time,
                end_time=seg.end_time,
                text=seg.text,
                confidence=seg.confidence,
                speaker=seg.speaker,
                language=seg.language or effective_lang,
                source=job.source_type,
            )
            db.add(segment_row)
            new_segments.append(segment_row)

        job.status = "completed"
        job.detected_language = effective_lang
        job.full_text = parsed.full_text
        job.error_message = None
        job.updated_at = utc_now()
        job.completed_at = utc_now()
        db.add(job)

        db.commit()
        db.refresh(job)
        for row in new_segments:
            db.refresh(row)
        return job, new_segments
    except SQLAlchemyError as exc:
        db.rollback()
        raise RepositoryError("Failed to save completed transcript segments") from exc


def list_transcript_segments(
    db: ORMSession,
    session_id: str,
    *,
    source: str | None = None,
    media_asset_id: str | None = None,
    transcription_job_id: str | None = None,
) -> list[TranscriptSegment]:
    try:
        stmt = select(TranscriptSegment).where(TranscriptSegment.session_id == session_id)
        if source:
            stmt = stmt.where(TranscriptSegment.source == source)
        if media_asset_id:
            stmt = stmt.where(TranscriptSegment.media_asset_id == media_asset_id)
        if transcription_job_id:
            stmt = stmt.where(TranscriptSegment.transcription_job_id == transcription_job_id)
        stmt = stmt.order_by(TranscriptSegment.start_time.asc(), TranscriptSegment.end_time.asc())
        return list(db.scalars(stmt).all())
    except SQLAlchemyError as exc:
        raise RepositoryError("Failed to list transcript segments") from exc
