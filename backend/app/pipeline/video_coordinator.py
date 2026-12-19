from __future__ import annotations

from collections.abc import Callable
import logging
from pathlib import Path
import shutil

from sqlalchemy import select
from sqlalchemy.orm import Session as ORMSession

from app.core.config import Settings
from app.models import (
    MediaAsset,
    TranscriptSegment,
    VideoAnalysisJob,
    VideoFrame,
    VisualObservation,
)
from app.pipeline.aligner import align_frames_with_transcripts
from app.pipeline.frame_extractor import FrameExtractionError, extract_key_frames
from app.pipeline.gesture_estimator import estimate_gestures_for_batch
from app.pipeline.readiness_detector import detect_readiness_for_batch
from app.repositories import video_repository as video_repo
from app.services.bedrock_service import (
    BedrockError,
    BedrockMultimodalService,
    BedrockObservationItem,
)
from app.services.storage_base import StorageError, StorageProvider
from app.services.storage_factory import (
    get_storage_provider,
    get_storage_provider_by_name,
)

logger = logging.getLogger(__name__)


class _JobAbortedError(Exception):
    """Raised when a job or its parent media asset is no longer active."""


def recover_stale_active_jobs(session_factory: Callable[[], ORMSession]) -> int:
    """Mark jobs stranded by an unclean backend restart as failed on startup."""
    db = session_factory()
    try:
        stale = video_repo.list_stale_active_jobs(db)
        for job in stale:
            video_repo.transition_job_status(
                db,
                job,
                "failed",
                error_message="Interrupted by backend restart; retry or force_restart to rerun.",
            )
        return len(stale)
    finally:
        db.close()


def _verify_job_still_active(db: ORMSession, job_id: str, media_asset_id: str) -> None:
    db.expire_all()
    job = video_repo.get_analysis_job(db, job_id)
    if job is None or job.status not in video_repo.ACTIVE_JOB_STATUSES:
        raise _JobAbortedError("Analysis job is no longer active.")
    asset = db.scalars(select(MediaAsset).where(MediaAsset.id == media_asset_id)).first()
    if asset is None or asset.upload_status != "uploaded":
        raise _JobAbortedError("Parent media asset was removed or is no longer available.")


def _cleanup_stored_keys(provider: StorageProvider, keys: list[str]) -> list[tuple[str, str]]:
    failures: list[tuple[str, str]] = []
    for key in keys:
        try:
            provider.delete_object(key)
        except StorageError as exc:
            logger.warning("Failed to clean up partial frame object %s: %s", key, exc)
            failures.append((key, str(exc)))
    return failures


def _build_observation_row(
    *,
    job: VideoAnalysisJob,
    item: BedrockObservationItem,
    frames_by_id: dict[str, VideoFrame],
    source_label: str,
) -> VisualObservation:
    primary_frame = frames_by_id[item.primary_frame_id]
    supporting = [frames_by_id[fid] for fid in item.supporting_frame_ids if fid in frames_by_id]
    return VisualObservation(
        session_id=job.session_id,
        frame_id=primary_frame.id,
        media_asset_id=job.media_asset_id,
        analysis_job_id=job.id,
        transcript_segment_id=item.transcript_segment_id,
        category=item.category,
        observation_type=item.observation_type,
        description=item.description,
        confidence=item.confidence,
        evidence_timestamp=primary_frame.timestamp,
        evidence_timestamp_source=primary_frame.timestamp_source,
        metadata_json={
            "evidence_modality": item.evidence_modality,
            "is_uncertain": item.is_uncertain,
            "observed_utensil": item.observed_utensil,
            "observed_action": item.observed_action,
            "estimation_method": item.estimation_method,
            "estimated_min": item.estimated_min,
            "estimated_max": item.estimated_max,
            "unit": item.unit,
            "conflicts_with_transcript": item.conflicts_with_transcript,
            "conflict_note": item.conflict_note,
        },
        source=source_label,
        supporting_frames=supporting,
    )


