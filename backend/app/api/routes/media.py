from __future__ import annotations

import io
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session as ORMSession

from app.core.config import Settings, get_settings
from app.core.database import generate_uuid, get_db
from app.models import MediaAsset, VideoAnalysisJob
from app.repositories import media_repository as media_repo
from app.repositories import session_repository as session_repo
from app.repositories import video_repository as video_repo
from app.repositories.session_repository import RepositoryError
from sqlalchemy import select
from app.schemas.media import (
    MediaAssetMetadata,
    MediaDownloadUrlResponse,
    MediaUploadCompleteRequest,
    MediaUploadInitiateRequest,
    MediaUploadInitiateResponse,
    MediaUploadTarget,
    normalize_media_type,
)
from app.services.storage_base import (
    ObjectNotFoundError,
    StorageConfigurationError,
    StorageError,
)
from app.services.storage_factory import (
    get_storage_provider,
    get_storage_provider_by_name,
)

router = APIRouter(tags=["media"])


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


def _get_media_or_404(db: ORMSession, media_id: UUID) -> MediaAsset:
    try:
        asset = media_repo.get_media_asset(db, str(media_id))
    except RepositoryError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(exc),
        ) from exc
    if asset is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Media asset '{media_id}' not found",
        )
    return asset


def _translate_storage_error(exc: StorageError) -> HTTPException:
    if isinstance(exc, StorageConfigurationError):
        return HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        )
    if isinstance(exc, ObjectNotFoundError):
        return HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        )
    return HTTPException(
        status_code=status.HTTP_502_BAD_GATEWAY,
        detail=str(exc),
    )


@router.post(
    "/sessions/{session_id}/media/initiate",
    response_model=MediaUploadInitiateResponse,
    status_code=status.HTTP_201_CREATED,
)
def initiate_media_upload(
    session_id: UUID,
    payload: MediaUploadInitiateRequest,
    db: ORMSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> MediaUploadInitiateResponse:
    """Validate file metadata and return an upload target (presigned S3 URL or local PUT)."""
    _ensure_session_exists(db, session_id)

    try:
        normalized_mime = normalize_media_type(payload.file_type, payload.file_name)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc

    if payload.file_size > settings.max_upload_size_bytes:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail=(
                f"File size ({payload.file_size} bytes) exceeds maximum allowed limit "
                f"of {settings.max_upload_size_mb} MB ({settings.max_upload_size_bytes} bytes)."
            ),
        )

    try:
        provider = get_storage_provider(settings)
        media_id = generate_uuid()
        storage_key = provider.build_key(str(session_id), media_id, payload.file_name)
        target = provider.create_upload_target(
            media_id=media_id,
            storage_key=storage_key,
            content_type=normalized_mime,
            file_size=payload.file_size,
        )
    except StorageError as exc:
        raise _translate_storage_error(exc) from exc

    try:
        asset = media_repo.create_media_asset(
            db,
            media_id=media_id,
            session_id=str(session_id),
            file_name=payload.file_name,
            file_type=normalized_mime,
            storage_type=target.storage_type,
            storage_key=target.storage_key,
            file_size=payload.file_size,
            upload_status="pending",
        )
    except RepositoryError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(exc),
        ) from exc

    return MediaUploadInitiateResponse(
        media_asset=MediaAssetMetadata.model_validate(asset),
        upload=MediaUploadTarget(
            upload_url=target.upload_url,
            method=target.method,
            headers=target.headers,
            expires_in=target.expires_in,
            storage_key=target.storage_key,
            storage_type=target.storage_type,  # type: ignore[arg-type]
        ),
    )


@router.put(
    "/media/{media_id}/local-upload",
    response_model=MediaAssetMetadata,
)
async def upload_local_media_bytes(
    media_id: UUID,
    request: Request,
    db: ORMSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> MediaAsset:
    """Accept raw bytes directly for assets initiated under local development storage mode."""
    asset = _get_media_or_404(db, media_id)
    if asset.storage_type != "local":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Direct backend upload is only allowed for assets stored in 'local' mode.",
        )
    if not asset.s3_key:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Media asset is missing a storage key.",
        )

    content_length_hdr = request.headers.get("content-length")
    if content_length_hdr is not None:
        try:
            declared_size = int(content_length_hdr)
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid Content-Length header.",
            ) from exc
        if declared_size > settings.max_upload_size_bytes:
            raise HTTPException(
                status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                detail=f"Upload exceeds maximum allowed size of {settings.max_upload_size_mb} MB.",
            )

    body = await request.body()
    if not body:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Uploaded file body is empty.",
        )
    if len(body) > settings.max_upload_size_bytes:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail=f"Upload exceeds maximum allowed size of {settings.max_upload_size_mb} MB.",
        )

    try:
        provider = get_storage_provider_by_name("local", settings)
        stored_size = provider.save_stream(
            asset.s3_key,
            io.BytesIO(body),
            max_bytes=settings.max_upload_size_bytes,
        )
    except StorageError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc

    try:
        return media_repo.update_media_upload_state(
            db,
            asset,
            upload_status="pending",
            file_size=stored_size,
        )
    except RepositoryError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(exc),
        ) from exc


