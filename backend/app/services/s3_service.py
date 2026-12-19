from __future__ import annotations

from pathlib import Path
from typing import Any

import boto3
from botocore.config import Config
from botocore.exceptions import (
    BotoCoreError,
    ClientError,
    NoCredentialsError,
    PartialCredentialsError,
)

from app.core.config import Settings
from app.services.storage_base import (
    ObjectNotFoundError,
    StorageConfigurationError,
    StorageError,
    StorageProvider,
    UploadTarget,
    VerifiedObject,
    sanitize_filename,
)


def _create_s3_client(settings: Settings) -> Any:
    """Create a real boto3 S3 client using backend environment settings only."""
    if not settings.s3_bucket_name:
        raise StorageConfigurationError(
            "Amazon S3 is selected (STORAGE_MODE=s3), but S3_BUCKET_NAME is not configured."
        )

    session_kwargs: dict[str, Any] = {"region_name": settings.aws_region}
    if settings.aws_profile:
        session_kwargs["profile_name"] = settings.aws_profile
    elif settings.aws_access_key_id and settings.aws_secret_access_key:
        session_kwargs["aws_access_key_id"] = settings.aws_access_key_id
        session_kwargs["aws_secret_access_key"] = settings.aws_secret_access_key
        if settings.aws_session_token:
            session_kwargs["aws_session_token"] = settings.aws_session_token

    try:
        boto_session = boto3.Session(**session_kwargs)
        credentials = boto_session.get_credentials()
        if credentials is None:
            raise StorageConfigurationError(
                "AWS credentials are not configured. Set AWS_PROFILE, AWS_ACCESS_KEY_ID/"
                "AWS_SECRET_ACCESS_KEY, or attach an IAM role in the backend environment."
            )
        return boto_session.client(
            "s3",
            config=Config(signature_version="s3v4"),
        )
    except (NoCredentialsError, PartialCredentialsError) as exc:
        raise StorageConfigurationError(
            "Incomplete or missing AWS credentials for Amazon S3."
        ) from exc
    except BotoCoreError as exc:
        raise StorageConfigurationError(f"Failed to initialize Amazon S3 client: {exc}") from exc


