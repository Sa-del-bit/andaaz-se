from pathlib import Path

from fastapi import APIRouter

from app.core.config import get_settings
from app.schemas.health import ConfigReadinessResponse, HealthResponse

router = APIRouter(tags=["health"])


def _is_opencv_available() -> bool:
    try:
        import cv2  # noqa: F401

        return True
    except ImportError:
        return False


def _is_strands_available() -> bool:
    """Safe SDK import check with zero network or AWS calls."""
    try:
        from strands import Agent, tool  # noqa: F401

        return True
    except ImportError:
        return False


@router.get("/health", response_model=HealthResponse)
def health_check() -> HealthResponse:
    """Basic liveness endpoint."""
    settings = get_settings()
    return HealthResponse(
        status="ok",
        service=settings.app_name,
        environment=settings.app_env,
        database_backend="sqlite" if settings.is_sqlite else "postgresql",
    )


@router.get("/health/config", response_model=ConfigReadinessResponse)
def config_readiness() -> ConfigReadinessResponse:
    """Reports whether required environment variables are set (never returns secret values)."""
    settings = get_settings()
    has_explicit_creds = bool(settings.aws_access_key_id and settings.aws_secret_access_key)
    has_profile = bool(settings.aws_profile)
    transcribe_ready = bool(
        settings.storage_mode == "s3"
        and settings.s3_bucket_name
        and (has_explicit_creds or has_profile)
    )
    bedrock_ready = bool(
        settings.bedrock_model_id and (has_explicit_creds or has_profile)
    )

    return ConfigReadinessResponse(
        aws_region=settings.aws_region,
        aws_credentials_source=(
            "env" if has_explicit_creds else "profile" if has_profile else "default_chain_or_unset"
        ),
        storage_mode=settings.storage_mode,
        local_storage_dir_ready=Path(settings.local_storage_dir).exists(),
        s3_bucket_configured=bool(settings.s3_bucket_name),
        transcribe_ready=transcribe_ready,
        bedrock_model_configured=bool(settings.bedrock_model_id),
        bedrock_ready=bedrock_ready,
        strands_available=_is_strands_available(),
        opencv_available=_is_opencv_available(),
        transcribe_language_code=settings.transcribe_language_code,
        transcribe_language_options=settings.transcribe_language_option_list,
        identify_language=settings.transcribe_identify_language,
    )
