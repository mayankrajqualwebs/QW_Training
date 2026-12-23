"""
Templates API Router
====================
Defines project-scoped HTTP routes for Document Completion Engine template
management, versioning, and field configuration.
"""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, File, Form, Query, UploadFile, status

from app.controllers.template_controller import template_controller
from app.core.dependencies import get_current_user
from app.schemas.template import (
    TemplateCreateRequest,
    TemplateDetectedFieldsResponse,
    TemplateFieldCreateRequest,
    TemplateFieldReorderRequest,
    TemplateFieldResponse,
    TemplateFieldUpdateRequest,
    TemplateFormat,
    TemplateListResponse,
    TemplateResponse,
    TemplateSourceUploadResponse,
    TemplateStatus,
    TemplateUpdateRequest,
    TemplateVersionCreateRequest,
    TemplateVersionResponse,
)

router = APIRouter(
    prefix="/projects/{project_id}/templates",
    tags=["Templates"],
)


@router.post(
    "/upload-source",
    response_model=TemplateSourceUploadResponse,
    status_code=status.HTTP_201_CREATED,
)
async def upload_template_source(
    project_id: str,
    format: TemplateFormat = Form(...),
    file: UploadFile = File(...),
    user=Depends(get_current_user),
):
    """Upload a DOCX or fillable PDF source file and detect template fields."""
    return await template_controller.upload_template_source(
        project_id=project_id,
        file=file,
        template_format=format,
        user=user,
    )


@router.post(
    "",
    response_model=TemplateResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_template(
    project_id: str,
    data: TemplateCreateRequest,
    user=Depends(get_current_user),
):
    """Create a new document template with an initial v1 draft."""
    return await template_controller.create_template(
        project_id=project_id,
        data=data,
        user=user,
    )


@router.get(
    "",
    response_model=TemplateListResponse,
)
async def list_templates(
    project_id: str,
    status_filter: Optional[TemplateStatus] = Query(default=None, alias="status"),
    user=Depends(get_current_user),
):
    """List templates in a project (non-managers only see published templates)."""
    return await template_controller.list_templates(
        project_id=project_id,
        user=user,
        status_filter=status_filter.value if status_filter else None,
    )


@router.get(
    "/{template_id}",
    response_model=TemplateResponse,
)
async def get_template(
    project_id: str,
    template_id: str,
    user=Depends(get_current_user),
):
    """Retrieve a single template by ID."""
    return await template_controller.get_template(
        project_id=project_id,
        template_id=template_id,
        user=user,
    )


@router.patch(
    "/{template_id}",
    response_model=TemplateResponse,
)
async def update_template(
    project_id: str,
    template_id: str,
    data: TemplateUpdateRequest,
    user=Depends(get_current_user),
):
    """Update template metadata (name, description)."""
    return await template_controller.update_template(
        project_id=project_id,
        template_id=template_id,
        data=data,
        user=user,
    )


@router.post(
    "/{template_id}/archive",
    response_model=TemplateResponse,
)
async def archive_template(
    project_id: str,
    template_id: str,
    user=Depends(get_current_user),
):
    """Archive a template without physical deletion."""
    return await template_controller.archive_template(
        project_id=project_id,
        template_id=template_id,
        user=user,
    )


@router.post(
    "/{template_id}/versions",
    response_model=TemplateVersionResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_draft_version(
    project_id: str,
    template_id: str,
    data: TemplateVersionCreateRequest,
    user=Depends(get_current_user),
):
    """Create a new draft version for a template."""
    return await template_controller.create_draft_version(
        project_id=project_id,
        template_id=template_id,
        data=data,
        user=user,
    )


@router.get(
    "/{template_id}/versions/{version_id}/source-url",
)
async def get_version_source_url(
    project_id: str,
    template_id: str,
    version_id: str,
    user=Depends(get_current_user),
):
    """Return an authorized presigned URL for inspecting the exact version source file."""
    return await template_controller.get_version_source_url(
        project_id=project_id,
        template_id=template_id,
        version_id=version_id,
        user=user,
    )


@router.get(
    "/{template_id}/versions/{version_id}/detected-fields",
    response_model=TemplateDetectedFieldsResponse,
)
async def get_version_detected_fields(
    project_id: str,
    template_id: str,
    version_id: str,
    user=Depends(get_current_user),
):
    """Inspect the exact source file of a template version and return detected fields."""
    return await template_controller.inspect_version_source(
        project_id=project_id,
        template_id=template_id,
        version_id=version_id,
        user=user,
    )


@router.post(
    "/{template_id}/versions/{version_id}/publish",
    response_model=TemplateResponse,
)
async def publish_version(
    project_id: str,
    template_id: str,
    version_id: str,
    user=Depends(get_current_user),
):
    """Validate and transactionally publish a draft template version."""
    return await template_controller.publish_version(
        project_id=project_id,
        template_id=template_id,
        version_id=version_id,
        user=user,
    )


@router.post(
    "/{template_id}/versions/{version_id}/fields",
    response_model=TemplateFieldResponse,
    status_code=status.HTTP_201_CREATED,
)
async def add_field(
    project_id: str,
    template_id: str,
    version_id: str,
    data: TemplateFieldCreateRequest,
    user=Depends(get_current_user),
):
    """Add a structured field to a draft template version."""
    return await template_controller.add_field(
        project_id=project_id,
        template_id=template_id,
        version_id=version_id,
        data=data,
        user=user,
    )


@router.put(
    "/{template_id}/versions/{version_id}/fields/reorder",
    response_model=list[TemplateFieldResponse],
)
async def reorder_fields(
    project_id: str,
    template_id: str,
    version_id: str,
    data: TemplateFieldReorderRequest,
    user=Depends(get_current_user),
):
    """Reorder all fields in a draft template version."""
    return await template_controller.reorder_fields(
        project_id=project_id,
        template_id=template_id,
        version_id=version_id,
        data=data,
        user=user,
    )


@router.patch(
    "/{template_id}/versions/{version_id}/fields/{field_id}",
    response_model=TemplateFieldResponse,
)
async def update_field(
    project_id: str,
    template_id: str,
    version_id: str,
    field_id: str,
    data: TemplateFieldUpdateRequest,
    user=Depends(get_current_user),
):
    """Update a field in a draft template version."""
    return await template_controller.update_field(
        project_id=project_id,
        template_id=template_id,
        version_id=version_id,
        field_id=field_id,
        data=data,
        user=user,
    )


@router.delete(
    "/{template_id}/versions/{version_id}/fields/{field_id}",
)
async def delete_field(
    project_id: str,
    template_id: str,
    version_id: str,
    field_id: str,
    user=Depends(get_current_user),
):
    """Delete a field from a draft template version."""
    return await template_controller.delete_field(
        project_id=project_id,
        template_id=template_id,
        version_id=version_id,
        field_id=field_id,
        user=user,
    )
