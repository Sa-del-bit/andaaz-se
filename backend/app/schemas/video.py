from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.session import (
    TranscriptSegmentResponse,
    VideoFrameResponse,
    VisualObservationResponse,
)

AnalysisMode = Literal["frames_only", "full_analysis"]


class StartVideoAnalysisRequest(BaseModel):
    mode: AnalysisMode = "full_analysis"
    frame_interval_sec: int | None = Field(default=None, ge=1, le=60)
    max_frames: int | None = Field(default=None, ge=1, le=60)
    force_restart: bool = False


class VideoAnalysisJobResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    session_id: UUID
    media_asset_id: UUID
    status: str
    mode: str
    model_id: str | None
    frame_interval_sec: int
    max_frames: int
    frames_extracted: int
    observations_created: int
    error_message: str | None
    created_at: datetime
    updated_at: datetime
    completed_at: datetime | None


class FrameUrlResponse(BaseModel):
    frame_id: UUID
    storage_type: str
    url: str
    expires_in: int | None
    timestamp: float | None
    timestamp_source: str
    timestamp_is_estimated: bool


class ObservationEvidenceResponse(BaseModel):
    observation: VisualObservationResponse
    primary_frame: VideoFrameResponse | None
    supporting_frames: list[VideoFrameResponse]
    linked_transcript_segment: TranscriptSegmentResponse | None
