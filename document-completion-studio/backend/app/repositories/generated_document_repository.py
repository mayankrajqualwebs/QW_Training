"""
Generated Document Repository
=============================
Transactional Prisma persistence for GeneratedDocument + ProjectFile/FileVersion,
including rendered-value snapshot verification and atomic finalization.
"""

from __future__ import annotations

from typing import Any

from prisma import Json

from app.db.client import prisma
from app.services.completion_validation_service import evaluate_session_completeness
from app.services.exceptions import ConflictError, NotFoundError


def build_value_version_snapshot(
    fields: list[Any],
    values: list[Any],
) -> dict[str, int | None]:
    """
    Build a deterministic map of {templateFieldId: version_or_None} covering
    every field in the pinned template version.
    """
    by_field_id = {v.templateFieldId: v for v in values}
    snapshot: dict[str, int | None] = {}
    for field in fields:
        val_rec = by_field_id.get(field.id)
        snapshot[field.id] = int(val_rec.version) if val_rec is not None else None
    return snapshot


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
        captured_snapshot: dict[str, int | None],
    ) -> tuple[Any, int]:
        """
        Atomically lock the session row, verify READY status & snapshot freshness,
        create or version ProjectFile/FileVersion, and upsert GeneratedDocument.
        """
        async with prisma.tx() as tx:
            locked_rows = await tx.query_raw(
                'SELECT "id", "status", "templateVersionId" '
                'FROM "DocumentCompletionSession" '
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
            if existing_gen is not None:
                gen_status = getattr(existing_gen.status, "value", existing_gen.status)
                if gen_status == "FINALIZED":
                    raise ConflictError("Cannot overwrite a finalized document")

            # Re-read authoritative fields & value versions inside the locked transaction
            tx_fields = await tx.templatefield.find_many(
                where={"templateVersionId": template_version_id},
                order={"orderIndex": "asc"},
            )
            tx_values = await tx.documentcompletionvalue.find_many(
                where={"sessionId": session_id},
            )
            current_snapshot = build_value_version_snapshot(tx_fields, tx_values)
            if current_snapshot != captured_snapshot:
                raise ConflictError(
                    "Session field values changed while rendering; please regenerate the draft"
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
                        "renderedValueVersions": Json(captured_snapshot),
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
                    "renderedValueVersions": Json(captured_snapshot),
                },
                include=self._INCLUDE,
            )
            return gen_doc, next_version

    async def finalize_session_document(self, *, session_id: str) -> Any:
        """
        Atomically lock the session row, verify READY + fresh DRAFT + completeness,
        and transition GeneratedDocument -> FINALIZED and Session -> COMPLETED.
        """
        async with prisma.tx() as tx:
            locked_rows = await tx.query_raw(
                'SELECT "id", "status", "templateVersionId" '
                'FROM "DocumentCompletionSession" '
                'WHERE "id" = $1 FOR UPDATE',
                session_id,
            )
            if not locked_rows:
                raise NotFoundError("Completion session not found")

            locked_status = str(locked_rows[0]["status"])
            template_version_id = str(locked_rows[0]["templateVersionId"])

            gen_doc = await tx.generateddocument.find_unique(
                where={"sessionId": session_id},
                include=self._INCLUDE,
            )
            gen_status = (
                getattr(gen_doc.status, "value", gen_doc.status)
                if gen_doc is not None
                else None
            )

            # Idempotent only when BOTH are finalized/completed
            if locked_status == "COMPLETED" and gen_status == "FINALIZED":
                return gen_doc

            if locked_status == "COMPLETED" or gen_status == "FINALIZED":
                raise ConflictError(
                    "Session and generated document are in an inconsistent finalized state"
                )

            if locked_status != "READY":
                raise ConflictError(
                    f"Session must be READY before finalization (current status: {locked_status})"
                )

            if gen_doc is None or gen_status != "DRAFT":
                raise ConflictError(
                    "A rendered draft document is required before finalizing"
                )

            tx_fields = await tx.templatefield.find_many(
                where={"templateVersionId": template_version_id},
                order={"orderIndex": "asc"},
            )
            tx_values = await tx.documentcompletionvalue.find_many(
                where={"sessionId": session_id},
            )
            completeness = evaluate_session_completeness(tx_fields, tx_values)
            if not completeness["isComplete"]:
                raise ConflictError(
                    "Cannot finalize: session has missing required or invalid fields"
                )

            current_snapshot = build_value_version_snapshot(tx_fields, tx_values)
            stored_snapshot = getattr(gen_doc, "renderedValueVersions", None)
            if stored_snapshot is None or stored_snapshot != current_snapshot:
                raise ConflictError(
                    "Generated draft is stale because field values changed after rendering. Please regenerate the draft before finalizing."
                )

            finalized_doc = await tx.generateddocument.update(
                where={"id": gen_doc.id},
                data={"status": "FINALIZED"},
                include=self._INCLUDE,
            )
            await tx.documentcompletionsession.update(
                where={"id": session_id},
                data={"status": "COMPLETED"},
            )
            return finalized_doc


generated_document_repository = GeneratedDocumentRepository()
