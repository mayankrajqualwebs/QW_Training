"""
Generated Document Repository
=============================
Transactional Prisma persistence for GeneratedDocument + ProjectFile/FileVersion.
"""

from __future__ import annotations

from typing import Any

from app.db.client import prisma
from app.services.exceptions import ConflictError, NotFoundError


class GeneratedDocumentRepository:
    """Repository for generated draft/finalized completion documents."""

    _INCLUDE = {
        "file": True,
        "fileVersion": True,
    }

    async def get_by_session_id(self, session_id: str):
        return await prisma.generateddocument.find_unique(
            where={"sessionId": session_id},
            include=self._INCLUDE,
        )

    async def get_render_session_context(self, session_id: str):
        return await prisma.documentcompletionsession.find_unique(
            where={"id": session_id},
            include={
                "template": True,
                "templateVersion": {
                    "include": {
                        "sourceFileVersion": True,
                        "fields": {"order_by": {"orderIndex": "asc"}},
                    }
                },
                "values": True,
                "generatedDocument": {
                    "include": self._INCLUDE,
                },
            },
        )

    async def save_generated_document_version(
        self,
        *,
        session_id: str,
        organization_id: str,
        project_id: str,
        template_version_id: str,
        user_id: str,
        file_name: str,
        object_key: str,
        content_type: str,
        size: int,
    ) -> tuple[Any, int]:
        """
        Atomically lock the session row, verify READY status, create or version
        the associated ProjectFile/FileVersion, and upsert GeneratedDocument.
        """
        async with prisma.tx() as tx:
            locked_rows = await tx.query_raw(
                'SELECT "id", "status" FROM "DocumentCompletionSession" '
                'WHERE "id" = $1 FOR UPDATE',
                session_id,
            )
            if not locked_rows:
                raise NotFoundError("Completion session not found")

            locked_status = str(locked_rows[0]["status"])
            if locked_status != "READY":
                raise ConflictError(
                    f"Session must be in READY status to render (current status: {locked_status})"
                )

            existing_gen = await tx.generateddocument.find_unique(
                where={"sessionId": session_id},
                include={"file": True},
            )

            if existing_gen is None:
                project_file = await tx.projectfile.create(
                    data={
                        "name": file_name,
                        "originalName": file_name,
                        "objectKey": object_key,
                        "contentType": content_type,
                        "size": size,
                        "status": "UPLOADED",
                        "projectId": project_id,
                        "uploadedById": user_id,
                        "currentVersion": 1,
                    }
                )
                file_version = await tx.fileversion.create(
                    data={
                        "fileId": project_file.id,
                        "versionNumber": 1,
                        "objectKey": object_key,
                        "contentType": content_type,
                        "size": size,
                        "uploadedById": user_id,
                    }
                )
                gen_doc = await tx.generateddocument.create(
                    data={
                        "sessionId": session_id,
                        "organizationId": organization_id,
                        "projectId": project_id,
                        "templateVersionId": template_version_id,
                        "fileId": project_file.id,
                        "fileVersionId": file_version.id,
                        "status": "DRAFT",
                        "createdById": user_id,
                    },
                    include=self._INCLUDE,
                )
                return gen_doc, 1

            next_version = existing_gen.file.currentVersion + 1
            await tx.projectfile.update(
                where={"id": existing_gen.fileId},
                data={
                    "objectKey": object_key,
                    "size": size,
                    "currentVersion": next_version,
                },
            )
            file_version = await tx.fileversion.create(
                data={
                    "fileId": existing_gen.fileId,
                    "versionNumber": next_version,
                    "objectKey": object_key,
                    "contentType": content_type,
                    "size": size,
                    "uploadedById": user_id,
                }
            )
            gen_doc = await tx.generateddocument.update(
                where={"id": existing_gen.id},
                data={
                    "fileVersionId": file_version.id,
                    "status": "DRAFT",
                },
                include=self._INCLUDE,
            )
            return gen_doc, next_version


generated_document_repository = GeneratedDocumentRepository()
