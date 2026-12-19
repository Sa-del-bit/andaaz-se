from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.schemas.session import (
    TranscriptSegmentResponse,
    UserNoteResponse,
    VisualObservationResponse,
)

TranscriptionSourceType = Literal["original_media", "audio_note"]
TranscriptionJobStatus = Literal["queued", "in_progress", "completed", "failed"]
NoteTypeCategory = Literal["ingredient", "tip", "correction", "observation", "general"]


class StartTranscriptionRequest(BaseModel):
    language_code: str | None = Field(default=None, max_length=32)
    identify_language: bool | None = None
    source_type: TranscriptionSourceType = "original_media"
    force_restart: bool = False

    @field_validator("language_code")
    @classmethod
    def clean_language(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned if cleaned else None


class TranscriptionJobResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    session_id: UUID
    media_asset_id: UUID
    job_name: str
    source_type: str
    status: str
    language_code: str | None
    identify_language: bool
    detected_language: str | None
    transcript_s3_key: str | None
    full_text: str | None
    error_message: str | None
    created_at: datetime
    updated_at: datetime
    completed_at: datetime | None


class AudioNoteCreateRequest(BaseModel):
    media_asset_id: UUID
    note_type: NoteTypeCategory | None = "observation"
    content: str | None = None
    start_transcription: bool = False
    language_code: str | None = Field(default=None, max_length=32)
    identify_language: bool | None = None

    @field_validator("content")
    @classmethod
    def clean_content(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned if cleaned else None


class SessionSourcesResponse(BaseModel):
    """Source-aware view keeping every provenance category strictly separated."""

    session_id: UUID
    original_transcripts: list[TranscriptSegmentResponse]
    audio_note_transcripts: list[TranscriptSegmentResponse]
    audio_notes: list[UserNoteResponse]
    typed_notes: list[UserNoteResponse]
    visual_observations: list[VisualObservationResponse]
    transcription_jobs: list[TranscriptionJobResponse]
