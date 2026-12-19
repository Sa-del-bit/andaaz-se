from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

SessionStatus = Literal[
    "created",
    "uploading",
    "processing",
    "awaiting_clarification",
    "completed",
    "failed",
]

NoteInputType = Literal["text", "audio"]


class SessionCreate(BaseModel):
    title: str = Field(..., min_length=1, max_length=255)
    status: SessionStatus = "created"

    @field_validator("title")
    @classmethod
    def strip_title(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("title must not be empty or whitespace")
        return cleaned


class SessionUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=255)
    status: SessionStatus | None = None

    @field_validator("title")
    @classmethod
    def strip_title(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("title must not be empty or whitespace")
        return cleaned

    @model_validator(mode="after")
    def require_at_least_one_field(self) -> SessionUpdate:
        if self.title is None and self.status is None:
            raise ValueError("Provide at least one field to update: 'title' or 'status'")
        return self


class SessionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    title: str
    status: str
    created_at: datetime
    updated_at: datetime


class MediaAssetResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    session_id: UUID
    file_name: str
    file_type: str
    storage_type: str
    s3_key: str | None
    file_size: int | None
    upload_status: str
    created_at: datetime


class TranscriptSegmentResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    session_id: UUID
    media_asset_id: UUID | None = None
    transcription_job_id: UUID | None = None
    start_time: float
    end_time: float
    text: str
    confidence: float | None
    speaker: str | None
    language: str | None = None
    source: str
    created_at: datetime | None = None


class VideoFrameResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    session_id: UUID
    media_asset_id: UUID | None = None
    analysis_job_id: UUID | None = None
    frame_index: int = 0
    timestamp: float | None = None
    timestamp_source: str = "unavailable"
    timestamp_is_estimated: bool = True
    s3_key: str | None
    storage_type: str = "local"
    width: int | None = None
    height: int | None = None
    file_size: int | None = None
    blur_score: float | None = None
    selection_reason: str | None = None
    processing_status: str
    cleanup_status: str = "none"
    cleanup_error: str | None = None
    created_at: datetime | None = None


class VisualObservationResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    session_id: UUID
    frame_id: UUID
    media_asset_id: UUID | None = None
    analysis_job_id: UUID | None = None
    transcript_segment_id: UUID | None = None
    category: str | None = None
    observation_type: str
    description: str
    confidence: float | None
    evidence_timestamp: float | None
    evidence_timestamp_source: str = "unavailable"
    metadata_json: dict[str, Any] | None = None
    supporting_frame_ids: list[UUID] = Field(default_factory=list)
    source: str
    created_at: datetime | None = None


class UserNoteCreate(BaseModel):
    input_type: NoteInputType
    note_type: str | None = Field(default=None, max_length=50)
    content: str | None = None
    original_audio_s3_key: str | None = Field(default=None, max_length=512)

    @field_validator("content")
    @classmethod
    def normalize_content(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned if cleaned else None

    @field_validator("original_audio_s3_key")
    @classmethod
    def normalize_s3_key(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned if cleaned else None

    @model_validator(mode="after")
    def validate_note_payload(self) -> UserNoteCreate:
        if self.input_type == "text" and not self.content:
            raise ValueError("content is required for text notes")
        if self.input_type == "audio" and not (self.original_audio_s3_key or self.content):
            raise ValueError(
                "audio notes require 'original_audio_s3_key' or transcribed 'content'"
            )
        return self


class UserNoteResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    session_id: UUID
    media_asset_id: UUID | None = None
    transcription_job_id: UUID | None = None
    input_type: str
    note_type: str | None = None
    source: str = "user_typed"
    content: str | None
    original_audio_s3_key: str | None
    created_at: datetime
    updated_at: datetime | None = None


class ClarificationItemResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    session_id: UUID
    synthesis_job_id: UUID | None = None
    category: str | None = None
    field_reference: str | None = None
    evidence_refs: list[dict[str, Any]] | None = None
    question: str
    suggested_value: str | None
    user_response: str | None
    status: str
    source: str
    created_at: datetime | None = None
    updated_at: datetime | None = None


class RecipeResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    session_id: UUID
    synthesis_job_id: UUID | None = None
    title: str
    description: str | None
    servings_text: str | None = None
    servings_source_refs: list[dict[str, Any]] | None = None
    status: str = "draft"
    version: int = 1
    model_id: str | None = None
    source_summary: dict[str, Any] | None = None
    ingredients: list[dict[str, Any]]
    preparation_steps: list[dict[str, Any]]
    cooking_steps: list[dict[str, Any]]
    cooking_cues: list[dict[str, Any]]
    uncertainties: list[dict[str, Any]]
    created_at: datetime
    updated_at: datetime


class SessionDetailResponse(SessionResponse):
    media_assets: list[MediaAssetResponse] = Field(default_factory=list)
    transcript_segments: list[TranscriptSegmentResponse] = Field(default_factory=list)
    video_frames: list[VideoFrameResponse] = Field(default_factory=list)
    visual_observations: list[VisualObservationResponse] = Field(default_factory=list)
    notes: list[UserNoteResponse] = Field(default_factory=list)
    clarifications: list[ClarificationItemResponse] = Field(default_factory=list)
    recipes: list[RecipeResponse] = Field(default_factory=list)
