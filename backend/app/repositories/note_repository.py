from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session as ORMSession

from app.core.database import utc_now
from app.models import UserNote
from app.repositories.session_repository import RepositoryError


def create_audio_note(
    db: ORMSession,
    *,
    session_id: str,
    media_asset_id: str,
    original_audio_s3_key: str | None,
    content: str | None = None,
    note_type: str | None = "observation",
    transcription_job_id: str | None = None,
) -> UserNote:
    try:
        note = UserNote(
            session_id=session_id,
            media_asset_id=media_asset_id,
            transcription_job_id=transcription_job_id,
            input_type="audio",
            note_type=note_type,
            source="user_audio_note",
            content=content,
            original_audio_s3_key=original_audio_s3_key,
        )
        db.add(note)
        db.commit()
        db.refresh(note)
        return note
    except SQLAlchemyError as exc:
        db.rollback()
        raise RepositoryError("Failed to create audio note") from exc


def get_session_note(db: ORMSession, session_id: str, note_id: str) -> UserNote | None:
    try:
        stmt = select(UserNote).where(UserNote.id == note_id, UserNote.session_id == session_id)
        return db.scalars(stmt).first()
    except SQLAlchemyError as exc:
        raise RepositoryError("Failed to retrieve note") from exc


def link_note_transcription_job(
    db: ORMSession,
    note: UserNote,
    job_id: str,
) -> UserNote:
    try:
        note.transcription_job_id = job_id
        note.updated_at = utc_now()
        db.add(note)
        db.commit()
        db.refresh(note)
        return note
    except SQLAlchemyError as exc:
        db.rollback()
        raise RepositoryError("Failed to link transcription job to note") from exc


def link_notes_by_media_asset(
    db: ORMSession,
    media_asset_id: str,
    job_id: str,
) -> None:
    """Link any audio notes referencing this media_asset_id to its transcription job."""
    try:
        notes = list(
            db.scalars(
                select(UserNote).where(UserNote.media_asset_id == media_asset_id)
            ).all()
        )
        for note in notes:
            note.transcription_job_id = job_id
            note.updated_at = utc_now()
            db.add(note)
        if notes:
            db.commit()
    except SQLAlchemyError as exc:
        db.rollback()
        raise RepositoryError("Failed to link audio note to transcription job") from exc


def sync_note_content_for_job(
    db: ORMSession,
    job_id: str,
    full_text: str,
) -> None:
    """Populate UserNote.content from a completed audio-note transcription without altering other sources."""
    try:
        notes = list(
            db.scalars(
                select(UserNote).where(UserNote.transcription_job_id == job_id)
            ).all()
        )
        for note in notes:
            note.content = full_text
            note.updated_at = utc_now()
            db.add(note)
        if notes:
            db.commit()
    except SQLAlchemyError as exc:
        db.rollback()
        raise RepositoryError("Failed to update audio note transcript text") from exc


def delete_note(db: ORMSession, note: UserNote) -> None:
    try:
        db.delete(note)
        db.commit()
    except SQLAlchemyError as exc:
        db.rollback()
        raise RepositoryError("Failed to delete note") from exc