@router.post(
    "/sessions/{session_id}/media/{media_id}/complete",
    response_model=MediaAssetMetadata,
)
def complete_media_upload(
    session_id: UUID,
    media_id: UUID,
    payload: MediaUploadCompleteRequest | None = None,
    db: ORMSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> MediaAsset:
    """Verify the uploaded object exists in storage before marking the asset 'uploaded'."""
    _ensure_session_exists(db, session_id)
    try:
        asset = media_repo.get_session_media_asset(db, str(session_id), str(media_id))
    except RepositoryError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(exc),
        ) from exc
    if asset is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Media asset '{media_id}' not found in session '{session_id}'",
        )
    if not asset.s3_key:
        media_repo.update_media_upload_state(db, asset, upload_status="failed")
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Media asset has no storage key to verify.",
        )

    try:
        provider = get_storage_provider_by_name(asset.storage_type, settings)
        verified = provider.verify_upload(asset.s3_key)
    except ObjectNotFoundError as exc:
        media_repo.update_media_upload_state(db, asset, upload_status="failed")
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc
    except StorageError as exc:
        raise _translate_storage_error(exc) from exc

    if verified.file_size > settings.max_upload_size_bytes:
        provider.delete_object(asset.s3_key)
        media_repo.update_media_upload_state(db, asset, upload_status="failed")
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail=(
                f"Uploaded object size ({verified.file_size} bytes) exceeds maximum allowed limit "
                f"of {settings.max_upload_size_mb} MB and was removed."
            ),
        )

    if (
        payload is not None
        and payload.expected_file_size is not None
        and verified.file_size != payload.expected_file_size
    ):
        media_repo.update_media_upload_state(db, asset, upload_status="failed")
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                f"Uploaded file size mismatch: expected {payload.expected_file_size} bytes, "
                f"but storage reports {verified.file_size} bytes."
            ),
        )

    try:
        return media_repo.update_media_upload_state(
            db,
            asset,
            upload_status="uploaded",
            file_size=verified.file_size,
        )
    except RepositoryError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(exc),
        ) from exc


@router.get("/sessions/{session_id}/media", response_model=list[MediaAssetMetadata])
def list_session_media(
    session_id: UUID,
    db: ORMSession = Depends(get_db),
) -> list[MediaAsset]:
    _ensure_session_exists(db, session_id)
    try:
        return media_repo.list_media_by_session(db, str(session_id))
    except RepositoryError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(exc),
        ) from exc


@router.get("/media/{media_id}", response_model=MediaAssetMetadata)
def get_media_metadata(
    media_id: UUID,
    db: ORMSession = Depends(get_db),
) -> MediaAsset:
    return _get_media_or_404(db, media_id)


@router.get("/media/{media_id}/download-url", response_model=MediaDownloadUrlResponse)
def get_media_download_url(
    media_id: UUID,
    db: ORMSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> MediaDownloadUrlResponse:
    asset = _get_media_or_404(db, media_id)
    if asset.upload_status != "uploaded":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Media asset '{media_id}' is not ready for playback (status: {asset.upload_status}).",
        )
    if not asset.s3_key:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Media asset is missing a storage key.",
        )

    try:
        provider = get_storage_provider_by_name(asset.storage_type, settings)
        url, expires_in = provider.generate_download_url(
            media_id=asset.id,
            storage_key=asset.s3_key,
            file_name=asset.file_name,
            content_type=asset.file_type,
        )
    except StorageError as exc:
        raise _translate_storage_error(exc) from exc

    return MediaDownloadUrlResponse(
        media_id=UUID(asset.id),
        storage_type=asset.storage_type,
        url=url,
        expires_in=expires_in,
        file_name=asset.file_name,
        file_type=asset.file_type,
    )


@router.get("/media/{media_id}/local-content")
def stream_local_media(
    media_id: UUID,
    db: ORMSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> FileResponse:
    asset = _get_media_or_404(db, media_id)
    if asset.storage_type != "local":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Local streaming endpoint is only available for assets stored in 'local' mode.",
        )
    if not asset.s3_key:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Media asset is missing a storage key.",
        )
    try:
        provider = get_storage_provider_by_name("local", settings)
        path = provider.resolve_local_path(asset.s3_key)
    except StorageError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc
    if not path.is_file():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Stored local media file not found.",
        )
    return FileResponse(
        path=path,
        media_type=asset.file_type,
        filename=asset.file_name,
    )


@router.delete("/media/{media_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_media(
    media_id: UUID,
    db: ORMSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> Response:
    asset = _get_media_or_404(db, media_id)

    # Active-job guard: prevent deleting media while a video analysis job is running
    try:
        active_job = video_repo.get_active_job_for_media(db, asset.id)
    except RepositoryError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(exc),
        ) from exc
    if active_job is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"Cannot delete media '{asset.id}' while video analysis job "
                f"'{active_job.id}' is '{active_job.status}'."
            ),
        )

    # Explicit ordered cleanup of analysis jobs & frame storage objects first
    jobs = list(
        db.scalars(
            select(VideoAnalysisJob).where(VideoAnalysisJob.media_asset_id == asset.id)
        ).all()
    )
    if jobs:
        failures = video_repo.cleanup_jobs_and_artifacts(db, jobs=jobs, settings=settings)
        if failures:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=(
                    f"Failed to delete {len(failures)} extracted frame object(s) from storage. "
                    "Database records were preserved so you can retry DELETE to finish cleanup."
                ),
            )

    # Delete original media object; preserve DB row on storage failure so cleanup is retryable
    if asset.s3_key:
        try:
            provider = get_storage_provider_by_name(asset.storage_type, settings)
            provider.delete_object(asset.s3_key)
        except StorageError as exc:
            media_repo.update_media_upload_state(db, asset, upload_status="cleanup_failed")
            raise _translate_storage_error(exc) from exc

    try:
        media_repo.delete_media_asset(db, asset)
    except RepositoryError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(exc),
        ) from exc
    return Response(status_code=status.HTTP_204_NO_CONTENT)
