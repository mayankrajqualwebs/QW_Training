"""
File Service
============
Business logic and authorization for listing ordinary project files.
Generated documents are excluded by FileRepository.list_project_files().
"""

from typing import Any

from app.repositories.file_repository import FileRepository, file_repository
from app.repositories.project_repository import ProjectRepository, project_repository
from app.services.exceptions import ForbiddenError, NotFoundError
from app.services.storage import get_storage_service


class FileService:
    def __init__(
        self,
        file_repo: FileRepository | None = None,
        project_repo: ProjectRepository | None = None,
    ) -> None:
        self.file_repo = file_repo or file_repository
        self.project_repo = project_repo or project_repository

    async def list_project_files(
        self,
        project_id: str,
        user_id: str,
    ) -> list[dict[str, Any]]:
        project = await self.project_repo.get_project_by_id(project_id)
        if not project:
            raise NotFoundError("Project not found")

        membership = await self.project_repo.get_user_membership(
            organization_id=project.organizationId,
            user_id=user_id,
        )
        if not membership:
            raise ForbiddenError("Not authorized to access this project")

        files = await self.file_repo.list_project_files(project_id)
        return [
            {
                "id": f.id,
                "name": f.name,
                "originalName": f.originalName,
                "contentType": f.contentType,
                "size": int(f.size),
                "status": getattr(f.status, "value", f.status),
                "currentVersion": int(f.currentVersion),
                "createdAt": f.createdAt,
                "updatedAt": f.updatedAt,
            }
            for f in files
        ]

    async def _get_authorized_file(self, file_id: str, user_id: str):
        file_rec = await self.file_repo.get_file_by_id(file_id)
        if not file_rec or getattr(file_rec.status, "value", file_rec.status) == "DELETING":
            raise NotFoundError("File not found")

        project = file_rec.project
        if not project:
            project = await self.project_repo.get_project_by_id(file_rec.projectId)
        if not project:
            raise NotFoundError("Project not found")

        membership = await self.project_repo.get_user_membership(
            organization_id=project.organizationId,
            user_id=user_id,
        )
        if not membership:
            raise ForbiddenError("Not authorized to access this file")

        generated_docs = getattr(file_rec, "generatedDocuments", None) or []
        if generated_docs:
            # Creator-private: even org OWNER/ADMIN cannot access another user's generated document
            if any(doc.createdById != user_id for doc in generated_docs):
                raise ForbiddenError("Not authorized to access this generated document")

        return file_rec

    async def get_file_metadata(self, file_id: str, user_id: str) -> dict[str, Any]:
        f = await self._get_authorized_file(file_id, user_id)
        return {
            "id": f.id,
            "name": f.name,
            "originalName": f.originalName,
            "contentType": f.contentType,
            "size": int(f.size),
            "status": getattr(f.status, "value", f.status),
            "currentVersion": int(f.currentVersion),
            "createdAt": f.createdAt,
            "updatedAt": f.updatedAt,
        }

    async def download_file(self, file_id: str, user_id: str) -> tuple[bytes, str, str]:
        f = await self._get_authorized_file(file_id, user_id)
        storage = get_storage_service()
        try:
            if hasattr(storage, "download_bytes"):
                data = storage.download_bytes(f.objectKey)
            else:
                data = await storage.get_file_content(f.objectKey)
        except FileNotFoundError as exc:
            raise NotFoundError("Stored file object not found") from exc
        safe_name = (f.originalName or f.name or "download").replace('"', "_")
        return data, safe_name, f.contentType or "application/octet-stream"


file_service = FileService()
