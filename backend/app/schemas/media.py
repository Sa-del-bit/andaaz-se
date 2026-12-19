from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

UploadStatus = Literal["pending", "uploaded", "failed"]

MIME_ALIASES: dict[str, str] = {
    "audio/mpeg": "audio/mpeg",
    "audio/mp3": "audio/mpeg",
    "audio/wav": "audio/wav",
    "audio/x-wav": "audio/wav",
    "audio/wave": "audio/wav",
    "audio/mp4": "audio/mp4",
    "audio/x-m4a": "audio/mp4",
    "audio/m4a": "audio/mp4",
    "audio/webm": "audio/webm",
    "video/mp4": "video/mp4",
    "video/webm": "video/webm",
}

ALLOWED_EXTENSIONS: dict[str, str] = {
    ".mp3": "audio/mpeg",
    ".wav": "audio/wav",
    ".m4a": "audio/mp4",
    ".mp4": "video/mp4",
    ".webm": "video/webm",
}

SUPPORTED_FORMATS_LABEL = "MP3, WAV, M4A, MP4, WebM"


def normalize_media_type(file_type: str, file_name: str | None = None) -> str:
    """Normalize browser MIME types (stripping codec parameters) and validate allow-list."""
    base_mime = file_type.split(";", 1)[0].strip().lower()
    if base_mime in MIME_ALIASES:
        return MIME_ALIASES[base_mime]
    if base_mime in {"", "application/octet-stream"} and file_name:
        ext = Path(file_name).suffix.lower()
        if ext in ALLOWED_EXTENSIONS:
            return ALLOWED_EXTENSIONS[ext]
    raise ValueError(
        f"Unsupported media type '{file_type}'. Allowed formats: {SUPPORTED_FORMATS_LABEL}."
    )


class MediaUploadInitiateRequest(BaseModel):
    file_name: str = Field(..., min_length=1, max_length=255)
    file_type: str = Field(..., min_length=1, max_length=100)
    file_size: int = Field(..., gt=0)

    @field_validator("file_name")
    @classmethod
    def validate_file_name(cls, value: str) -> str:
        cleaned = Path(value).name.strip()
        if not cleaned:
            raise ValueError("file_name must not be empty")
        return cleaned

    @field_validator("file_type")
    @classmethod
    def validate_file_type(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("file_type must not be empty")
        return cleaned


class MediaUploadTarget(BaseModel):
    upload_url: str
    method: str
    headers: dict[str, str]
    expires_in: int | None
    storage_key: str
    storage_type: Literal["local", "s3"]


class MediaAssetMetadata(BaseModel):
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


class MediaUploadInitiateResponse(BaseModel):
    media_asset: MediaAssetMetadata
    upload: MediaUploadTarget


class MediaUploadCompleteRequest(BaseModel):
    expected_file_size: int | None = Field(default=None, gt=0)


class MediaDownloadUrlResponse(BaseModel):
    media_id: UUID
    storage_type: str
    url: str
    expires_in: int | None
    file_name: str
    file_type: str
