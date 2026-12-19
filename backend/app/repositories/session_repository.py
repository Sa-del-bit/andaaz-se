from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session as ORMSession, selectinload

from app.core.database import utc_now
from app.models import (
    ClarificationItem,
    Session,
    UserNote,
    VisualObservation,
)
from app.schemas.session import SessionCreate, SessionUpdate, UserNoteCreate


class RepositoryError(Exception):
    """Raised when a database operation fails."""


def create_session(db: ORMSession, payload: SessionCreate) -> Session:
    try:
        session = Session(title=payload.title, status=payload.status)
        db.add(session)
        db.commit()
        db.refresh(session)
        return session
    except SQLAlchemyError as exc:
        db.rollback()
        raise RepositoryError("Failed to create session") from exc


def list_sessions(db: ORMSession, skip: int = 0, limit: int = 50) -> list[Session]:
    try:
        stmt = (
            select(Session)
            .order_by(Session.created_at.desc())
            .offset(skip)
            .limit(limit)
        )
        return list(db.scalars(stmt).all())
    except SQLAlchemyError as exc:
        raise RepositoryError("Failed to list sessions") from exc


def get_session(db: ORMSession, session_id: str, include_relations: bool = False) -> Session | None:
    try:
        stmt = select(Session).where(Session.id == session_id)
        if include_relations:
            stmt = stmt.options(
                selectinload(Session.media_assets),
                selectinload(Session.transcript_segments),
                selectinload(Session.video_frames),
                selectinload(Session.visual_observations),
                selectinload(Session.notes),
                selectinload(Session.clarifications),
                selectinload(Session.recipes),
            )
        return db.scalars(stmt).first()
    except SQLAlchemyError as exc:
        raise RepositoryError("Failed to retrieve session") from exc


def update_session(db: ORMSession, session: Session, payload: SessionUpdate) -> Session:
    try:
        if payload.title is not None:
            session.title = payload.title
        if payload.status is not None:
            session.status = payload.status
        session.updated_at = utc_now()
        db.add(session)
        db.commit()
        db.refresh(session)
        return session
    except SQLAlchemyError as exc:
        db.rollback()
        raise RepositoryError("Failed to update session") from exc


def delete_session(db: ORMSession, session: Session) -> None:
    try:
        db.delete(session)
        db.commit()
    except SQLAlchemyError as exc:
        db.rollback()
        raise RepositoryError("Failed to delete session") from exc


def create_note(db: ORMSession, session_id: str, payload: UserNoteCreate) -> UserNote:
    try:
        note_source = "user_audio_note" if payload.input_type == "audio" else "user_typed"
        note = UserNote(
            session_id=session_id,
            input_type=payload.input_type,
            note_type=payload.note_type or ("observation" if payload.input_type == "audio" else "general"),
            source=note_source,
            content=payload.content,
            original_audio_s3_key=payload.original_audio_s3_key,
        )
        db.add(note)
        db.commit()
        db.refresh(note)
        return note
    except SQLAlchemyError as exc:
        db.rollback()
        raise RepositoryError("Failed to create note") from exc


def list_notes(db: ORMSession, session_id: str) -> list[UserNote]:
    try:
        stmt = (
            select(UserNote)
            .where(UserNote.session_id == session_id)
            .order_by(UserNote.created_at.asc())
        )
        return list(db.scalars(stmt).all())
    except SQLAlchemyError as exc:
        raise RepositoryError("Failed to list notes") from exc


def list_observations(db: ORMSession, session_id: str) -> list[VisualObservation]:
    try:
        from app.repositories.video_repository import (
            latest_completed_full_analysis_job_ids_for_session,
        )

        latest_job_ids = latest_completed_full_analysis_job_ids_for_session(db, session_id)
        stmt = (
            select(VisualObservation)
            .where(VisualObservation.session_id == session_id)
            .options(selectinload(VisualObservation.supporting_frames))
        )
        if latest_job_ids:
            stmt = stmt.where(
                VisualObservation.analysis_job_id.is_(None)
                | VisualObservation.analysis_job_id.in_(latest_job_ids)
            )
        else:
            stmt = stmt.where(VisualObservation.analysis_job_id.is_(None))
        stmt = stmt.order_by(
            VisualObservation.evidence_timestamp.asc().nulls_last(),
            VisualObservation.created_at.asc(),
        )
        return list(db.scalars(stmt).all())
    except SQLAlchemyError as exc:
        raise RepositoryError("Failed to list visual observations") from exc


def list_clarifications(db: ORMSession, session_id: str) -> list[ClarificationItem]:
    try:
        stmt = select(ClarificationItem).where(ClarificationItem.session_id == session_id)
        return list(db.scalars(stmt).all())
    except SQLAlchemyError as exc:
        raise RepositoryError("Failed to list clarification items") from exc
