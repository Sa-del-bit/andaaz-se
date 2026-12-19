from __future__ import annotations

from pathlib import Path
import shutil
from typing import BinaryIO

from app.services.storage_base import (
    ObjectNotFoundError,
    StorageError,
    StorageProvider,
    UploadTarget,
    VerifiedObject,
    sanitize_filename,
)


class LocalStorageProvider(StorageProvider):
    """Local filesystem storage provider intended solely for development and testing.

    All objects are written inside `base_dir` with strict path-traversal guards.
    Never masquerades as Amazon S3; assets record `storage_type = "local"`.
    """

    provider_name = "local"

    def __init__(self, base_dir: str | Path, api_prefix: str = "/api") -> None:
        self.base_dir = Path(base_dir).resolve()
        self.api_prefix = api_prefix.rstrip("/")
        self.base_dir.mkdir(parents=True, exist_ok=True)

    def build_key(self, session_id: str, media_id: str, file_name: str) -> str:
        safe_name = sanitize_filename(file_name)
        return f"sessions/{session_id}/media/{media_id}_{safe_name}"

    def build_frame_key(self, session_id: str, job_id: str, frame_index: int) -> str:
        return f"sessions/{session_id}/frames/{job_id}/frame_{frame_index:04d}.jpg"

    def put_bytes(self, storage_key: str, data: bytes, content_type: str) -> int:
        if not data:
            raise StorageError("Cannot store empty byte payload.")
        dest = self.resolve_local_path(storage_key)
        dest.parent.mkdir(parents=True, exist_ok=True)
        temp_dest = dest.with_suffix(dest.suffix + ".part")
        try:
            temp_dest.write_bytes(data)
            temp_dest.replace(dest)
            return len(data)
        except Exception:
            if temp_dest.exists():
                temp_dest.unlink(missing_ok=True)
            raise

    def download_to_file(self, storage_key: str, dest_path: Path) -> Path:
        src = self.resolve_local_path(storage_key)
        if not src.is_file():
            raise ObjectNotFoundError(
                f"Local media object not found for key '{storage_key}'."
            )
        dest_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, dest_path)
        return dest_path

    def generate_frame_download_url(
        self,
        *,
        frame_id: str,
        storage_key: str,
        content_type: str = "image/jpeg",
    ) -> tuple[str, int | None]:
        self.verify_upload(storage_key)
        return f"{self.api_prefix}/frames/{frame_id}/local-content", None

    def resolve_local_path(self, storage_key: str) -> Path:
        if not storage_key or storage_key.startswith(("/", "\\")):
            raise StorageError("Invalid local storage key.")
        normalized = Path(storage_key.replace("\\", "/"))
        if normalized.is_absolute() or ".." in normalized.parts:
            raise StorageError("Invalid local storage key: path traversal rejected.")
        candidate = (self.base_dir / normalized).resolve()
        try:
            candidate.relative_to(self.base_dir)
        except ValueError as exc:
            raise StorageError("Invalid local storage key: escapes storage root.") from exc
        return candidate

    def create_upload_target(
        self,
        *,
        media_id: str,
        storage_key: str,
        content_type: str,
        file_size: int | None,
    ) -> UploadTarget:
        self.resolve_local_path(storage_key)
        return UploadTarget(
            upload_url=f"{self.api_prefix}/media/{media_id}/local-upload",
            method="PUT",
            headers={"Content-Type": content_type},
            expires_in=None,
            storage_key=storage_key,
            storage_type=self.provider_name,
        )

    def save_stream(self, storage_key: str, stream: BinaryIO, max_bytes: int) -> int:
        dest = self.resolve_local_path(storage_key)
        dest.parent.mkdir(parents=True, exist_ok=True)
        temp_dest = dest.with_suffix(dest.suffix + ".part")
        total = 0
        chunk_size = 1024 * 1024  # 1 MiB
        try:
            with temp_dest.open("wb") as out:
                while True:
                    chunk = stream.read(chunk_size)
                    if not chunk:
                        break
                    total += len(chunk)
                    if total > max_bytes:
                        raise StorageError(
                            f"Uploaded file exceeds the maximum allowed size ({max_bytes} bytes)."
                        )
                    out.write(chunk)
            if total == 0:
                raise StorageError("Uploaded file is empty.")
            temp_dest.replace(dest)
            return total
        except Exception:
            if temp_dest.exists():
                temp_dest.unlink(missing_ok=True)
            raise

    def verify_upload(self, storage_key: str) -> VerifiedObject:
        path = self.resolve_local_path(storage_key)
        if not path.is_file():
            raise ObjectNotFoundError(
                f"Local media object not found for key '{storage_key}'. Upload did not complete."
            )
        size = path.stat().st_size
        if size <= 0:
            raise StorageError("Stored local media object is empty.")
        return VerifiedObject(storage_key=storage_key, file_size=size)

    def generate_download_url(
        self,
        *,
        media_id: str,
        storage_key: str,
        file_name: str,
        content_type: str,
    ) -> tuple[str, int | None]:
        self.verify_upload(storage_key)
        return f"{self.api_prefix}/media/{media_id}/local-content", None

    def delete_object(self, storage_key: str) -> bool:
        path = self.resolve_local_path(storage_key)
        if not path.exists():
            return False
        path.unlink()
        return True
