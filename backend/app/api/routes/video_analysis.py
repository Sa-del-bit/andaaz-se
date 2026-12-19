from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, status
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session as ORMSession

from app.core.config import Settings, get_settings
from app.core.database import SessionLocal, get_db
from app.models import VideoAnalysisJob
from app.pipeline.video_coordinator import run_analysis_job
from app.repositories import media_repository as media_repo
from app.repositories import session_repository as session_repo
from app.repositories import video_repository as video_repo
from app.repositories.session_repository import RepositoryError
from app.schemas.session import (
    TranscriptSegmentResponse,
    VideoFrameResponse,
    VisualObservationResponse,
)
from app.schemas.video import (
    FrameUrlResponse,
    ObservationEvidenceResponse,
    StartVideoAnalysisRequest,
    VideoAnalysisJobResponse,
)
from app.services.bedrock_service import BedrockConfigurationError, BedrockMultimodalService
from app.services.storage_base import ObjectNotFoundError, StorageConfigurationError, StorageError
from app.services.storage_factory import get_storage_provider_by_name

router = APIRouter(tags=["video-intelligence"])


def get_analysis_session_factory():
    """Injectable session factory for background jobs (overridden cleanly in tests)."""
    return SessionLocal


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


def _translate_storage_error(exc: StorageError) -> HTTPException:
    if isinstance(exc, StorageConfigurationError):
        return HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc))
    if isinstance(exc, ObjectNotFoundError):
        return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    return HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc))


@router.post(
    "/sessions/{session_id}/media/{media_id}/analyze",
    response_model=VideoAnalysisJobResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
def start_video_analysis(
    session_id: UUID,
    media_id: UUID,
    background_tasks: BackgroundTasks,
    payload: StartVideoAnalysisRequest | None = None,
    db: ORMSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
    session_factory=Depends(get_analysis_session_factory),
) -> VideoAnalysisJob:
    """Queue a background frame-extraction or full Bedrock multimodal analysis job."""
    _ensure_session_exists(db, session_id)
    req = payload or StartVideoAnalysisRequest()

    asset = media_repo.get_session_media_asset(db, str(session_id), str(media_id))
    if asset is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Media asset '{media_id}' not found in session '{session_id}'",
        )
    if asset.upload_status != "uploaded":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Media asset is not ready for analysis (status: '{asset.upload_status}').",
        )
    if not asset.file_type.lower().startswith("video/"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                f"Video analysis requires a video/* asset (got '{asset.file_type}'). "
                "Use Amazon Transcribe for audio-only recordings."
            ),
        )

    # Active-job protection (even when force_restart=true)
    active = video_repo.get_active_job_for_media(db, asset.id)
    if active is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"Video analysis job '{active.id}' is already running "
                f"(status: '{active.status}'). Wait for completion before starting another."
            ),
        )

    # Completed-job protection unless force_restart=true
    completed = video_repo.get_completed_job_for_media(db, asset.id)
    if completed is not None and not req.force_restart:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"Completed analysis job '{completed.id}' already exists for this video. "
                "Pass force_restart=true to re-analyze and safely replace it."
            ),
        )

    # Pre-flight Bedrock validation for full_analysis (zero fake observations)
    if req.mode == "full_analysis":
        try:
            BedrockMultimodalService.from_settings(settings)
        except BedrockConfigurationError as exc:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=str(exc),
            ) from exc

    interval = req.frame_interval_sec or settings.frame_sample_interval_sec
    max_frames = min(
        req.max_frames or settings.max_frames_per_video,
        settings.max_frames_per_video,
    )

    job = video_repo.create_analysis_job(
        db,
        session_id=str(session_id),
        media_asset_id=asset.id,
        mode=req.mode,
        model_id=settings.bedrock_model_id if req.mode == "full_analysis" else None,
        frame_interval_sec=interval,
        max_frames=max_frames,
    )

    background_tasks.add_task(
        run_analysis_job,
        job.id,
        settings=settings,
        session_factory=session_factory,
        supersede_completed=bool(completed is not None and req.force_restart),
    )
    return job


@router.get(
    "/sessions/{session_id}/analysis-jobs",
    response_model=list[VideoAnalysisJobResponse],
)
def list_session_analysis_jobs(
    session_id: UUID,
    db: ORMSession = Depends(get_db),
) -> list[VideoAnalysisJob]:
    _ensure_session_exists(db, session_id)
    return video_repo.list_analysis_jobs_by_session(db, str(session_id))


