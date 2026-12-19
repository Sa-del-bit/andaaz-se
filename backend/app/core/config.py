from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application settings loaded from environment variables / backend/.env."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # Application
    app_name: str = "Andaaz Se API"
    app_env: str = "development"
    app_host: str = "0.0.0.0"
    app_port: int = 8000
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"

    # Database (SQLite locally; switch to PostgreSQL URL without code changes)
    database_url: str = "sqlite:///./data/andaaz_se.db"

    # AWS credentials & region (never expose to frontend)
    aws_region: str = "us-west-2"
    aws_profile: str | None = None
    aws_access_key_id: str | None = None
    aws_secret_access_key: str | None = None
    aws_session_token: str | None = None

    # Amazon S3
    s3_bucket_name: str | None = None
    s3_prefix: str = "andaaz-se"

    # Amazon Transcribe
    transcribe_language_code: str = "en-IN"
    transcribe_identify_language: bool = False
    transcribe_language_options: str = "en-IN,hi-IN,en-US"
    transcribe_show_speaker_labels: bool = True
    transcribe_max_speakers: int = 4
    transcribe_output_prefix: str = "andaaz-se/transcripts"

    @property
    def transcribe_language_option_list(self) -> list[str]:
        return [
            code.strip()
            for code in self.transcribe_language_options.split(",")
            if code.strip()
        ]

    # Amazon Bedrock (explicit model/inference profile ID — never guessed)
    bedrock_model_id: str | None = None
    bedrock_max_tokens: int = 1500
    bedrock_max_retries: int = 2

    # Strands Recipe Synthesis (Phase 5 — reuses BEDROCK_MODEL_ID and AWS_REGION)
    synthesis_max_tokens: int = 3000
    synthesis_allow_partial_sources: bool = True

    # Media & storage configuration
    # Explicit provider selection: "local" (dev/test) or "s3" (real Amazon S3).
    # Never silently falls back from "s3" to "local".
    storage_mode: Literal["local", "s3"] = "local"
    local_storage_dir: str = "./data/uploads"
    s3_presign_expires_sec: int = 900
    max_upload_size_mb: int = 250
    frame_sample_interval_sec: int = 3
    max_frames_per_video: int = 24
    frame_max_dimension: int = 1024
    frame_jpeg_quality: int = 82
    frame_blur_threshold: float = 60.0
    frame_alignment_window_sec: float = 4.0
    frame_batch_size: int = 4
    temp_media_dir: str = "./tmp"

    @property
    def max_upload_size_bytes(self) -> int:
        return self.max_upload_size_mb * 1024 * 1024

    @property
    def cors_origin_list(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]

    @property
    def is_sqlite(self) -> bool:
        return self.database_url.startswith("sqlite")

    def ensure_local_dirs(self) -> None:
        """Create local runtime directories for temp files, local uploads, and SQLite DB."""
        Path(self.temp_media_dir).mkdir(parents=True, exist_ok=True)
        Path(self.local_storage_dir).mkdir(parents=True, exist_ok=True)
        if self.database_url.startswith("sqlite:///"):
            raw_path = self.database_url.removeprefix("sqlite:///")
            if raw_path and raw_path != ":memory:":
                Path(raw_path).parent.mkdir(parents=True, exist_ok=True)


@lru_cache
def get_settings() -> Settings:
    return Settings()
