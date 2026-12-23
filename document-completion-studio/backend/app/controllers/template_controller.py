"""
Template Controller
===================
Handles HTTP transport concerns for template management and maps
service-layer exceptions to HTTP status codes.
"""

from __future__ import annotations

from typing import Any, Optional

from fastapi import HTTPException, UploadFile, status

from app.schemas.template import (
    TemplateCreateRequest,
    TemplateFieldCreateRequest,
    TemplateFieldReorderRequest,
    TemplateFieldUpdateRequest,
    TemplateFormat,
    TemplateUpdateRequest,
    TemplateVersionCreateRequest,
)
from app.services.exceptions import (
    ConflictError,
    ForbiddenError,
    NotFoundError,
    ServiceError,
    ServiceUnavailableError,
    ValidationError as ServiceValidationError,
)
from app.services.template_service import TemplateService, template_service


class TemplateController:
    """Controller for document template CRUD, versioning, and field configuration."""

    def __init__(self, service: TemplateService = template_service):
        self.service = service

    def _handle_service_error(self, exc: ServiceError) -> None:
        if isinstance(exc, NotFoundError):
            code = status.HTTP_404_NOT_FOUND
        elif isinstance(exc, ForbiddenError):
            code = status.HTTP_403_FORBIDDEN
        elif isinstance(exc, ConflictError):
            code = status.HTTP_409_CONFLICT
        elif isinstance(exc, ServiceValidationError):
            code = status.HTTP_422_UNPROCESSABLE_CONTENT
        elif isinstance(exc, ServiceUnavailableError):
            code = status.HTTP_503_SERVICE_UNAVAILABLE
        else:
            code = status.HTTP_500_INTERNAL_SERVER_ERROR

        raise HTTPException(status_code=code, detail=exc.message) from exc

    async def upload_template_source(
        self,
        *,
        project_id: str,
        file: UploadFile,
        template_format: TemplateFormat,
        user: Any,
    ):
        try:
            content = await file.read()
            return await self.service.upload_template_source(
                project_id=project_id,
                user_id=user.id,
                filename=file.filename or "template",
                content_type=file.content_type or "",
                content=content,
                template_format=template_format,
            )
        except ServiceError as exc:
            self._handle_service_error(exc)


    async def create_template(
        self,
        *,
        project_id: str,
        data: TemplateCreateRequest,
        user: Any,
    ):
        try:
            return await self.service.create_template(
                project_id=project_id,
                user_id=user.id,
                data=data,
            )
        except ServiceError as exc:
            self._handle_service_error(exc)


    async def list_templates(
        self,
        *,
        project_id: str,
        user: Any,
        status_filter: Optional[str] = None,
    ):
        try:
            return await self.service.list_templates(
                project_id=project_id,
                user_id=user.id,
                status=status_filter,
            )
        except ServiceError as exc:
            self._handle_service_error(exc)


    async def get_template(
        self,
        *,
        project_id: str,
        template_id: str,
        user: Any,
    ):
        try:
            return await self.service.get_template(
                project_id=project_id,
                template_id=template_id,
                user_id=user.id,
            )
        except ServiceError as exc:
            self._handle_service_error(exc)


    async def update_template(
        self,
        *,
        project_id: str,
        template_id: str,
        data: TemplateUpdateRequest,
        user: Any,
    ):
        try:
            return await self.service.update_template(
                project_id=project_id,
                template_id=template_id,
                user_id=user.id,
                data=data,
            )
        except ServiceError as exc:
            self._handle_service_error(exc)


    async def archive_template(
        self,
        *,
        project_id: str,
        template_id: str,
        user: Any,
    ):
        try:
            return await self.service.archive_template(
                project_id=project_id,
                template_id=template_id,
                user_id=user.id,
            )
        except ServiceError as exc:
            self._handle_service_error(exc)


    async def create_draft_version(
        self,
        *,
        project_id: str,
        template_id: str,
        data: TemplateVersionCreateRequest,
        user: Any,
    ):
        try:
            return await self.service.create_draft_version(
                project_id=project_id,
                template_id=template_id,
                user_id=user.id,
                data=data,
            )
        except ServiceError as exc:
            self._handle_service_error(exc)

    async def get_version_source_url(
        self,
        *,
        project_id: str,
        template_id: str,
        version_id: str,
        user: Any,
    ):
        try:
            return await self.service.get_version_source_url(
                project_id=project_id,
                template_id=template_id,
                version_id=version_id,
                user_id=user.id,
            )
        except ServiceError as exc:
            self._handle_service_error(exc)

    async def inspect_version_source(
        self,
        *,
        project_id: str,
        template_id: str,
        version_id: str,
        user: Any,
    ):
        try:
            return await self.service.inspect_version_source(
                project_id=project_id,
                template_id=template_id,
                version_id=version_id,
                user_id=user.id,
            )
        except ServiceError as exc:
            self._handle_service_error(exc)


    async def publish_version(
        self,
        *,
        project_id: str,
        template_id: str,
        version_id: str,
        user: Any,
    ):
        try:
            return await self.service.publish_version(
                project_id=project_id,
                template_id=template_id,
                version_id=version_id,
                user_id=user.id,
            )
        except ServiceError as exc:
            self._handle_service_error(exc)


    async def add_field(
        self,
        *,
        project_id: str,
        template_id: str,
        version_id: str,
        data: TemplateFieldCreateRequest,
        user: Any,
    ):
        try:
            return await self.service.add_field(
                project_id=project_id,
                template_id=template_id,
                version_id=version_id,
                user_id=user.id,
                data=data,
            )
        except ServiceError as exc:
            self._handle_service_error(exc)


    async def update_field(
        self,
        *,
        project_id: str,
        template_id: str,
        version_id: str,
        field_id: str,
        data: TemplateFieldUpdateRequest,
        user: Any,
    ):
        try:
            return await self.service.update_field(
                project_id=project_id,
                template_id=template_id,
                version_id=version_id,
                field_id=field_id,
                user_id=user.id,
                data=data,
            )
        except ServiceError as exc:
            self._handle_service_error(exc)


    async def delete_field(
        self,
        *,
        project_id: str,
        template_id: str,
        version_id: str,
        field_id: str,
        user: Any,
    ):
        try:
            return await self.service.delete_field(
                project_id=project_id,
                template_id=template_id,
                version_id=version_id,
                field_id=field_id,
                user_id=user.id,
            )
        except ServiceError as exc:
            self._handle_service_error(exc)


    async def reorder_fields(
        self,
        *,
        project_id: str,
        template_id: str,
        version_id: str,
        data: TemplateFieldReorderRequest,
        user: Any,
    ):
        try:
            return await self.service.reorder_fields(
                project_id=project_id,
                template_id=template_id,
                version_id=version_id,
                user_id=user.id,
                field_ids=data.fieldIds,
            )
        except ServiceError as exc:
            self._handle_service_error(exc)



template_controller = TemplateController()
