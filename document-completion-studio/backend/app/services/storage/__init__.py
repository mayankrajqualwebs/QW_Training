"""
Storage Adapter Boundary
========================
Explicit provider selection via STORAGE_PROVIDER ("s3" or "local").
Local storage is strictly disallowed when ENVIRONMENT == "production".
"""

from app.core.config import settings
from app.services.storage.local_storage import LocalStorageService


def get_storage_service():
    if settings.STORAGE_PROVIDER == "local":
        if settings.ENVIRONMENT == "production":
            raise RuntimeError(
                "STORAGE_PROVIDER=local is not permitted when ENVIRONMENT=production."
            )
        return LocalStorageService(base_dir=settings.LOCAL_STORAGE_DIR)
    from app.services.storage_service import storage_service

    return storage_service


__all__ = ["LocalStorageService", "get_storage_service"]
