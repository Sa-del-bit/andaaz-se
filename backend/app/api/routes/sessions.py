from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy.orm import Session as ORMSession

from app.core.database import get_db
from app.models import Session
from app.repositories import session_repository as repo
from app.repositories.session_repository import RepositoryError
from app.schemas.session import (
    ClarificationItemResponse,
    SessionCreate,
    SessionDetailResponse,
    SessionResponse,
    SessionUpdate,
    UserNoteCreate,
    UserNoteResponse,
    VisualObservationResponse,
)

router = APIRouter(prefix="/sessions", tags=["sessions"])


def _get_session_or_404(
    db: ORMSession,
    session_id: UUID,
    *,
    include_relations: bool = False,
) -> Session:
    try:
        session = repo.get_session(db, str(session_id), include_relations=include_relations)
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
    return session


@router.post("", response_model=SessionResponse, status_code=status.HTTP_201_CREATED)
def create_session(
    payload: SessionCreate,
    db: ORMSession = Depends(get_db),
) -> Session:
    try:
        return repo.create_session(db, payload)
    except RepositoryError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(exc),
        ) from exc


@router.get("", response_model=list[SessionResponse])
def list_sessions(
    skip: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=200),
    db: ORMSession = Depends(get_db),
) -> list[Session]:
    try:
        return repo.list_sessions(db, skip=skip, limit=limit)
    except RepositoryError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(exc),
        ) from exc


@router.get("/{session_id}", response_model=SessionDetailResponse)
def get_session(
    session_id: UUID,
    db: ORMSession = Depends(get_db),
) -> Session:
    return _get_session_or_404(db, session_id, include_relations=True)


@router.patch("/{session_id}", response_model=SessionResponse)
def update_session(
    session_id: UUID,
    payload: SessionUpdate,
    db: ORMSession = Depends(get_db),
) -> Session:
    session = _get_session_or_404(db, session_id)
    try:
        return repo.update_session(db, session, payload)
    except RepositoryError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(exc),
        ) from exc


@router.delete("/{session_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_session(
    session_id: UUID,
    db: ORMSession = Depends(get_db),
) -> Response:
    session = _get_session_or_404(db, session_id)
    try:
        repo.delete_session(db, session)
    except RepositoryError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(exc),
        ) from exc
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/{session_id}/notes",
    response_model=UserNoteResponse,
    status_code=status.HTTP_201_CREATED,
)
def add_note(
    session_id: UUID,
    payload: UserNoteCreate,
    db: ORMSession = Depends(get_db),
) -> UserNoteResponse:
    _get_session_or_404(db, session_id)
    try:
        return repo.create_note(db, str(session_id), payload)
    except RepositoryError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(exc),
        ) from exc


@router.get("/{session_id}/notes", response_model=list[UserNoteResponse])
def list_notes(
    session_id: UUID,
    db: ORMSession = Depends(get_db),
) -> list[UserNoteResponse]:
    _get_session_or_404(db, session_id)
    try:
        return repo.list_notes(db, str(session_id))
    except RepositoryError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(exc),
        ) from exc


@router.get("/{session_id}/observations", response_model=list[VisualObservationResponse])
def list_observations(
    session_id: UUID,
    db: ORMSession = Depends(get_db),
) -> list[VisualObservationResponse]:
    _get_session_or_404(db, session_id)
    try:
        return repo.list_observations(db, str(session_id))
    except RepositoryError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(exc),
        ) from exc


@router.get("/{session_id}/clarifications", response_model=list[ClarificationItemResponse])
def list_clarifications(
    session_id: UUID,
    db: ORMSession = Depends(get_db),
) -> list[ClarificationItemResponse]:
    _get_session_or_404(db, session_id)
    try:
        return repo.list_clarifications(db, str(session_id))
    except RepositoryError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(exc),
        ) from exc
