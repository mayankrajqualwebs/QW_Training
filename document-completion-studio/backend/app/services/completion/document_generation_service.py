"""
Document Generation Service
===========================
Enforces rendering preconditions, downloads pinned source templates from S3,
invokes deterministic DOCX/PDF renderers, uploads generated drafts to S3 with
orphan cleanup on DB failures, and returns presigned download metadata.
"""

from __future__ import annotations

import logging
import re
from typing import Any
import uuid

from app.repositories.generated_document_repository import (
    GeneratedDocumentRepository,
    build_value_version_snapshot,
    generated_document_repository,
)
from app.repositories.project_repository import ProjectRepository, project_repository
from app.schemas.template import TemplateFormat
from app.services.completion.document_renderer import (
    render_docx_document,
    render_pdf_document,
)
from app.services.completion_validation_service import evaluate_session_completeness
from app.services.exceptions import (
    ConflictError,
    ForbiddenError,
    NotFoundError,
    ServiceUnavailableError,
    ValidationError,
)
from app.services.storage import get_storage_service

storage_service = get_storage_service()

logger = logging.getLogger(__name__)

DOCX_CONTENT_TYPE = (
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
)
PDF_CONTENT_TYPE = "application/pdf"
DOWNLOAD_URL_EXPIRY = 300


def _safe_slug(name: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9._-]+", "_", (name or "document").strip())
    return cleaned.strip("_.") or "document"