@router.get("/analysis-jobs/{job_id}", response_model=VideoAnalysisJobResponse)
def get_analysis_job(
    job_id: UUID,
    session_id: UUID | None = Query(default=None),
    db: ORMSession = Depends(get_db),
) -> VideoAnalysisJob:
    job = video_repo.get_analysis_job(db, str(job_id))
    if job is None or (session_id is not None and job.session_id != str(session_id)):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Video analysis job '{job_id}' not found",
        )
    return job


@router.get("/sessions/{session_id}/frames", response_model=list[VideoFrameResponse])
def list_session_frames(
    session_id: UUID,
    analysis_job_id: UUID | None = Query(default=None),
    media_asset_id: UUID | None = Query(default=None),
    db: ORMSession = Depends(get_db),
) -> list[VideoFrameResponse]:
    _ensure_session_exists(db, session_id)
    frames = video_repo.list_frames_for_session(
        db,
        str(session_id),
        analysis_job_id=str(analysis_job_id) if analysis_job_id else None,
        media_asset_id=str(media_asset_id) if media_asset_id else None,
    )
    return [VideoFrameResponse.model_validate(f) for f in frames]


@router.get("/frames/{frame_id}/url", response_model=FrameUrlResponse)
def get_frame_url(
    frame_id: UUID,
    session_id: UUID | None = Query(default=None),
    db: ORMSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> FrameUrlResponse:
    frame = video_repo.get_frame(db, str(frame_id))
    if frame is None or (session_id is not None and frame.session_id != str(session_id)):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Video frame '{frame_id}' not found",
        )
    if not frame.s3_key:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Video frame has no stored image object.",
        )
    try:
        provider = get_storage_provider_by_name(frame.storage_type, settings)
        url, expires_in = provider.generate_frame_download_url(
            frame_id=frame.id,
            storage_key=frame.s3_key,
        )
    except StorageError as exc:
        raise _translate_storage_error(exc) from exc

    return FrameUrlResponse(
        frame_id=UUID(frame.id),
        storage_type=frame.storage_type,
        url=url,
        expires_in=expires_in,
        timestamp=frame.timestamp,
        timestamp_source=frame.timestamp_source,
        timestamp_is_estimated=frame.timestamp_is_estimated,
    )


@router.get("/frames/{frame_id}/local-content")
def stream_local_frame(
    frame_id: UUID,
    session_id: UUID | None = Query(default=None),
    db: ORMSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> FileResponse:
    frame = video_repo.get_frame(db, str(frame_id))
    if frame is None or (session_id is not None and frame.session_id != str(session_id)):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Video frame '{frame_id}' not found",
        )
    if frame.storage_type != "local" or not frame.s3_key:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Local frame endpoint is only available for frames stored in 'local' mode.",
        )
    try:
        provider = get_storage_provider_by_name("local", settings)
        path = provider.resolve_local_path(frame.s3_key)
    except StorageError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    if not path.is_file():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Frame image not found.")
    return FileResponse(path=path, media_type="image/jpeg")


@router.get("/sessions/{session_id}/estimates", response_model=list[VisualObservationResponse])
def list_gesture_estimates(
    session_id: UUID,
    analysis_job_id: UUID | None = Query(default=None),
    db: ORMSession = Depends(get_db),
) -> list[VisualObservationResponse]:
    _ensure_session_exists(db, session_id)
    obs = video_repo.list_observations_for_session(
        db,
        str(session_id),
        analysis_job_id=str(analysis_job_id) if analysis_job_id else None,
        category="gesture_measurement",
    )
    return [VisualObservationResponse.model_validate(item) for item in obs]


@router.get(
    "/observations/{observation_id}/evidence",
    response_model=ObservationEvidenceResponse,
)
def get_observation_evidence(
    observation_id: UUID,
    session_id: UUID | None = Query(default=None),
    db: ORMSession = Depends(get_db),
) -> ObservationEvidenceResponse:
    obs = video_repo.get_observation_with_evidence(
        db,
        str(observation_id),
        session_id=str(session_id) if session_id else None,
    )
    if obs is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Visual observation '{observation_id}' not found",
        )
    return ObservationEvidenceResponse(
        observation=VisualObservationResponse.model_validate(obs),
        primary_frame=VideoFrameResponse.model_validate(obs.frame) if obs.frame else None,
        supporting_frames=[
            VideoFrameResponse.model_validate(f) for f in obs.supporting_frames
        ],
        linked_transcript_segment=(
            TranscriptSegmentResponse.model_validate(obs.transcript_segment)
            if obs.transcript_segment
            else None
        ),
    )