class S3StorageProvider(StorageProvider):
    """Real Amazon S3 storage provider using private buckets and short-lived presigned URLs."""

    provider_name = "s3"

    def __init__(
        self,
        *,
        bucket_name: str,
        prefix: str = "andaaz-se",
        presign_expires_sec: int = 900,
        client: Any,
    ) -> None:
        if not bucket_name:
            raise StorageConfigurationError("S3_BUCKET_NAME must be configured for S3 storage.")
        self.bucket_name = bucket_name
        self.prefix = prefix.strip("/")
        self.presign_expires_sec = presign_expires_sec
        self._client = client

    @classmethod
    def from_settings(cls, settings: Settings) -> S3StorageProvider:
        client = _create_s3_client(settings)
        return cls(
            bucket_name=settings.s3_bucket_name or "",
            prefix=settings.s3_prefix,
            presign_expires_sec=settings.s3_presign_expires_sec,
            client=client,
        )

    def build_key(self, session_id: str, media_id: str, file_name: str) -> str:
        safe_name = sanitize_filename(file_name)
        relative = f"sessions/{session_id}/media/{media_id}_{safe_name}"
        return f"{self.prefix}/{relative}" if self.prefix else relative

    def build_frame_key(self, session_id: str, job_id: str, frame_index: int) -> str:
        relative = f"sessions/{session_id}/frames/{job_id}/frame_{frame_index:04d}.jpg"
        return f"{self.prefix}/{relative}" if self.prefix else relative

    def put_bytes(self, storage_key: str, data: bytes, content_type: str) -> int:
        if not data:
            raise StorageError("Cannot upload empty byte payload to S3.")
        try:
            self._client.put_object(
                Bucket=self.bucket_name,
                Key=storage_key,
                Body=data,
                ContentType=content_type,
            )
            return len(data)
        except (NoCredentialsError, PartialCredentialsError) as exc:
            raise StorageConfigurationError(
                "AWS credentials are missing or invalid; cannot upload object to S3."
            ) from exc
        except ClientError as exc:
            code = str(exc.response.get("Error", {}).get("Code", ""))
            if code in {"403", "AccessDenied"}:
                raise StorageConfigurationError(
                    "Access denied uploading object to Amazon S3. Check IAM s3:PutObject."
                ) from exc
            raise StorageError(f"Failed to upload object to Amazon S3: {exc}") from exc
        except BotoCoreError as exc:
            raise StorageError(f"Amazon S3 upload error: {exc}") from exc

    def download_to_file(self, storage_key: str, dest_path: Path) -> Path:
        dest_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            self._client.download_file(self.bucket_name, storage_key, str(dest_path))
            return dest_path
        except ClientError as exc:
            code = str(exc.response.get("Error", {}).get("Code", ""))
            if code in {"404", "NoSuchKey", "NotFound"}:
                raise ObjectNotFoundError(
                    f"S3 object '{storage_key}' not found in bucket '{self.bucket_name}'."
                ) from exc
            if code in {"403", "AccessDenied"}:
                raise StorageConfigurationError(
                    "Access denied downloading object from Amazon S3. Check IAM s3:GetObject."
                ) from exc
            raise StorageError(f"Failed to download object from Amazon S3: {exc}") from exc
        except (NoCredentialsError, PartialCredentialsError) as exc:
            raise StorageConfigurationError(
                "AWS credentials are missing or invalid; cannot download S3 object."
            ) from exc
        except BotoCoreError as exc:
            raise StorageError(f"Amazon S3 download error: {exc}") from exc

    def generate_frame_download_url(
        self,
        *,
        frame_id: str,
        storage_key: str,
        content_type: str = "image/jpeg",
    ) -> tuple[str, int | None]:
        try:
            url = self._client.generate_presigned_url(
                ClientMethod="get_object",
                Params={
                    "Bucket": self.bucket_name,
                    "Key": storage_key,
                    "ResponseContentType": content_type,
                },
                ExpiresIn=self.presign_expires_sec,
            )
            return url, self.presign_expires_sec
        except (NoCredentialsError, PartialCredentialsError) as exc:
            raise StorageConfigurationError(
                "AWS credentials are missing or invalid; cannot generate frame URL."
            ) from exc
        except (ClientError, BotoCoreError) as exc:
            raise StorageError(f"Failed to generate S3 frame URL: {exc}") from exc

    def create_upload_target(
        self,
        *,
        media_id: str,
        storage_key: str,
        content_type: str,
        file_size: int | None,
    ) -> UploadTarget:
        params: dict[str, Any] = {
            "Bucket": self.bucket_name,
            "Key": storage_key,
            "ContentType": content_type,
        }
        try:
            url = self._client.generate_presigned_url(
                ClientMethod="put_object",
                Params=params,
                ExpiresIn=self.presign_expires_sec,
            )
        except (NoCredentialsError, PartialCredentialsError) as exc:
            raise StorageConfigurationError(
                "AWS credentials are missing or invalid; cannot generate presigned upload URL."
            ) from exc
        except (ClientError, BotoCoreError) as exc:
            raise StorageError(f"Failed to generate S3 presigned upload URL: {exc}") from exc

        return UploadTarget(
            upload_url=url,
            method="PUT",
            headers={"Content-Type": content_type},
            expires_in=self.presign_expires_sec,
            storage_key=storage_key,
            storage_type=self.provider_name,
        )

    def verify_upload(self, storage_key: str) -> VerifiedObject:
        try:
            response = self._client.head_object(Bucket=self.bucket_name, Key=storage_key)
        except ClientError as exc:
            code = str(exc.response.get("Error", {}).get("Code", ""))
            if code in {"404", "NoSuchKey", "NotFound"}:
                raise ObjectNotFoundError(
                    f"Object '{storage_key}' was not found in S3 bucket '{self.bucket_name}'. "
                    "Ensure the upload finished before calling complete."
                ) from exc
            if code in {"403", "AccessDenied"}:
                raise StorageConfigurationError(
                    "Access denied when verifying object in Amazon S3. Check IAM s3:GetObject "
                    "and s3:ListBucket permissions."
                ) from exc
            raise StorageError(f"Failed to verify object in Amazon S3: {exc}") from exc
        except (NoCredentialsError, PartialCredentialsError) as exc:
            raise StorageConfigurationError(
                "AWS credentials are missing or invalid; cannot verify S3 upload."
            ) from exc
        except BotoCoreError as exc:
            raise StorageError(f"Amazon S3 verification error: {exc}") from exc

        size = int(response.get("ContentLength", 0))
        if size <= 0:
            raise StorageError("Uploaded S3 object is empty.")
        etag = response.get("ETag")
        return VerifiedObject(
            storage_key=storage_key,
            file_size=size,
            content_type=response.get("ContentType"),
            etag=etag.strip('"') if isinstance(etag, str) else None,
        )

    def generate_download_url(
        self,
        *,
        media_id: str,
        storage_key: str,
        file_name: str,
        content_type: str,
    ) -> tuple[str, int | None]:
        safe_name = sanitize_filename(file_name)
        try:
            url = self._client.generate_presigned_url(
                ClientMethod="get_object",
                Params={
                    "Bucket": self.bucket_name,
                    "Key": storage_key,
                    "ResponseContentDisposition": f'inline; filename="{safe_name}"',
                    "ResponseContentType": content_type,
                },
                ExpiresIn=self.presign_expires_sec,
            )
            return url, self.presign_expires_sec
        except (NoCredentialsError, PartialCredentialsError) as exc:
            raise StorageConfigurationError(
                "AWS credentials are missing or invalid; cannot generate playback URL."
            ) from exc
        except (ClientError, BotoCoreError) as exc:
            raise StorageError(f"Failed to generate S3 playback URL: {exc}") from exc

    def delete_object(self, storage_key: str) -> bool:
        try:
            self._client.delete_object(Bucket=self.bucket_name, Key=storage_key)
            return True
        except ClientError as exc:
            code = str(exc.response.get("Error", {}).get("Code", ""))
            if code in {"404", "NoSuchKey", "NotFound"}:
                return False
            if code in {"403", "AccessDenied"}:
                raise StorageConfigurationError(
                    "Access denied when deleting object from Amazon S3. Check IAM s3:DeleteObject."
                ) from exc
            raise StorageError(f"Failed to delete object from Amazon S3: {exc}") from exc
        except (NoCredentialsError, PartialCredentialsError) as exc:
            raise StorageConfigurationError(
                "AWS credentials are missing or invalid; cannot delete S3 object."
            ) from exc
        except BotoCoreError as exc:
            raise StorageError(f"Amazon S3 deletion error: {exc}") from exc
