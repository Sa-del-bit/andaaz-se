from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session as ORMSession

from app.core.config import Settings, get_settings
from app.core.database import get_db
from app.models import MediaAsset, TranscriptionJob
from app.repositories import media_repository as media_repo
from app.repositories import note_repository as note_repo
from app.repositories import session_repository as session_repo
from app.repositories import transcription_repository as tx_repo
from app.repositories.session_repository import RepositoryError
from app.schemas.session import (
    TranscriptSegmentResponse,
    UserNoteResponse,
    VisualObservationResponse,
)
from app.schemas.transcription import (
    SessionSourcesResponse,
    StartTranscriptionRequest,
    TranscriptionJobResponse,
)
from app.services.transcribe_service import (
    TranscribeConfigurationError,
    TranscribeError,
    TranscribeMediaError,
    TranscribeService,
    build_unique_job_name,
    parse_transcribe_output,
    resolve_transcribe_media_format,
)

router = APIRouter(tags=["transcriptions"])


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


def _get_job_or_404(
    db: ORMSession,
    job_id: UUID,
    session_id: UUID | None = None,
) -> TranscriptionJob:
    try:
        job = tx_repo.get_transcription_job(db, str(job_id))
    except RepositoryError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(exc),
        ) from exc
    if job is None or (session_id is not None and job.session_id != str(session_id)):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Transcription job '{job_id}' not found",
        )
    return job


def _translate_transcribe_error(exc: TranscribeError) -> HTTPException:
    if isinstance(exc, TranscribeConfigurationError):
        return HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        )
    if isinstance(exc, TranscribeMediaError):
        return HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        )
    return HTTPException(
        status_code=status.HTTP_502_BAD_GATEWAY,
        detail=str(exc),
    )


def get_transcribe_service(settings: Settings = Depends(get_settings)) -> TranscribeService:
    """Dependency factory returning a real boto3-backed TranscribeService."""
    try:
        return TranscribeService.from_settings(settings)
    except TranscribeError as exc:
        raise _translate_transcribe_error(exc) from exc


def start_transcription_for_asset(
    *,
    db: ORMSession,
    settings: Settings,
    asset: MediaAsset,
    source_type: str,
    language_code: str | None = None,
    identify_language: bool | None = None,
    force_restart: bool = False,
    service: TranscribeService | None = None,
) -> TranscriptionJob:
    """Validate media eligibility, prevent duplicate jobs, and start AWS Transcribe."""
    if asset.upload_status != "uploaded":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                f"Media asset '{asset.id}' is not ready for transcription "
                f"(status: '{asset.upload_status}')."
            ),
        )

    if asset.storage_type != "s3" or not asset.s3_key:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                "Amazon Transcribe requires media stored in Amazon S3. "
                "This asset is stored in local development mode; no fake transcript will be generated."
            ),
        )

    if not settings.s3_bucket_name:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="S3_BUCKET_NAME is not configured. Cannot submit Amazon Transcribe job.",
        )

    if not force_restart:
        existing = tx_repo.get_existing_job_for_media(db, asset.id)
        if existing is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    f"Transcription job '{existing.id}' already exists for this media "
                    f"(status: '{existing.status}'). Refresh that job or pass force_restart=true."
                ),
            )

    try:
        media_format = resolve_transcribe_media_format(asset.file_type, asset.file_name)
    except TranscribeError as exc:
        raise _translate_transcribe_error(exc) from exc

    tx_service = service
    if tx_service is None:
        try:
            tx_service = TranscribeService.from_settings(settings)
        except TranscribeError as exc:
            raise _translate_transcribe_error(exc) from exc

    effective_identify = (
        settings.transcribe_identify_language
        if identify_language is None
        else identify_language
    )
    effective_lang = (
        None if effective_identify else (language_code or settings.transcribe_language_code)
    )
    job_name = build_unique_job_name(asset.session_id, asset.id, source_type)
    media_uri = f"s3://{settings.s3_bucket_name}/{asset.s3_key}"
    output_key = tx_service.build_output_key(asset.session_id, job_name)

    try:
        started = tx_service.start_job(
            job_name=job_name,
            media_uri=media_uri,
            media_format=media_format,
            language_code=effective_lang,
            identify_language=effective_identify,
            language_options=settings.transcribe_language_option_list if effective_identify else None,
            output_key=output_key,
        )
    except TranscribeError as exc:
        raise _translate_transcribe_error(exc) from exc

    try:
        job = tx_repo.create_transcription_job(
            db,
            session_id=asset.session_id,
            media_asset_id=asset.id,
            job_name=job_name,
            source_type=source_type,
            status=started.status,
            language_code=effective_lang,
            identify_language=effective_identify,
            detected_language=started.detected_language,
            transcript_s3_key=output_key,
        )
        if source_type == "audio_note":
            note_repo.link_notes_by_media_asset(db, asset.id, job.id)
        return job
    except RepositoryError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(exc),
        ) from exc


