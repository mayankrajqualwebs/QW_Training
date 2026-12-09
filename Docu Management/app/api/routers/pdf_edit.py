"""
PDF Edit API Router
===================
Exposes endpoints for inspecting and editing uploaded PDF files using PDF Modifier.
"""

from __future__ import annotations

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, status

from app.core.dependencies import get_current_user
from app.schemas.pdf_edit import (
    PDFInspectRequest,
    PDFInspectResponse,
    PDFReplaceTextRequest,
    PDFReplaceTextResponse,
)
from app.services.documents.pipeline_runner import run_s3_document_pipeline_async
from app.services.exceptions import (
    ConflictError,
    ForbiddenError,
    NotFoundError,
    ServiceError,
    ServiceUnavailableError,
    ValidationError as ServiceValidationError,
)
from app.services.pdf_edit_service import pdf_edit_service

router = APIRouter(tags=["PDF Edit"])


def _raise_http_from_service_error(exc: ServiceError) -> None:
    if isinstance(exc, NotFoundError):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=exc.detail) from exc
    if isinstance(exc, ForbiddenError):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=exc.detail) from exc
    if isinstance(exc, ConflictError):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=exc.detail) from exc
    if isinstance(exc, ServiceValidationError):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=exc.detail
        ) from exc
    if isinstance(exc, ServiceUnavailableError):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=exc.detail
        ) from exc
    raise HTTPException(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=exc.detail
    ) from exc


@router.post(
    "/files/{file_id}/edit/replace-text",
    response_model=PDFReplaceTextResponse,
)
async def replace_pdf_text(
    file_id: str,
    data: PDFReplaceTextRequest,
    background_tasks: BackgroundTasks,
    user=Depends(get_current_user),
):
    """Find and replace text in an uploaded PDF, saving the result as a new version."""
    try:
        result = await pdf_edit_service.replace_text(
            file_id=file_id,
            user=user,
            replacements=data.replacements,
            use_regex=data.use_regex,
            whole_span=data.whole_span,
            pages=data.pages,
            password=data.password,
        )
    except ServiceError as exc:
        _raise_http_from_service_error(exc)

    reprocess_queued = False
    if result["version_created"] and data.reprocess_ai:
        background_tasks.add_task(
            run_s3_document_pipeline_async,
            file_id=result["file_id"],
            s3_key=result["new_object_key"],
            file_name=result["file_name"],
            organization_id=result["organization_id"],
            project_id=result["project_id"],
            content_type=result["content_type"],
            original_name=result["original_name"],
        )
        reprocess_queued = True

    return PDFReplaceTextResponse(
        file_id=result["file_id"],
        project_id=result["project_id"],
        organization_id=result["organization_id"],
        version_created=result["version_created"],
        previous_version_number=result["previous_version_number"],
        new_version_number=result["new_version_number"],
        replacements_made=result["replacements_made"],
        pages_modified=result["pages_modified"],
        warnings=result["warnings"],
        reprocess_queued=reprocess_queued,
    )


@router.post(
    "/files/{file_id}/inspect",
    response_model=PDFInspectResponse,
)
async def inspect_pdf(
    file_id: str,
    data: PDFInspectRequest | None = None,
    user=Depends(get_current_user),
):
    """Inspect page structure and optional font matches for an uploaded PDF."""
    payload = data or PDFInspectRequest()
    try:
        result = await pdf_edit_service.inspect_pdf(
            file_id=file_id,
            user=user,
            password=payload.password,
            terms=payload.terms,
        )
    except ServiceError as exc:
        _raise_http_from_service_error(exc)

    return PDFInspectResponse(**result)
