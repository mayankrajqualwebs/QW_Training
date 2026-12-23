"""
Template Service
================
Business logic, RBAC, format-specific mapping validation, and versioning
lifecycle for the Document Completion Engine (Phase 1).
"""

from __future__ import annotations

from datetime import datetime, timezone
from io import BytesIO
import re
from typing import Any, Optional
import uuid

from docx import Document as DocxDocument
import pymupdf

from app.repositories.file_repository import FileRepository, file_repository
from app.repositories.project_repository import ProjectRepository, project_repository
from app.repositories.template_repository import (
    TemplateRepository,
    template_repository,
)
from app.schemas.template import (
    FieldValidationRules,
    TemplateCreateRequest,
    TemplateFieldCreateRequest,
    TemplateFieldType,
    TemplateFieldUpdateRequest,
    TemplateFormat,
    TemplateUpdateRequest,
    TemplateVersionCreateRequest,
    validate_document_mapping,
)
from app.services.exceptions import (
    ConflictError,
    ForbiddenError,
    NotFoundError,
    ServiceUnavailableError,
    ValidationError,
)
from app.services.completion.docx_field_discovery import (
    discover_docx_fields,
    verify_docx_mapping,
)
from app.services.completion.pdf_field_discovery import (
    discover_pdf_acroform_fields,
)
from app.services.storage import get_storage_service

storage_service = get_storage_service()

DOCX_CONTENT_TYPE = (
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
)
PDF_CONTENT_TYPE = "application/pdf"
MAX_TEMPLATE_FILE_SIZE = 25 * 1024 * 1024  # 25 MB
_DOCX_PLACEHOLDER_RE = re.compile(r"\{\{\s*([a-zA-Z][a-zA-Z0-9_.-]*)\s*\}\}")


def inspect_template_document(content: bytes, template_format: str) -> list[str]:
    """
    Validate raw template bytes and extract available mapping targets:
    - DOCX: `{{placeholder}}` tokens across paragraphs, tables, headers, footers.
    - FILLABLE_PDF: AcroForm widget field names across all pages.
    """
    if not content:
        raise ValidationError("Uploaded template file is empty")

    if template_format == TemplateFormat.DOCX.value:
        try:
            doc = DocxDocument(BytesIO(content))
        except Exception as exc:
            raise ValidationError("Invalid or corrupted DOCX file") from exc

        found: list[str] = []
        seen: set[str] = set()

        def _scan_text(text: str) -> None:
            for match in _DOCX_PLACEHOLDER_RE.findall(text or ""):
                token = f"{{{{{match}}}}}"
                if token not in seen:
                    seen.add(token)
                    found.append(token)

        for paragraph in doc.paragraphs:
            _scan_text(paragraph.text)
        for table in doc.tables:
            for row in table.rows:
                for cell in row.cells:
                    for paragraph in cell.paragraphs:
                        _scan_text(paragraph.text)
        for section in doc.sections:
            for header_footer in (section.header, section.footer):
                for paragraph in header_footer.paragraphs:
                    _scan_text(paragraph.text)

        return found

    if template_format == TemplateFormat.FILLABLE_PDF.value:
        return discover_pdf_acroform_fields(content)["detectedFields"]

    raise ValidationError(f"Unsupported template format: {template_format}")