@router.post(
    "/sessions/{session_id}/media/{media_id}/transcribe",
    response_model=TranscriptionJobResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
def start_media_transcription(
    session_id: UUID,
    media_id: UUID,
    payload: StartTranscriptionRequest | None = None,
    db: ORMSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> TranscriptionJob:
    """Start an asynchronous Amazon Transcribe job for an uploaded S3 media asset."""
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

    req = payload or StartTranscriptionRequest()
    return start_transcription_for_asset(
        db=db,
        settings=settings,
        asset=asset,
        source_type=req.source_type,
        language_code=req.language_code,
        identify_language=req.identify_language,
        force_restart=req.force_restart,
    )


@router.get(
    "/sessions/{session_id}/transcriptions",
    response_model=list[TranscriptionJobResponse],
)
def list_session_transcriptions(
    session_id: UUID,
    source_type: str | None = Query(default=None),
    db: ORMSession = Depends(get_db),
) -> list[TranscriptionJob]:
    """List transcription jobs for a session (optionally filtered by source_type)."""
    _ensure_session_exists(db, session_id)
    try:
        return tx_repo.list_transcription_jobs_by_session(
            db, str(session_id), source_type=source_type
        )
    except RepositoryError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(exc),
        ) from exc


@router.get("/transcriptions/{job_id}", response_model=TranscriptionJobResponse)
def get_transcription_job_status(
    job_id: UUID,
    session_id: UUID | None = Query(default=None),
    db: ORMSession = Depends(get_db),
) -> TranscriptionJob:
    """Return stored transcription job metadata without creating a new AWS job."""
    return _get_job_or_404(db, job_id, session_id=session_id)


@router.post("/transcriptions/{job_id}/refresh", response_model=TranscriptionJobResponse)
def refresh_transcription_job(
    job_id: UUID,
    session_id: UUID | None = Query(default=None),
    db: ORMSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> TranscriptionJob:
    """Poll Amazon Transcribe for status updates and persist segments when completed."""
    job = _get_job_or_404(db, job_id, session_id=session_id)
    if job.status in {"completed", "failed"}:
        return job

    try:
        tx_service = TranscribeService.from_settings(settings)
        status_res = tx_service.get_job_status(job.job_name)
    except TranscribeError as exc:
        raise _translate_transcribe_error(exc) from exc

    if status_res.status == "failed":
        return tx_repo.update_transcription_job_status(
            db,
            job,
            status="failed",
            detected_language=status_res.detected_language,
            error_message=status_res.failure_reason or "Amazon Transcribe job failed.",
        )

    if status_res.status == "completed":
        try:
            raw_json = tx_service.fetch_transcript_json(
                transcript_s3_key=job.transcript_s3_key,
                transcript_uri=status_res.transcript_uri,
            )
            parsed = parse_transcribe_output(raw_json)
            updated_job, _ = tx_repo.save_completed_transcript(
                db,
                job,
                parsed,
                detected_language=status_res.detected_language,
            )
            if updated_job.source_type == "audio_note" and parsed.full_text:
                note_repo.sync_note_content_for_job(db, updated_job.id, parsed.full_text)
            return updated_job
        except TranscribeError as exc:
            raise _translate_transcribe_error(exc) from exc
        except RepositoryError as exc:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=str(exc),
            ) from exc

    return tx_repo.update_transcription_job_status(
        db,
        job,
        status=status_res.status,
        detected_language=status_res.detected_language,
    )


@router.get(
    "/sessions/{session_id}/transcripts",
    response_model=list[TranscriptSegmentResponse],
)
def list_session_transcript_segments(
    session_id: UUID,
    source: str | None = Query(default=None),
    media_asset_id: UUID | None = Query(default=None),
    transcription_job_id: UUID | None = Query(default=None),
    db: ORMSession = Depends(get_db),
) -> list[TranscriptSegmentResponse]:
    """Return ordered timestamped transcript segments, optionally filtered by provenance."""
    _ensure_session_exists(db, session_id)
    try:
        return tx_repo.list_transcript_segments(
            db,
            str(session_id),
            source=source,
            media_asset_id=str(media_asset_id) if media_asset_id else None,
            transcription_job_id=str(transcription_job_id) if transcription_job_id else None,
        )
    except RepositoryError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(exc),
        ) from exc


@router.get("/sessions/{session_id}/sources", response_model=SessionSourcesResponse)
def get_session_sources(
    session_id: UUID,
    db: ORMSession = Depends(get_db),
) -> SessionSourcesResponse:
    """Return every session source category separately so disagreements are never hidden."""
    _ensure_session_exists(db, session_id)
    sid = str(session_id)
    try:
        all_segments = tx_repo.list_transcript_segments(db, sid)
        all_notes = session_repo.list_notes(db, sid)
        observations = session_repo.list_observations(db, sid)
        jobs = tx_repo.list_transcription_jobs_by_session(db, sid)
    except RepositoryError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(exc),
        ) from exc

    return SessionSourcesResponse(
        session_id=session_id,
        original_transcripts=[
            TranscriptSegmentResponse.model_validate(seg)
            for seg in all_segments
            if seg.source in {"original_media", "transcribe"}
        ],
        audio_note_transcripts=[
            TranscriptSegmentResponse.model_validate(seg)
            for seg in all_segments
            if seg.source == "audio_note"
        ],
        audio_notes=[
            UserNoteResponse.model_validate(note)
            for note in all_notes
            if note.input_type == "audio"
        ],
        typed_notes=[
            UserNoteResponse.model_validate(note)
            for note in all_notes
            if note.input_type == "text"
        ],
        visual_observations=[
            VisualObservationResponse.model_validate(obs) for obs in observations
        ],
        transcription_jobs=[TranscriptionJobResponse.model_validate(j) for j in jobs],
    )
