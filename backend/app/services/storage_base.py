from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path
import re
from typing import BinaryIO


class StorageError(Exception):
    """Base error raised by storage providers."""


class StorageConfigurationError(StorageError):
    """Raised when a storage provider is misconfigured or missing credentials."""


class ObjectNotFoundError(StorageError):
    """Raised when a referenced storage object does not exist."""


@dataclass(frozen=True)
class UploadTarget:
    """Instructions returned to the client to upload a media object."""

    upload_url: str
    method: str
    headers: dict[str, str]
    expires_in: int | None
    storage_key: str
    storage_type: str


@dataclass(frozen=True)
class VerifiedObject:
    """Metadata verified directly against the underlying storage backend."""

    storage_key: str
    file_size: int
    content_type: str | None = None
    etag: str | None = None


_UNSAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9._-]+")


def sanitize_filename(file_name: str) -> str:
    """Strip directory components and unsafe characters from a user-supplied filename."""
    base = Path(file_name).name.strip()
    if not base:
        return "media_file"
    cleaned = _UNSAFE_FILENAME_RE.sub("_", base).strip("._")
    if not cleaned:
        cleaned = "media_file"
    return cleaned[:120]


class StorageProvider(ABC):
    """Common interface implemented by both LocalStorageProvider and S3StorageProvider."""

    provider_name: str

    @abstractmethod
    def build_key(self, session_id: str, media_id: str, file_name: str) -> str:
        """Build a canonical, collision-free storage key for a media asset."""

    @abstractmethod
    def build_frame_key(self, session_id: str, job_id: str, frame_index: int) -> str:
        """Build a canonical, collision-free storage key for an extracted JPEG frame."""

    @abstractmethod
    def put_bytes(self, storage_key: str, data: bytes, content_type: str) -> int:
        """Store raw bytes privately at `storage_key` and return byte count written."""

    @abstractmethod
    def download_to_file(self, storage_key: str, dest_path: Path) -> Path:
        """Stream an object safely to `dest_path` without buffering the entire file in RAM."""

    @abstractmethod
    def generate_frame_download_url(
        self,
        *,
        frame_id: str,
        storage_key: str,
        content_type: str = "image/jpeg",
    ) -> tuple[str, int | None]:
        """Return a private playback/view URL for an extracted frame."""

    @abstractmethod
    def create_upload_target(
        self,
        *,
        media_id: str,
        storage_key: str,
        content_type: str,
        file_size: int | None,
    ) -> UploadTarget:
        """Generate upload instructions (presigned S3 URL or local upload endpoint)."""

    @abstractmethod
    def verify_upload(self, storage_key: str) -> VerifiedObject:
        """Verify that the uploaded object exists in storage and return its real metadata."""

    @abstractmethod
    def generate_download_url(
        self,
        *,
        media_id: str,
        storage_key: str,
        file_name: str,
        content_type: str,
    ) -> tuple[str, int | None]:
        """Return a private download/playback URL and optional expiration seconds."""

    @abstractmethod
    def delete_object(self, storage_key: str) -> bool:
        """Delete an object from storage. Returns True if deleted, False if already absent."""

    def save_stream(self, storage_key: str, stream: BinaryIO, max_bytes: int) -> int:
        """Optional hook implemented by providers that accept direct server-side streaming."""
        raise NotImplementedError(
            f"Storage provider '{self.provider_name}' does not support direct server upload."
        )

    def resolve_local_path(self, storage_key: str) -> Path:
        """Optional hook returning a safe local filesystem Path (local mode only)."""
        raise NotImplementedError(
            f"Storage provider '{self.provider_name}' does not expose local filesystem paths."
        )