def run_analysis_job(
    job_id: str,
    *,
    settings: Settings,
    session_factory: Callable[[], ORMSession],
    storage_factory: Callable[[Settings], StorageProvider] = get_storage_provider,
    source_storage_factory: Callable[[str, Settings], StorageProvider] = get_storage_provider_by_name,
    bedrock_factory: Callable[[Settings], BedrockMultimodalService] = BedrockMultimodalService.from_settings,
    supersede_completed: bool = False,
    simulate_missing_pts: bool = False,
) -> None:
    """Worker-independent coordinator for Phase 4 video intelligence jobs.

    Always opens a dedicated DB session via `session_factory()`, enforces active-state
    checks before writes, cleans temp files in `finally`, cleans partial frames on
    failure, and preserves any previously completed job if a force_restart fails.
    """
    db = session_factory()
    temp_dir = Path(settings.temp_media_dir) / f"analysis_{job_id}"
    written_frame_keys: list[str] = []
    frame_storage: StorageProvider | None = None
    persisted_frame_rows: list[VideoFrame] = []

    try:
        job = video_repo.get_analysis_job(db, job_id)
        if job is None or job.status != "queued":
            return

        asset = db.scalars(select(MediaAsset).where(MediaAsset.id == job.media_asset_id)).first()
        if asset is None or not asset.s3_key or asset.upload_status != "uploaded":
            video_repo.transition_job_status(
                db,
                job,
                "failed",
                error_message="Source video asset is missing or not uploaded.",
            )
            return

        # Keep reference to prior completed jobs to clean up ONLY after this job succeeds
        prior_completed_jobs = (
            list(
                db.scalars(
                    select(VideoAnalysisJob).where(
                        VideoAnalysisJob.media_asset_id == job.media_asset_id,
                        VideoAnalysisJob.status == "completed",
                        VideoAnalysisJob.id != job.id,
                    )
                ).all()
            )
            if supersede_completed
            else []
        )

        # Transition: queued -> extracting_frames
        video_repo.transition_job_status(db, job, "extracting_frames")

        # Download source video to temp directory (never loads full video into RAM)
        temp_dir.mkdir(parents=True, exist_ok=True)
        suffix = Path(asset.file_name).suffix or ".mp4"
        local_video_path = temp_dir / f"source{suffix}"

        source_provider = source_storage_factory(asset.storage_type, settings)
        frame_storage = storage_factory(settings)
        source_provider.download_to_file(asset.s3_key, local_video_path)

        # Load aligned original transcript timestamps (if already transcribed)
        transcript_segments = list(
            db.scalars(
                select(TranscriptSegment)
                .where(
                    TranscriptSegment.session_id == job.session_id,
                    TranscriptSegment.source.in_(["original_media", "transcribe"]),
                )
                .order_by(TranscriptSegment.start_time.asc())
            ).all()
        )
        transcript_midpoints = [
            (seg.start_time + seg.end_time) / 2.0 for seg in transcript_segments
        ]

        # Extract capped key frames with explicit timestamp provenance
        extracted = extract_key_frames(
            local_video_path,
            interval_sec=job.frame_interval_sec,
            max_frames=job.max_frames,
            max_dimension=settings.frame_max_dimension,
            jpeg_quality=settings.frame_jpeg_quality,
            blur_threshold=settings.frame_blur_threshold,
            transcript_timestamps=transcript_midpoints,
            simulate_missing_pts=simulate_missing_pts,
        )

        # Persist frames via storage abstraction with active-state write guards
        frame_bytes_by_id: dict[str, bytes] = {}
        for idx, ef in enumerate(extracted):
            _verify_job_still_active(db, job.id, asset.id)
            frame_key = frame_storage.build_frame_key(job.session_id, job.id, idx)
            written_size = frame_storage.put_bytes(frame_key, ef.jpeg_bytes, "image/jpeg")
            written_frame_keys.append(frame_key)

            frame_row = VideoFrame(
                session_id=job.session_id,
                media_asset_id=job.media_asset_id,
                analysis_job_id=job.id,
                frame_index=ef.frame_index,
                timestamp=ef.timestamp,
                timestamp_source=ef.timestamp_source,
                timestamp_is_estimated=ef.timestamp_is_estimated,
                s3_key=frame_key,
                storage_type=frame_storage.provider_name,
                width=ef.width,
                height=ef.height,
                file_size=written_size,
                blur_score=ef.blur_score,
                selection_reason=ef.selection_reason,
                processing_status="extracted" if job.mode == "frames_only" else "pending",
                cleanup_status="none",
            )
            db.add(frame_row)
            db.flush()
            persisted_frame_rows.append(frame_row)
            frame_bytes_by_id[frame_row.id] = ef.jpeg_bytes

        db.commit()
        for row in persisted_frame_rows:
            db.refresh(row)

        if job.mode == "frames_only":
            _verify_job_still_active(db, job.id, asset.id)
            video_repo.transition_job_status(
                db,
                job,
                "completed",
                frames_extracted=len(persisted_frame_rows),
                observations_created=0,
            )
        else:
            # Transition: extracting_frames -> analyzing
            video_repo.transition_job_status(
                db,
                job,
                "analyzing",
                frames_extracted=len(persisted_frame_rows),
            )

            bedrock = bedrock_factory(settings)
            contexts = align_frames_with_transcripts(
                persisted_frame_rows,
                transcript_segments,
                window_sec=settings.frame_alignment_window_sec,
            )
            allowed_segment_ids = {seg.id for seg in transcript_segments}
            frames_by_id = {row.id: row for row in persisted_frame_rows}

            batch_size = max(1, settings.frame_batch_size)
            new_observations: list[VisualObservation] = []

            for start in range(0, len(contexts), batch_size):
                _verify_job_still_active(db, job.id, asset.id)
                batch_ctx = contexts[start : start + batch_size]
                batch_images = [
                    (ctx.frame_id, frame_bytes_by_id[ctx.frame_id]) for ctx in batch_ctx
                ]

                gesture_items, g_rejected = estimate_gestures_for_batch(
                    bedrock=bedrock,
                    contexts=batch_ctx,
                    frame_images=batch_images,
                    allowed_segment_ids=allowed_segment_ids,
                )
                for msg in g_rejected:
                    logger.info("Job %s gesture item rejected: %s", job.id, msg)

                readiness_items, r_rejected = detect_readiness_for_batch(
                    bedrock=bedrock,
                    contexts=batch_ctx,
                    frame_images=batch_images,
                    allowed_segment_ids=allowed_segment_ids,
                )
                for msg in r_rejected:
                    logger.info("Job %s readiness item rejected: %s", job.id, msg)

                for item in gesture_items:
                    new_observations.append(
                        _build_observation_row(
                            job=job,
                            item=item,
                            frames_by_id=frames_by_id,
                            source_label="bedrock_gesture_estimator",
                        )
                    )
                for item in readiness_items:
                    new_observations.append(
                        _build_observation_row(
                            job=job,
                            item=item,
                            frames_by_id=frames_by_id,
                            source_label="bedrock_readiness_detector",
                        )
                    )

            # Atomic completion: persist observations + mark frames processed + completed in ONE commit
            _verify_job_still_active(db, job.id, asset.id)
            for row in persisted_frame_rows:
                row.processing_status = "processed"
                db.add(row)
            for obs in new_observations:
                db.add(obs)
            video_repo.transition_job_status(
                db,
                job,
                "completed",
                frames_extracted=len(persisted_frame_rows),
                observations_created=len(new_observations),
                commit=False,
            )
            db.commit()

        # Safe superseding cleanup ONLY AFTER new job has fully committed as completed
        if prior_completed_jobs:
            prior_ids = [pj.id for pj in prior_completed_jobs]
            cleanup_failures = video_repo.cleanup_jobs_and_artifacts(
                db,
                jobs=prior_completed_jobs,
                settings=settings,
                storage_provider_override=frame_storage,
            )
            if cleanup_failures:
                for failed_frame_id, err_msg in cleanup_failures:
                    logger.warning(
                        "Post-completion cleanup failed after job %s superseded %s: "
                        "frame_id=%s error=%s (retained with cleanup_status='failed' for retry)",
                        job.id,
                        prior_ids,
                        failed_frame_id,
                        err_msg,
                    )

    except (_JobAbortedError, FrameExtractionError, BedrockError, StorageError) as exc:
        db.rollback()
        _handle_job_failure(
            db,
            job_id=job_id,
            error_message=str(exc),
            frame_storage=frame_storage,
            persisted_frame_rows=persisted_frame_rows,
            written_frame_keys=written_frame_keys,
        )
    except Exception as exc:
        logger.exception("Unexpected error in video analysis job %s", job_id)
        db.rollback()
        _handle_job_failure(
            db,
            job_id=job_id,
            error_message=f"Unexpected analysis error: {exc}",
            frame_storage=frame_storage,
            persisted_frame_rows=persisted_frame_rows,
            written_frame_keys=written_frame_keys,
        )
    finally:
        if temp_dir.exists():
            shutil.rmtree(temp_dir, ignore_errors=True)
        db.close()


