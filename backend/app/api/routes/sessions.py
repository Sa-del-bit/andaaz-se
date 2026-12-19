from __future__ import annotations

import logging
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy import delete, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session as ORMSession

from app.core.config import Settings, get_settings
from app.core.database import get_db
from app.models import (
    MediaAsset,
    Session,
    VideoAnalysisJob,
    VideoFrame,
    VisualObservation,
    observation_evidence_frames,
)
from app.repositories import recipe_repository as recipe_repo
from app.repositories import session_repository as repo
from app.repositories import video_repository as video_repo
from app.repositories.session_repository import RepositoryError
from app.schemas.synthesis import ClarificationStatus
from app.services.storage_base import StorageConfigurationError, StorageError
from app.services.storage_factory import get_storage_provider_by_name

logger = logging.getLogger(__name__)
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
    settings: Settings = Depends(get_settings),
) -> Response:
    session = _get_session_or_404(db, session_id)
    sid = str(session_id)

    # 1. Active-job guards (video analysis AND recipe synthesis)
    active_job = db.scalars(
        select(VideoAnalysisJob)
        .where(
            VideoAnalysisJob.session_id == sid,
            VideoAnalysisJob.status.in_(video_repo.ACTIVE_JOB_STATUSES),
        )
        .order_by(VideoAnalysisJob.created_at.desc())
    ).first()
    if active_job is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"Cannot delete session '{session_id}' while video analysis job "
                f"'{active_job.id}' is '{active_job.status}'."
            ),
        )

    active_synthesis = recipe_repo.get_active_synthesis_job_for_session(db, sid)
    if active_synthesis is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"Cannot delete session '{session_id}' while recipe synthesis job "
                f"'{active_synthesis.id}' is '{active_synthesis.status}'."
            ),
        )

    # 2. Identify dependent Phase 4 frames and original media assets before touching DB rows
    frames = list(db.scalars(select(VideoFrame).where(VideoFrame.session_id == sid)).all())
    media_assets = list(db.scalars(select(MediaAsset).where(MediaAsset.session_id == sid)).all())

    # 3. Retry-safe storage cleanup FIRST (no partial DB deletion if storage fails)
    storage_failures: list[str] = []
    has_config_error = False

    for frame in frames:
        if not frame.s3_key:
            continue
        try:
            provider = get_storage_provider_by_name(frame.storage_type, settings)
            provider.delete_object(frame.s3_key)
        except StorageError as exc:
            if isinstance(exc, StorageConfigurationError):
                has_config_error = True
            frame.cleanup_status = "failed"
            frame.cleanup_error = str(exc)
            db.add(frame)
            logger.error(
                "Session %s cleanup failed for frame %s (key=%s, storage=%s): %s",
                sid,
                frame.id,
                frame.s3_key,
                frame.storage_type,
                exc,
            )
            storage_failures.append(f"frame {frame.id}: {exc}")

    for asset in media_assets:
        if not asset.s3_key:
            continue
        try:
            provider = get_storage_provider_by_name(asset.storage_type, settings)
            provider.delete_object(asset.s3_key)
        except StorageError as exc:
            if isinstance(exc, StorageConfigurationError):
                has_config_error = True
            asset.upload_status = "cleanup_failed"
            db.add(asset)
            logger.error(
                "Session %s cleanup failed for media %s (key=%s, storage=%s): %s",
                sid,
                asset.id,
                asset.s3_key,
                asset.storage_type,
                exc,
            )
            storage_failures.append(f"media {asset.id}: {exc}")

    if storage_failures:
        try:
            db.commit()
        except SQLAlchemyError:
            db.rollback()
        raise HTTPException(
            status_code=(
                status.HTTP_503_SERVICE_UNAVAILABLE
                if has_config_error
                else status.HTTP_502_BAD_GATEWAY
            ),
            detail=(
                f"Failed to delete {len(storage_failures)} stored object(s) for session "
                f"'{session_id}'. Database records were preserved so you can retry DELETE."
            ),
        )

    # 4. Single atomic DB transaction in strict FK-safe order
    try:
        obs_ids = list(
            db.scalars(
                select(VisualObservation.id).where(VisualObservation.session_id == sid)
            ).all()
        )
        if obs_ids:
            db.execute(
                delete(observation_evidence_frames).where(
                    observation_evidence_frames.c.observation_id.in_(obs_ids)
                )
            )
            db.execute(delete(VisualObservation).where(VisualObservation.session_id == sid))
        db.execute(delete(VideoFrame).where(VideoFrame.session_id == sid))
        db.execute(delete(VideoAnalysisJob).where(VideoAnalysisJob.session_id == sid))
        db.execute(delete(MediaAsset).where(MediaAsset.session_id == sid))
        db.delete(session)
        db.commit()
    except SQLAlchemyError as exc:
        db.rollback()
        logger.exception("Atomic database deletion failed for session %s", sid)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to delete session records.",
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
    category: str | None = Query(default=None),
    observation_type: str | None = Query(default=None),
    db: ORMSession = Depends(get_db),
) -> list[VisualObservationResponse]:
    _get_session_or_404(db, session_id)
    try:
        items = repo.list_observations(db, str(session_id))
        if category:
            items = [i for i in items if i.category == category]
        if observation_type:
            items = [i for i in items if i.observation_type == observation_type]
        return items
    except RepositoryError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(exc),
        ) from exc


@router.get("/{session_id}/clarifications", response_model=list[ClarificationItemResponse])
def list_clarifications(
    session_id: UUID,
    status_filter: ClarificationStatus | None = Query(default=None, alias="status"),
    db: ORMSession = Depends(get_db),
) -> list[ClarificationItemResponse]:
    _get_session_or_404(db, session_id)
    try:
        return recipe_repo.list_clarifications_ordered(
            db, str(session_id), status=status_filter
        )
    except RepositoryError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(exc),
        ) from exc
