from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy.orm import Session as ORMSession

from app.api.routes.transcriptions import start_transcription_for_asset
from app.core.config import Settings, get_settings
from app.core.database import get_db
from app.models import UserNote
from app.repositories import media_repository as media_repo
from app.repositories import note_repository as note_repo
from app.repositories import session_repository as session_repo
from app.repositories.session_repository import RepositoryError
from app.schemas.session import UserNoteResponse
from app.schemas.transcription import AudioNoteCreateRequest

router = APIRouter(prefix="/sessions/{session_id}/notes", tags=["notes"])


def _ensure_session_exists(db: ORMSession, session_id: UUID) -> None:
    try:
        session = session_repo.get_session(db, str(session_id))
    except RepositoryError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(exc),
        ) from exc
    if session is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Session '{session_id}' not found",
        )


@router.post(
    "/audio",
    response_model=UserNoteResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_audio_note(
    session_id: UUID,
    payload: AudioNoteCreateRequest,
    db: ORMSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> UserNote:
    """Create a user audio note linked to an uploaded MediaAsset (separate from original recording)."""
    _ensure_session_exists(db, session_id)
    try:
        asset = media_repo.get_session_media_asset(
            db, str(session_id), str(payload.media_asset_id)
        )
    except RepositoryError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(exc),
        ) from exc
    if asset is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=(
                f"Media asset '{payload.media_asset_id}' not found in session '{session_id}'"
            ),
        )
    if asset.upload_status != "uploaded":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                f"Audio note media asset is not ready (status: '{asset.upload_status}')."
            ),
        )

    try:
        note = note_repo.create_audio_note(
            db,
            session_id=str(session_id),
            media_asset_id=asset.id,
            original_audio_s3_key=asset.s3_key,
            content=payload.content,
            note_type=payload.note_type,
        )
    except RepositoryError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(exc),
        ) from exc

    if payload.start_transcription:
        try:
            job = start_transcription_for_asset(
                db=db,
                settings=settings,
                asset=asset,
                source_type="audio_note",
                language_code=payload.language_code,
                identify_language=payload.identify_language,
            )
            note = note_repo.link_note_transcription_job(db, note, job.id)
        except HTTPException:
            # Keep the saved audio note intact so playback & retry work even if AWS isn't ready
            raise

    return note


@router.get("/{note_id}", response_model=UserNoteResponse)
def get_note(
    session_id: UUID,
    note_id: UUID,
    db: ORMSession = Depends(get_db),
) -> UserNote:
    _ensure_session_exists(db, session_id)
    try:
        note = note_repo.get_session_note(db, str(session_id), str(note_id))
    except RepositoryError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(exc),
        ) from exc
    if note is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Note '{note_id}' not found in session '{session_id}'",
        )
    return note


@router.delete("/{note_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_note(
    session_id: UUID,
    note_id: UUID,
    db: ORMSession = Depends(get_db),
) -> Response:
    _ensure_session_exists(db, session_id)
    try:
        note = note_repo.get_session_note(db, str(session_id), str(note_id))
    except RepositoryError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(exc),
        ) from exc
    if note is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Note '{note_id}' not found in session '{session_id}'",
        )
    try:
        note_repo.delete_note(db, note)
    except RepositoryError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(exc),
        ) from exc
    return Response(status_code=status.HTTP_204_NO_CONTENT)
