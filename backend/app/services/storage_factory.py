from __future__ import annotations

from app.core.config import Settings, get_settings
from app.services.local_storage import LocalStorageProvider
from app.services.s3_service import S3StorageProvider
from app.services.storage_base import StorageConfigurationError, StorageProvider


def get_storage_provider(settings: Settings | None = None) -> StorageProvider:
    """Return the active storage provider selected strictly via STORAGE_MODE.

    Never silently falls back from "s3" to "local".
    """
    cfg = settings or get_settings()
    return get_storage_provider_by_name(cfg.storage_mode, cfg)


def get_storage_provider_by_name(
    provider_name: str,
    settings: Settings | None = None,
) -> StorageProvider:
    """Instantiate a specific storage provider (`local` or `s3`) for an existing MediaAsset."""
    cfg = settings or get_settings()
    normalized = provider_name.strip().lower()
    if normalized == "local":
        return LocalStorageProvider(base_dir=cfg.local_storage_dir)
    if normalized == "s3":
        return S3StorageProvider.from_settings(cfg)
    raise StorageConfigurationError(
        f"Unsupported storage provider '{provider_name}'. Expected 'local' or 's3'."
    )