class TemplateService:
    """Service for managing DocumentTemplate, versions, and fields."""

    def __init__(
        self,
        template_repo: TemplateRepository = template_repository,
        project_repo: ProjectRepository = project_repository,
        file_repo: FileRepository = file_repository,
        storage=None,
    ):
        self.template_repo = template_repo
        self.project_repo = project_repo
        self.file_repo = file_repo
        self.storage = storage if storage is not None else storage_service

    # ------------------------------------------------------------------
    # Authorization & Scoping Helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _get_role(membership: Any) -> str:
        role = getattr(membership, "role", None)
        return getattr(role, "value", role) or ""

    @classmethod
    def _is_manager(cls, membership: Any) -> bool:
        return cls._get_role(membership) in ("OWNER", "ADMIN")

    @classmethod
    def _require_manager(cls, membership: Any) -> None:
        if not cls._is_manager(membership):
            raise ForbiddenError(
                "Only project owners and admins can manage templates"
            )

    async def _get_project_and_membership(self, project_id: str, user_id: str):
        """
        Verify project existence and organization membership.
        Platform ADMIN does NOT bypass organization/project membership.
        """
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

    async def _get_template_in_project(self, project_id: str, template_id: str):
        template = await self.template_repo.get_template_by_id(template_id)
        if not template or template.projectId != project_id:
            raise NotFoundError("Template not found")
        return template

    async def _get_draft_version_in_project(
        self,
        project_id: str,
        template_id: str,
        version_id: str,
    ):
        template = await self._get_template_in_project(project_id, template_id)
        tpl_status = getattr(template.status, "value", template.status)
        if tpl_status == "ARCHIVED":
            raise ConflictError("Archived templates cannot be modified")

        version = await self.template_repo.get_version_by_id(version_id)
        if not version or version.templateId != template.id:
            raise NotFoundError("Template version not found")

        ver_status = getattr(version.status, "value", version.status)
        if ver_status != "DRAFT":
            raise ConflictError(
                "Published or archived template versions are immutable"
            )

        return template, version

    async def _validate_source_file_version(
        self,
        *,
        project_id: str,
        source_file_version_id: str,
        template_format: str,
    ):
        fv = await self.template_repo.get_file_version_with_project(
            source_file_version_id
        )
        if not fv or not fv.file:
            raise NotFoundError("Source file version not found")

        if fv.file.projectId != project_id:
            raise ForbiddenError(
                "Source file version does not belong to this project"
            )

        file_status = getattr(fv.file.status, "value", fv.file.status)
        if file_status != "UPLOADED":
            raise ValidationError(
                "Source file must be in UPLOADED status"
            )

        expected_ct = (
            DOCX_CONTENT_TYPE
            if template_format == TemplateFormat.DOCX.value
            else PDF_CONTENT_TYPE
        )
        if (fv.contentType or "").strip().lower() != expected_ct:
            raise ValidationError(
                f"Source file contentType '{fv.contentType}' does not match format {template_format}"
            )
        return fv

    @staticmethod
    def _validate_and_normalize_mapping(
        template_format: Any,
        raw_mapping: dict[str, Any],
    ) -> dict[str, str]:
        fmt = getattr(template_format, "value", template_format)
        try:
            return validate_document_mapping(fmt, raw_mapping)
        except ValueError as exc:
            raise ValidationError(str(exc)) from exc

    @staticmethod
    def _serialize_template(template: Any, *, manager_view: bool) -> dict[str, Any]:
        """Convert Prisma DocumentTemplate into response dict, filtering unpublished versions for non-managers."""
        def _enum_val(val: Any) -> Any:
            return getattr(val, "value", val)

        def _serialize_field(field: Any) -> dict[str, Any]:
            return {
                "id": field.id,
                "templateVersionId": field.templateVersionId,
                "key": field.key,
                "label": field.label,
                "fieldType": _enum_val(field.fieldType),
                "required": field.required,
                "orderIndex": field.orderIndex,
                "questionPrompt": field.questionPrompt,
                "defaultValue": field.defaultValue,
                "validationRules": field.validationRules,
                "documentMapping": field.documentMapping,
                "createdAt": field.createdAt,
                "updatedAt": field.updatedAt,
            }

        def _serialize_version(ver: Any) -> dict[str, Any]:
            fields = getattr(ver, "fields", None) or []
            return {
                "id": ver.id,
                "templateId": ver.templateId,
                "versionNumber": ver.versionNumber,
                "sourceFileVersionId": ver.sourceFileVersionId,
                "status": _enum_val(ver.status),
                "createdById": ver.createdById,
                "publishedById": ver.publishedById,
                "publishedAt": ver.publishedAt,
                "createdAt": ver.createdAt,
                "updatedAt": ver.updatedAt,
                "fields": [_serialize_field(f) for f in fields],
            }

        pub_ver = getattr(template, "publishedVersion", None)
        all_versions = getattr(template, "versions", None) or []

        if manager_view:
            visible_versions = [_serialize_version(v) for v in all_versions]
        else:
            visible_versions = (
                [_serialize_version(pub_ver)] if pub_ver is not None else []
            )

        return {
            "id": template.id,
            "name": template.name,
            "description": template.description,
            "format": _enum_val(template.format),
            "status": _enum_val(template.status),
            "organizationId": template.organizationId,
            "projectId": template.projectId,
            "createdById": template.createdById,
            "publishedVersionId": template.publishedVersionId,
            "archivedAt": template.archivedAt,
            "archivedById": template.archivedById,
            "createdAt": template.createdAt,
            "updatedAt": template.updatedAt,
            "publishedVersion": _serialize_version(pub_ver) if pub_ver else None,
            "versions": visible_versions,
        }

    # ------------------------------------------------------------------
    # Source Upload (Reuses StorageService & FileRepository)
    # ------------------------------------------------------------------

    async def upload_template_source(
        self,
        *,
        project_id: str,
        user_id: str,
        filename: str,
        content_type: str,
        content: bytes,
        template_format: TemplateFormat,
    ) -> dict[str, Any]:
        project, membership = await self._get_project_and_membership(
            project_id, user_id
        )
        self._require_manager(membership)

        if len(content) > MAX_TEMPLATE_FILE_SIZE:
            raise ValidationError("Template file exceeds 25 MB limit")

        expected_ct = (
            DOCX_CONTENT_TYPE
            if template_format == TemplateFormat.DOCX
            else PDF_CONTENT_TYPE
        )
        normalized_ct = (content_type or "").strip().lower()
        if normalized_ct != expected_ct:
            raise ValidationError(
                f"Expected content type '{expected_ct}' for {template_format.value}"
            )

        detected_field_details: list[dict[str, Any]] = []
        if template_format == TemplateFormat.DOCX:
            discovery = discover_docx_fields(content)
            detected_fields = discovery["detectedFields"]
            detected_field_details = discovery["suggestions"]
        elif template_format == TemplateFormat.FILLABLE_PDF:
            discovery = discover_pdf_acroform_fields(content)
            detected_fields = discovery["detectedFields"]
            detected_field_details = discovery["suggestions"]
        else:
            detected_fields = inspect_template_document(content, template_format.value)

        file_id = uuid.uuid4().hex
        ext = ".docx" if template_format == TemplateFormat.DOCX else ".pdf"
        object_key = (
            f"organizations/{project.organizationId}/"
            f"projects/{project_id}/"
            f"files/{file_id}/versions/v1_{uuid.uuid4().hex}{ext}"
        )

        try:
            await self.storage.upload_file_content(
                object_key=object_key,
                content=content,
                content_type=expected_ct,
            )
        except Exception as exc:
            raise ServiceUnavailableError(
                "Unable to upload template file to storage"
            ) from exc

        safe_name = (filename or f"template{ext}").strip()
        project_file = await self.file_repo.create_file(
            name=safe_name,
            original_name=safe_name,
            object_key=object_key,
            content_type=expected_ct,
            size=len(content),
            project_id=project_id,
            uploaded_by_id=user_id,
            file_id=file_id,
        )
        await self.file_repo.update_file(project_file.id, status="UPLOADED")
        file_version = await self.file_repo.create_file_version(
            file_id=project_file.id,
            version_number=1,
            object_key=object_key,
            content_type=expected_ct,
            size=len(content),
            uploaded_by_id=user_id,
        )

        return {
            "fileId": project_file.id,
            "fileVersionId": file_version.id,
            "versionNumber": 1,
            "format": template_format.value,
            "detectedFields": detected_fields,
            "detectedFieldDetails": detected_field_details,
        }

    # ------------------------------------------------------------------
    # Template CRUD & Lifecycle
    # ------------------------------------------------------------------

    async def create_template(
        self,
        *,
        project_id: str,
        user_id: str,
        data: TemplateCreateRequest,
    ) -> dict[str, Any]:
        project, membership = await self._get_project_and_membership(
            project_id, user_id
        )
        self._require_manager(membership)

        existing = await self.template_repo.get_template_by_project_and_name(
            project_id, data.name
        )
        if existing:
            raise ConflictError(
                f"A template named '{data.name}' already exists in this project"
            )

        await self._validate_source_file_version(
            project_id=project_id,
            source_file_version_id=data.sourceFileVersionId,
            template_format=data.format.value,
        )

        template = await self.template_repo.create_template_with_initial_version(
            name=data.name,
            description=data.description,
            template_format=data.format.value,
            organization_id=project.organizationId,
            project_id=project_id,
            created_by_id=user_id,
            source_file_version_id=data.sourceFileVersionId,
        )
        return self._serialize_template(template, manager_view=True)

    async def list_templates(
        self,
        *,
        project_id: str,
        user_id: str,
        status: Optional[str] = None,
    ) -> dict[str, Any]:
        _, membership = await self._get_project_and_membership(
            project_id, user_id
        )
        manager = self._is_manager(membership)

        templates = await self.template_repo.list_templates_by_project(
            project_id,
            status=status,
            published_only=not manager,
        )
        serialized = [
            self._serialize_template(t, manager_view=manager) for t in templates
        ]
        return {"templates": serialized, "total": len(serialized)}

    async def get_template(
        self,
        *,
        project_id: str,
        template_id: str,
        user_id: str,
    ) -> dict[str, Any]:
        _, membership = await self._get_project_and_membership(
            project_id, user_id
        )
        manager = self._is_manager(membership)
        template = await self._get_template_in_project(project_id, template_id)

        tpl_status = getattr(template.status, "value", template.status)
        if not manager and tpl_status != "PUBLISHED":
            raise ForbiddenError(
                "Only project owners and admins can view unpublished templates"
            )

        return self._serialize_template(template, manager_view=manager)

    async def update_template(
        self,
        *,
        project_id: str,
        template_id: str,
        user_id: str,
        data: TemplateUpdateRequest,
    ) -> dict[str, Any]:
        _, membership = await self._get_project_and_membership(
            project_id, user_id
        )
        self._require_manager(membership)

        template = await self._get_template_in_project(project_id, template_id)
        tpl_status = getattr(template.status, "value", template.status)
        if tpl_status == "ARCHIVED":
            raise ConflictError("Archived templates cannot be updated")

        update_data: dict[str, Any] = {}
        if data.name is not None and data.name != template.name:
            existing = await self.template_repo.get_template_by_project_and_name(
                project_id, data.name
            )
            if existing and existing.id != template.id:
                raise ConflictError(
                    f"A template named '{data.name}' already exists in this project"
                )
            update_data["name"] = data.name

        if data.description is not None:
            update_data["description"] = data.description

        if not update_data:
            return self._serialize_template(template, manager_view=True)

        updated = await self.template_repo.update_template(
            template.id, update_data
        )
        return self._serialize_template(updated, manager_view=True)

    async def archive_template(
        self,
        *,
        project_id: str,
        template_id: str,
        user_id: str,
    ) -> dict[str, Any]:
        _, membership = await self._get_project_and_membership(
            project_id, user_id
        )
        self._require_manager(membership)

        template = await self._get_template_in_project(project_id, template_id)
        tpl_status = getattr(template.status, "value", template.status)
        if tpl_status == "ARCHIVED":
            return self._serialize_template(template, manager_view=True)

        archived = await self.template_repo.archive_template(
            template.id,
            archived_by_id=user_id,
            archived_at=datetime.now(timezone.utc),
        )
        return self._serialize_template(archived, manager_view=True)

    # ------------------------------------------------------------------
    # Versioning & Publishing
    # ------------------------------------------------------------------

    async def create_draft_version(
        self,
        *,
        project_id: str,
        template_id: str,
        user_id: str,
        data: TemplateVersionCreateRequest,
    ) -> dict[str, Any]:
        _, membership = await self._get_project_and_membership(
            project_id, user_id
        )
        self._require_manager(membership)

        template = await self._get_template_in_project(project_id, template_id)
        tpl_status = getattr(template.status, "value", template.status)
        if tpl_status == "ARCHIVED":
            raise ConflictError(
                "Cannot create a new version for an archived template"
            )

        versions = getattr(template, "versions", None) or []
        base_version = None
        if data.copyFieldsFromVersionId:
            base_version = next(
                (v for v in versions if v.id == data.copyFieldsFromVersionId),
                None,
            )
            if not base_version:
                raise NotFoundError("Source template version to copy was not found")
        elif template.publishedVersion:
            base_version = template.publishedVersion
        elif versions:
            base_version = versions[-1]

        source_fv_id = data.sourceFileVersionId or (
            base_version.sourceFileVersionId if base_version else None
        )
        if not source_fv_id:
            raise ValidationError("sourceFileVersionId is required")

        fmt = getattr(template.format, "value", template.format)
        await self._validate_source_file_version(
            project_id=project_id,
            source_file_version_id=source_fv_id,
            template_format=fmt,
        )

        next_num = await self.template_repo.get_next_version_number(template.id)
        fields_to_copy = (
            getattr(base_version, "fields", None) if base_version else None
        )
        version = await self.template_repo.create_draft_version(
            template_id=template.id,
            version_number=next_num,
            source_file_version_id=source_fv_id,
            created_by_id=user_id,
            fields_to_copy=fields_to_copy,
        )
        return {
            "id": version.id,
            "templateId": version.templateId,
            "versionNumber": version.versionNumber,
            "sourceFileVersionId": version.sourceFileVersionId,
            "status": getattr(version.status, "value", version.status),
            "createdById": version.createdById,
            "publishedById": version.publishedById,
            "publishedAt": version.publishedAt,
            "createdAt": version.createdAt,
            "updatedAt": version.updatedAt,
            "fields": [
                {
                    "id": f.id,
                    "templateVersionId": f.templateVersionId,
                    "key": f.key,
                    "label": f.label,
                    "fieldType": getattr(f.fieldType, "value", f.fieldType),
                    "required": f.required,
                    "orderIndex": f.orderIndex,
                    "questionPrompt": f.questionPrompt,
                    "defaultValue": f.defaultValue,
                    "validationRules": f.validationRules,
                    "documentMapping": f.documentMapping,
                    "createdAt": f.createdAt,
                    "updatedAt": f.updatedAt,
                }
                for f in (getattr(version, "fields", None) or [])
            ],
        }

    async def get_version_source_url(
        self,
        *,
        project_id: str,
        template_id: str,
        version_id: str,
        user_id: str,
    ) -> dict[str, str]:
        """Return an authorized presigned download URL for the exact version source file."""
        _, membership = await self._get_project_and_membership(
            project_id, user_id
        )
        self._require_manager(membership)

        template = await self._get_template_in_project(project_id, template_id)
        version = await self.template_repo.get_version_by_id(version_id)
        if not version or version.templateId != template.id:
            raise NotFoundError("Template version not found")

        source_fv = getattr(version, "sourceFileVersion", None)
        if not source_fv or not getattr(source_fv, "objectKey", None):
            raise NotFoundError("Source file version not found for template version")

        try:
            url = await self.storage.generate_download_url(source_fv.objectKey)
        except Exception as exc:
            raise ServiceUnavailableError(
                "Unable to generate download URL for source template file"
            ) from exc
        return {"downloadUrl": url}

    async def inspect_version_source(
        self,
        *,
        project_id: str,
        template_id: str,
        version_id: str,
        user_id: str,
    ) -> dict[str, Any]:
        """Download the exact source FileVersion for a template version and return detected fields."""
        _, membership = await self._get_project_and_membership(
            project_id, user_id
        )
        self._require_manager(membership)

        template = await self._get_template_in_project(project_id, template_id)
        version = await self.template_repo.get_version_by_id(version_id)
        if not version or version.templateId != template.id:
            raise NotFoundError("Template version not found")

        source_fv = getattr(version, "sourceFileVersion", None)
        if not source_fv or not getattr(source_fv, "objectKey", None):
            raise NotFoundError(
                "Source file version not found for template version"
            )

        try:
            content = await self.storage.get_file_content(source_fv.objectKey)
        except Exception as exc:
            raise ServiceUnavailableError(
                "Unable to retrieve source template file from storage"
            ) from exc

        fmt = getattr(template.format, "value", template.format)
        if fmt == TemplateFormat.DOCX.value:
            discovery = discover_docx_fields(content)
            return {
                "detectedFields": discovery["detectedFields"],
                "detectedFieldDetails": discovery["suggestions"],
            }
        if fmt == TemplateFormat.FILLABLE_PDF.value:
            discovery = discover_pdf_acroform_fields(content)
            return {
                "detectedFields": discovery["detectedFields"],
                "detectedFieldDetails": discovery["suggestions"],
            }
        detected_fields = inspect_template_document(content, fmt)
        return {"detectedFields": detected_fields, "detectedFieldDetails": []}

    async def _verify_mappings_against_source_document(
        self,
        template: Any,
        version: Any,
    ) -> None:
        """
        Download the exact immutable source FileVersion from S3 (read-only) and
        verify every configured field mapping exists in the actual document.
        """
        source_fv = getattr(version, "sourceFileVersion", None)
        if not source_fv or not getattr(source_fv, "objectKey", None):
            raise NotFoundError("Source file version not found for template version")

        try:
            content = await self.storage.get_file_content(source_fv.objectKey)
        except Exception as exc:
            raise ServiceUnavailableError(
                "Unable to retrieve source template file from storage"
            ) from exc

        fmt = getattr(template.format, "value", template.format)
        detected_targets = set(inspect_template_document(content, fmt))

        missing: list[str] = []
        for field in getattr(version, "fields", None) or []:
            normalized = self._validate_and_normalize_mapping(
                fmt, field.documentMapping
            )
            if fmt == TemplateFormat.DOCX.value:
                m_type = normalized.get("mappingType")
                if m_type in ("docx_table_cell", "docx_blank_line"):
                    if not verify_docx_mapping(content, normalized):
                        label = normalized.get("labelText") or normalized.get("anchorText") or m_type
                        missing.append(f"{field.key} -> {m_type}:{label}")
                    continue
                target_key = normalized["placeholder"]
            else:
                if normalized.get("mappingType") == "pdf_bbox":
                    page_num = int(normalized["page"])
                    try:
                        pdf = pymupdf.open(stream=content, filetype="pdf")
                    except Exception as exc:
                        raise ValidationError("Invalid or corrupted PDF file") from exc
                    try:
                        if page_num < 1 or page_num > len(pdf):
                            missing.append(f"{field.key} -> pdf_bbox:page_{page_num}_out_of_range")
                        else:
                            rect = pdf[page_num - 1].rect
                            if (
                                normalized["x1"] > rect.width + 0.5
                                or normalized["y1"] > rect.height + 0.5
                            ):
                                missing.append(f"{field.key} -> pdf_bbox:out_of_bounds")
                    finally:
                        pdf.close()
                    continue
                target_key = normalized["pdfFieldName"]
            if target_key not in detected_targets:
                missing.append(f"{field.key} -> {target_key}")

        if missing:
            raise ValidationError(
                "Cannot publish template: mapped targets missing from source document: "
                + ", ".join(missing)
            )

    async def publish_version(
        self,
        *,
        project_id: str,
        template_id: str,
        version_id: str,
        user_id: str,
    ) -> dict[str, Any]:
        _, membership = await self._get_project_and_membership(
            project_id, user_id
        )
        self._require_manager(membership)

        template, version = await self._get_draft_version_in_project(
            project_id, template_id, version_id
        )
        fields = getattr(version, "fields", None) or []
        if not fields:
            raise ValidationError(
                "Template version must have at least one configured field before publishing"
            )

        await self._verify_mappings_against_source_document(template, version)

        published = await self.template_repo.publish_version(
            template_id=template.id,
            version_id=version.id,
            published_by_id=user_id,
            published_at=datetime.now(timezone.utc),
        )
        return self._serialize_template(published, manager_view=True)

    # ------------------------------------------------------------------
    # Template Field Configuration
    # ------------------------------------------------------------------

    async def add_field(
        self,
        *,
        project_id: str,
        template_id: str,
        version_id: str,
        user_id: str,
        data: TemplateFieldCreateRequest,
    ) -> dict[str, Any]:
        _, membership = await self._get_project_and_membership(
            project_id, user_id
        )
        self._require_manager(membership)

        template, version = await self._get_draft_version_in_project(
            project_id, template_id, version_id
        )

        existing = await self.template_repo.get_field_by_version_and_key(
            version.id, data.key
        )
        if existing:
            raise ConflictError(
                f"Field key '{data.key}' already exists in this template version"
            )

        normalized_mapping = self._validate_and_normalize_mapping(
            template.format, data.documentMapping
        )

        field = await self.template_repo.create_field(
            template_version_id=version.id,
            key=data.key,
            label=data.label.strip(),
            field_type=data.fieldType.value,
            required=data.required,
            order_index=data.orderIndex,
            question_prompt=data.questionPrompt.strip(),
            default_value=data.defaultValue,
            validation_rules=(
                data.validationRules.model_dump(exclude_none=True)
                if data.validationRules
                else None
            ),
            document_mapping=normalized_mapping,
        )
        return {
            "id": field.id,
            "templateVersionId": field.templateVersionId,
            "key": field.key,
            "label": field.label,
            "fieldType": getattr(field.fieldType, "value", field.fieldType),
            "required": field.required,
            "orderIndex": field.orderIndex,
            "questionPrompt": field.questionPrompt,
            "defaultValue": field.defaultValue,
            "validationRules": field.validationRules,
            "documentMapping": field.documentMapping,
            "createdAt": field.createdAt,
            "updatedAt": field.updatedAt,
        }

    async def update_field(
        self,
        *,
        project_id: str,
        template_id: str,
        version_id: str,
        field_id: str,
        user_id: str,
        data: TemplateFieldUpdateRequest,
    ) -> dict[str, Any]:
        _, membership = await self._get_project_and_membership(
            project_id, user_id
        )
        self._require_manager(membership)

        template, version = await self._get_draft_version_in_project(
            project_id, template_id, version_id
        )
        field = await self.template_repo.get_field_by_id(field_id)
        if not field or field.templateVersionId != version.id:
            raise NotFoundError("Template field not found")

        update_data: dict[str, Any] = {}
        if data.key is not None and data.key != field.key:
            dup = await self.template_repo.get_field_by_version_and_key(
                version.id, data.key
            )
            if dup and dup.id != field.id:
                raise ConflictError(
                    f"Field key '{data.key}' already exists in this template version"
                )
            update_data["key"] = data.key

        if data.label is not None:
            update_data["label"] = data.label.strip()
        if data.fieldType is not None:
            update_data["fieldType"] = data.fieldType.value
        if data.required is not None:
            update_data["required"] = data.required
        if data.orderIndex is not None:
            update_data["orderIndex"] = data.orderIndex
        if data.questionPrompt is not None:
            update_data["questionPrompt"] = data.questionPrompt.strip()
        if data.defaultValue is not None:
            update_data["defaultValue"] = data.defaultValue
        if data.validationRules is not None:
            update_data["validationRules"] = data.validationRules.model_dump(
                exclude_none=True
            )
        if data.documentMapping is not None:
            update_data["documentMapping"] = self._validate_and_normalize_mapping(
                template.format, data.documentMapping
            )

        effective_type = update_data.get(
            "fieldType", getattr(field.fieldType, "value", field.fieldType)
        )
        effective_rules = update_data.get("validationRules", field.validationRules)
        if effective_type == TemplateFieldType.SELECT.value:
            if not effective_rules or not effective_rules.get("options"):
                raise ValidationError(
                    "SELECT fields must define validationRules.options"
                )
            FieldValidationRules.model_validate(effective_rules)

        updated = (
            await self.template_repo.update_field(field.id, update_data)
            if update_data
            else field
        )
        return {
            "id": updated.id,
            "templateVersionId": updated.templateVersionId,
            "key": updated.key,
            "label": updated.label,
            "fieldType": getattr(updated.fieldType, "value", updated.fieldType),
            "required": updated.required,
            "orderIndex": updated.orderIndex,
            "questionPrompt": updated.questionPrompt,
            "defaultValue": updated.defaultValue,
            "validationRules": updated.validationRules,
            "documentMapping": updated.documentMapping,
            "createdAt": updated.createdAt,
            "updatedAt": updated.updatedAt,
        }

    async def delete_field(
        self,
        *,
        project_id: str,
        template_id: str,
        version_id: str,
        field_id: str,
        user_id: str,
    ) -> dict[str, str]:
        _, membership = await self._get_project_and_membership(
            project_id, user_id
        )
        self._require_manager(membership)

        _, version = await self._get_draft_version_in_project(
            project_id, template_id, version_id
        )
        field = await self.template_repo.get_field_by_id(field_id)
        if not field or field.templateVersionId != version.id:
            raise NotFoundError("Template field not found")

        await self.template_repo.delete_field(field.id)
        return {"status": "deleted", "fieldId": field.id}

    async def reorder_fields(
        self,
        *,
        project_id: str,
        template_id: str,
        version_id: str,
        user_id: str,
        field_ids: list[str],
    ) -> list[dict[str, Any]]:
        _, membership = await self._get_project_and_membership(
            project_id, user_id
        )
        self._require_manager(membership)

        _, version = await self._get_draft_version_in_project(
            project_id, template_id, version_id
        )
        existing_ids = {f.id for f in (getattr(version, "fields", None) or [])}
        if len(field_ids) != len(set(field_ids)) or set(field_ids) != existing_ids:
            raise ValidationError(
                "fieldIds must contain every field in the template version exactly once"
            )

        reordered = await self.template_repo.reorder_fields(version.id, field_ids)
        return [
            {
                "id": f.id,
                "templateVersionId": f.templateVersionId,
                "key": f.key,
                "label": f.label,
                "fieldType": getattr(f.fieldType, "value", f.fieldType),
                "required": f.required,
                "orderIndex": f.orderIndex,
                "questionPrompt": f.questionPrompt,
                "defaultValue": f.defaultValue,
                "validationRules": f.validationRules,
                "documentMapping": f.documentMapping,
                "createdAt": f.createdAt,
                "updatedAt": f.updatedAt,
            }
            for f in reordered
        ]


template_service = TemplateService()
