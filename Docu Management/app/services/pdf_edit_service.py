"""Service layer for PDF editing and inspection using PDFModifierAdapter."""

from __future__ import annotations

import asyncio
import tempfile
import uuid
from pathlib import Path
from typing import Optional

from app.integrations.pdf_modifier import (
    PDFCorruptedError,
    PDFFileTooLargeError,
    PDFIntegrationError,
    PDFInvalidPatternError,
    PDFModifierAdapter,
    PDFPasswordRequiredError,
    PDFSourceNotFoundError,
    PDFValidationError,
)
from app.repositories.file_repository import FileRepository
from app.services.exceptions import (
    ConflictError,
    ServiceError,
    ValidationError,
)
from app.services.file_service import FileService
from app.services.storage_service import StorageService


class PDFEditService:
    """Orchestrates authorized PDF inspection and versioned text replacement."""

    def __init__(
        self,
        file_service: Optional[FileService] = None,
        file_repo: Optional[FileRepository] = None,
        storage_service: Optional[StorageService] = None,
        adapter: Optional[PDFModifierAdapter] = None,
    ) -> None:
        self.file_service = file_service or FileService()
        self.file_repo = file_repo or self.file_service.file_repo
        self.storage_service = storage_service or StorageService()
        self.adapter = adapter or PDFModifierAdapter()

    @staticmethod
    def _ensure_pdf_editable(file_model) -> None:
        if file_model.status != "UPLOADED":
            raise ConflictError("Only uploaded files can be edited")
        if file_model.contentType != "application/pdf":
            raise ValidationError("Only PDF files can be edited with PDF Modifier")

    @staticmethod
    def _map_integration_error(exc: PDFIntegrationError) -> ServiceError:
        if isinstance(
            exc,
            (
                PDFInvalidPatternError,
                PDFPasswordRequiredError,
                PDFCorruptedError,
                PDFFileTooLargeError,
                PDFValidationError,
                PDFSourceNotFoundError,
            ),
        ):
            return ValidationError(exc.message)
        return ServiceError(exc.message)

    async def replace_text(
        self,
        file_id: str,
        user,
        replacements: dict[str, str],
        use_regex: bool = False,
        whole_span: bool = False,
        pages: Optional[tuple[int, int]] = None,
        password: Optional[str] = None,
        expected_source_version: Optional[int] = None,
    ) -> dict:
        """
        Download the current PDF version, apply text replacements in an isolated
        temporary directory, validate output, and persist as a new FileVersion.
        Never overwrites the original S3 object.
        """
        file_model = await self.file_service._get_file_and_check_access(
            file_id, user.id
        )
        self._ensure_pdf_editable(file_model)

        if (
            expected_source_version is not None
            and int(file_model.currentVersion) != expected_source_version
        ):
            raise ConflictError(
                f"Document version mismatch: expected v{expected_source_version}, "
                f"but current version is v{file_model.currentVersion}"
            )

        project, membership = await self.file_service._get_project_and_check_access(
            str(file_model.projectId), user.id
        )
        self.file_service._check_upload_permission(membership)

        with tempfile.TemporaryDirectory(
            prefix="pdf_edit_",
            ignore_cleanup_errors=True,
        ) as tmpdir:
            tmp_root = Path(tmpdir)
            input_path = tmp_root / "input.pdf"
            output_path = tmp_root / "output.pdf"

            await self.storage_service.download_file_to_path(
                object_key=file_model.objectKey,
                destination_path=str(input_path),
            )

            try:
                source_structure = await asyncio.to_thread(
                    self.adapter.inspect,
                    input_path,
                    password,
                )
                mod_result = await asyncio.to_thread(
                    self.adapter.replace_text,
                    input_path,
                    output_path,
                    replacements,
                    use_regex,
                    whole_span,
                    pages,
                    password,
                )
                if mod_result.replacements_made > 0:
                    await asyncio.to_thread(
                        self.adapter.verify,
                        output_path,
                        source_structure.total_pages,
                        False,
                        password,
                    )
            except PDFIntegrationError as exc:
                raise self._map_integration_error(exc) from exc

            previous_version = int(file_model.currentVersion)

            if mod_result.replacements_made == 0:
                return {
                    "file_id": str(file_model.id),
                    "project_id": str(project.id),
                    "organization_id": str(project.organizationId),
                    "version_created": False,
                    "previous_version_number": previous_version,
                    "new_version_number": previous_version,
                    "replacements_made": 0,
                    "pages_modified": 0,
                    "warnings": list(mod_result.warnings),
                    "new_object_key": file_model.objectKey,
                    "file_name": file_model.name,
                    "content_type": file_model.contentType,
                    "original_name": getattr(file_model, "originalName", None),
                }

            output_bytes = output_path.read_bytes()
            new_version_number = previous_version + 1
            new_object_key = (
                f"organizations/{project.organizationId}/"
                f"projects/{project.id}/"
                f"files/{file_model.id}/versions/"
                f"v{new_version_number}_edit_{uuid.uuid4().hex}.pdf"
            )

            await self.storage_service.upload_file_content(
                object_key=new_object_key,
                content=output_bytes,
                content_type="application/pdf",
            )

            try:
                update_kwargs = {
                    "file_id": str(file_model.id),
                    "version_number": new_version_number,
                    "object_key": new_object_key,
                    "content_type": "application/pdf",
                    "size": len(output_bytes),
                    "uploaded_by_id": user.id,
                }
                if expected_source_version is not None:
                    update_kwargs["expected_current_version"] = expected_source_version

                await self.file_repo.update_file_with_version(**update_kwargs)
            except ConflictError:
                try:
                    await self.storage_service.delete_file(new_object_key)
                except Exception:
                    pass
                raise
            except Exception as db_exc:
                try:
                    await self.storage_service.delete_file(new_object_key)
                except Exception:
                    pass
                raise ServiceError(
                    "Failed to record edited PDF version in database"
                ) from db_exc

            return {
                "file_id": str(file_model.id),
                "project_id": str(project.id),
                "organization_id": str(project.organizationId),
                "version_created": True,
                "previous_version_number": previous_version,
                "new_version_number": new_version_number,
                "replacements_made": mod_result.replacements_made,
                "pages_modified": mod_result.pages_modified,
                "warnings": list(mod_result.warnings),
                "new_object_key": new_object_key,
                "file_name": file_model.name,
                "content_type": "application/pdf",
                "original_name": getattr(file_model, "originalName", None),
            }

    async def inspect_pdf(
        self,
        file_id: str,
        user,
        password: Optional[str] = None,
        terms: Optional[list[str]] = None,
    ) -> dict:
        """Inspect PDF structure and optional font matches for a stored PDF file."""
        file_model = await self.file_service._get_file_and_check_access(
            file_id, user.id
        )
        self._ensure_pdf_editable(file_model)

        with tempfile.TemporaryDirectory(
            prefix="pdf_inspect_",
            ignore_cleanup_errors=True,
        ) as tmpdir:
            input_path = Path(tmpdir) / "input.pdf"
            await self.storage_service.download_file_to_path(
                object_key=file_model.objectKey,
                destination_path=str(input_path),
            )

            try:
                structure = await asyncio.to_thread(
                    self.adapter.inspect,
                    input_path,
                    password,
                )
                font_matches = []
                if terms:
                    font_res = await asyncio.to_thread(
                        self.adapter.inspect_fonts,
                        input_path,
                        terms,
                        password,
                    )
                    font_matches = [m.model_dump() for m in font_res.matches]
            except PDFIntegrationError as exc:
                raise self._map_integration_error(exc) from exc

            return {
                "file_id": str(file_model.id),
                "total_pages": structure.total_pages,
                "pages": [
                    {
                        "page": p.page,
                        "width": p.width,
                        "height": p.height,
                        "element_count": len(p.elements),
                    }
                    for p in structure.pages
                ],
                "font_matches": font_matches,
            }


pdf_edit_service = PDFEditService()
