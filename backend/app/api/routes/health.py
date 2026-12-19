from pathlib import Path

from fastapi import APIRouter

from app.core.config import get_settings
from app.schemas.health import ConfigReadinessResponse, HealthResponse

router = APIRouter(tags=["health"])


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

    return ConfigReadinessResponse(
        aws_region=settings.aws_region,
        aws_credentials_source=(
            "env" if has_explicit_creds else "profile" if has_profile else "default_chain_or_unset"
        ),
        storage_mode=settings.storage_mode,
        local_storage_dir_ready=Path(settings.local_storage_dir).exists(),
        s3_bucket_configured=bool(settings.s3_bucket_name),
        bedrock_model_configured=bool(settings.bedrock_model_id),
        transcribe_language_code=settings.transcribe_language_code,
        identify_language=settings.transcribe_identify_language,
    )
