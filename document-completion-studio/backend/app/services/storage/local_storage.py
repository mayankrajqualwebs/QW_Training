"""
Development-Only Local Filesystem Storage Adapter
=================================================
Stores uploaded and generated artifacts inside a dedicated Studio directory.
Activated ONLY when STORAGE_PROVIDER=local (never as a silent fallback).
"""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Optional


class LocalStorageService:
    def __init__(self, base_dir: str | Path = "storage_data") -> None:
        self.base_dir = Path(base_dir).resolve()
        self.base_dir.mkdir(parents=True, exist_ok=True)

    def _safe_path(self, object_key: str) -> Path:
        if not object_key or ".." in Path(object_key).parts:
            raise ValueError("Invalid storage object key.")
        candidate = (self.base_dir / object_key).resolve()
        try:
            candidate.relative_to(self.base_dir)
        except ValueError as exc:
            raise ValueError("Storage path escapes base directory.") from exc
        return candidate

    def build_object_key(self, filename: str, prefix: str = "artifacts") -> str:
        safe_name = Path(filename).name.replace(" ", "_")
        return f"{prefix}/{uuid.uuid4().hex}_{safe_name}"

    def upload_bytes(self, object_key: str, data: bytes, content_type: Optional[str] = None) -> str:
        target = self._safe_path(object_key)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        return object_key

    def download_bytes(self, object_key: str) -> bytes:
        target = self._safe_path(object_key)
        if not target.is_file():
            raise FileNotFoundError(f"Stored artifact not found: {object_key}")
        return target.read_bytes()

    def delete_object(self, object_key: str) -> None:
        target = self._safe_path(object_key)
        if target.is_file():
            target.unlink()

    def exists(self, object_key: str) -> bool:
        try:
            return self._safe_path(object_key).is_file()
        except ValueError:
            return False

    # Async interface matching S3 StorageService
    async def upload_file_content(
        self,
        *,
        object_key: str,
        content: bytes,
        content_type: Optional[str] = None,
    ) -> None:
        self.upload_bytes(object_key, content, content_type=content_type)

    async def get_file_content(self, object_key: str) -> bytes:
        return self.download_bytes(object_key)

    async def delete_file(self, object_key: str) -> None:
        self.delete_object(object_key)

    async def generate_download_url(
        self,
        object_key: str,
        filename: Optional[str] = None,
        content_type: Optional[str] = None,
        expires_in: int = 300,
    ) -> str:
        # Never expose local filesystem paths to clients
        return f"/storage/local/{object_key}"