class DocumentGenerationService:
    """Service for Phase 3A deterministic draft document generation."""

    def __init__(
        self,
        gen_repo: GeneratedDocumentRepository = generated_document_repository,
        project_repo: ProjectRepository = project_repository,
        storage=None,
    ):
        self.gen_repo = gen_repo
        self.project_repo = project_repo
        self.storage = storage if storage is not None else storage_service

    async def _check_project_membership(self, project_id: str, user_id: str):
        project = await self.project_repo.get_project_by_id(project_id)
        if not project:
            raise NotFoundError("Project not found")

        membership = await self.project_repo.get_user_membership(
            project.organizationId,
            user_id,
        )
        if not membership:
            raise ForbiddenError("You do not have access to this project")
        return project, membership

    async def _get_authorized_session(
        self,
        *,
        project_id: str,
        session_id: str,
        user_id: str,
    ):
        await self._check_project_membership(project_id, user_id)
        session = await self.gen_repo.get_render_session_context(session_id)
        if not session or session.projectId != project_id:
            raise NotFoundError("Completion session not found")
        if session.userId != user_id:
            raise ForbiddenError("You do not have access to this completion session")
        return session

    async def _serialize_generated_document(
        self, gen_doc: Any
    ) -> dict[str, Any]:
        file_rec = gen_doc.file
        fv_rec = gen_doc.fileVersion
        try:
            download_url = await self.storage.generate_download_url(
                object_key=fv_rec.objectKey,
                expires_in=DOWNLOAD_URL_EXPIRY,
            )
        except Exception as exc:
            raise ServiceUnavailableError(
                "Unable to generate download URL for generated document"
            ) from exc

        return {
            "id": gen_doc.id,
            "sessionId": gen_doc.sessionId,
            "organizationId": gen_doc.organizationId,
            "projectId": gen_doc.projectId,
            "templateVersionId": gen_doc.templateVersionId,
            "fileId": gen_doc.fileId,
            "fileVersionId": gen_doc.fileVersionId,
            "fileName": file_rec.name,
            "contentType": fv_rec.contentType,
            "size": int(fv_rec.size),
            "versionNumber": fv_rec.versionNumber,
            "status": getattr(gen_doc.status, "value", gen_doc.status),
            "downloadUrl": download_url,
            "expiresIn": DOWNLOAD_URL_EXPIRY,
            "createdAt": gen_doc.createdAt,
            "updatedAt": gen_doc.updatedAt,
        }

    async def render_session_document(
        self,
        *,
        project_id: str,
        session_id: str,
        user_id: str,
    ) -> dict[str, Any]:
        session = await self._get_authorized_session(
            project_id=project_id,
            session_id=session_id,
            user_id=user_id,
        )

        # Precondition 1: Session must be READY
        sess_status = getattr(session.status, "value", session.status)
        if sess_status != "READY":
            raise ConflictError(
                f"Session must be READY before rendering (current status: {sess_status})"
            )

        template = session.template
        version = session.templateVersion
        if not template or not version:
            raise NotFoundError("Pinned template version not found")

        source_fv = getattr(version, "sourceFileVersion", None)
        if not source_fv or not getattr(source_fv, "objectKey", None):
            raise NotFoundError("Pinned template source file version not found")

        fields = getattr(version, "fields", None) or []
        values = getattr(session, "values", None) or []
        values_by_field_id = {v.templateFieldId: v for v in values}
        captured_snapshot = build_value_version_snapshot(fields, values)

        # Precondition 2: Authoritative backend completeness check
        completeness = evaluate_session_completeness(fields, values)
        if not completeness["isComplete"]:
            raise ValidationError(
                "Cannot render document: required fields are missing or invalid"
            )

        # Precondition 3: Download exact pinned immutable source FileVersion
        try:
            source_bytes = await self.storage.get_file_content(
                source_fv.objectKey
            )
        except Exception as exc:
            raise ServiceUnavailableError(
                "Unable to retrieve pinned template file from storage"
            ) from exc

        # Precondition 4: Deterministic rendering (no Gemini)
        fmt = getattr(template.format, "value", template.format)
        if fmt == TemplateFormat.DOCX.value:
            rendered_bytes = render_docx_document(
                source_bytes=source_bytes,
                fields=fields,
                values_by_field_id=values_by_field_id,
            )
            content_type = DOCX_CONTENT_TYPE
            ext = ".docx"
        elif fmt == TemplateFormat.FILLABLE_PDF.value:
            rendered_bytes = render_pdf_document(
                source_bytes=source_bytes,
                fields=fields,
                values_by_field_id=values_by_field_id,
            )
            content_type = PDF_CONTENT_TYPE
            ext = ".pdf"
        else:
            raise ValidationError(f"Unsupported template format: {fmt}")

        base_name = _safe_slug(template.name)
        file_name = f"{base_name}_draft{ext}"
        object_key = (
            f"organizations/{session.organizationId}/"
            f"projects/{session.projectId}/"
            f"generated/{session.id}/{uuid.uuid4().hex}{ext}"
        )

        try:
            await self.storage.upload_file_content(
                object_key=object_key,
                content=rendered_bytes,
                content_type=content_type,
            )
        except Exception as exc:
            raise ServiceUnavailableError(
                "Unable to upload generated document to storage"
            ) from exc

        try:
            gen_doc, _ = await self.gen_repo.save_generated_document_version(
                session_id=session.id,
                organization_id=session.organizationId,
                project_id=session.projectId,
                template_version_id=version.id,
                user_id=user_id,
                file_name=file_name,
                object_key=object_key,
                content_type=content_type,
                size=len(rendered_bytes),
                captured_snapshot=captured_snapshot,
            )
        except Exception:
            # Clean up uploaded S3 object to prevent orphaned files
            try:
                await self.storage.delete_file(object_key)
            except Exception as cleanup_exc:
                logger.error(
                    "Failed to clean up orphaned S3 object %s: %s",
                    object_key,
                    cleanup_exc,
                )
            raise

        return await self._serialize_generated_document(gen_doc)

    async def finalize_session_document(
        self,
        *,
        project_id: str,
        session_id: str,
        user_id: str,
    ) -> dict[str, Any]:
        session = await self._get_authorized_session(
            project_id=project_id,
            session_id=session_id,
            user_id=user_id,
        )
        finalized_doc = await self.gen_repo.finalize_session_document(
            session_id=session.id
        )
        return await self._serialize_generated_document(finalized_doc)

    async def get_generated_document(
        self,
        *,
        project_id: str,
        session_id: str,
        user_id: str,
    ) -> dict[str, Any]:
        session = await self._get_authorized_session(
            project_id=project_id,
            session_id=session_id,
            user_id=user_id,
        )
        gen_doc = getattr(session, "generatedDocument", None)
        if not gen_doc:
            raise NotFoundError(
                "No generated document exists for this completion session"
            )
        return await self._serialize_generated_document(gen_doc)

    async def finalize_session_document(
        self,
        *,
        project_id: str,
        session_id: str,
        user_id: str,
    ) -> dict[str, Any]:
        session = await self._get_authorized_session(
            project_id=project_id,
            session_id=session_id,
            user_id=user_id,
        )
        finalized_doc = await self.gen_repo.finalize_session_document(
            session_id=session.id
        )
        return await self._serialize_generated_document(finalized_doc)


document_generation_service = DocumentGenerationService()