def _handle_job_failure(
    db: ORMSession,
    *,
    job_id: str,
    error_message: str,
    frame_storage: StorageProvider | None,
    persisted_frame_rows: list[VideoFrame],
    written_frame_keys: list[str],
) -> None:
    """Clean up partially created frame objects & DB rows, then mark job failed."""
    try:
        # Attempt to clean up persisted frame rows + storage objects
        if persisted_frame_rows and frame_storage is not None:
            for row in persisted_frame_rows:
                try:
                    if row.s3_key:
                        frame_storage.delete_object(row.s3_key)
                    fresh = video_repo.get_frame(db, row.id)
                    if fresh is not None:
                        db.delete(fresh)
                        db.commit()
                except StorageError as del_exc:
                    db.rollback()
                    fresh = video_repo.get_frame(db, row.id)
                    if fresh is not None:
                        fresh.cleanup_status = "failed"
                        fresh.cleanup_error = str(del_exc)
                        db.add(fresh)
                        db.commit()
        elif written_frame_keys and frame_storage is not None:
            _cleanup_stored_keys(frame_storage, written_frame_keys)

        job = video_repo.get_analysis_job(db, job_id)
        if job is not None and job.status in video_repo.ACTIVE_JOB_STATUSES:
            video_repo.transition_job_status(
                db,
                job,
                "failed",
                error_message=error_message[:1000],
            )
    except Exception:
        db.rollback()
        logger.exception("Error during failure cleanup for job %s", job_id)
