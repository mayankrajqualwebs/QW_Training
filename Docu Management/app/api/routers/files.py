
"""
Files API Router
================
Defines HTTP routes for managing files stored in AWS S3
and associated with projects.
Delegates request execution to FileController.
"""

from fastapi import APIRouter, BackgroundTasks, Depends, status

from app.controllers.file_controller import file_controller
from app.core.dependencies import get_current_user
from app.services.documents.pipeline_runner import run_s3_document_pipeline_async
from app.services.documents.storage import get_document_status

from app.schemas.file import (
    FileUploadRequest,
    FileUploadResponse,
    FileResponse,
    FileDownloadResponse,
    FileRenameRequest,
    FileVersionUploadRequest,
    FileVersionUploadResponse,
    FileVersionVerifyRequest,
    FileVersionResponse,
    FileVersionRestoreResponse,
)


router = APIRouter(tags=["Files"])


# -----------------------------------------------------------------------------
# File Upload
# -----------------------------------------------------------------------------

@router.post(
    "/projects/{project_id}/files",
    response_model=FileUploadResponse,
    status_code=status.HTTP_201_CREATED,
)
async def upload_file(
    project_id: str,
    data: FileUploadRequest,
    user=Depends(get_current_user),
):
    """Initiates a file upload and returns a presigned S3 upload URL."""

    return await file_controller.upload_file(
        project_id=project_id,
        data=data,
        user=user,
    )


@router.post(
    "/files/{file_id}/verify",
    response_model=FileResponse,
)
async def verify_upload(
    file_id: str,
    background_tasks: BackgroundTasks,
    user=Depends(get_current_user),
):
    """Verifies that the file was successfully uploaded to S3 and triggers AI pipeline."""

    file_record = await file_controller.verify_upload(
        file_id=file_id,
        user=user,
    )
    file_model = await file_controller.service._get_file_and_check_access(
        file_id, user.id
    )
    project, _ = await file_controller.service._get_project_and_check_access(
        str(file_model.projectId), user.id
    )

    background_tasks.add_task(
        run_s3_document_pipeline_async,
        file_id=str(file_model.id),
        s3_key=getattr(file_model, "objectKey", None) or getattr(file_model, "s3Key", None),
        file_name=file_model.name,
        organization_id=str(project.organizationId),
        project_id=str(project.id),
        content_type=getattr(file_model, "contentType", None),
        original_name=getattr(file_model, "originalName", None),
    )

    return file_record


# -----------------------------------------------------------------------------
# File Version Upload
# -----------------------------------------------------------------------------

@router.post(
    "/files/{file_id}/versions",
    response_model=FileVersionUploadResponse,
    status_code=status.HTTP_201_CREATED,
)
async def initiate_version_upload(
    file_id: str,
    data: FileVersionUploadRequest,
    user=Depends(get_current_user),
):
    """Initiates a new file version upload."""

    return await file_controller.initiate_version_upload(
        file_id=file_id,
        data=data,
        user=user,
    )


@router.post(
    "/files/{file_id}/versions/{version_number}/verify",
    response_model=FileResponse,
)
async def verify_version_upload(
    file_id: str,
    version_number: int,
    data: FileVersionVerifyRequest,
    user=Depends(get_current_user),
):
    """Verifies and finalizes a new file version."""

    return await file_controller.verify_version_upload(
        file_id=file_id,
        version_number=version_number,
        data=data,
        user=user,
    )


# -----------------------------------------------------------------------------
# File Retrieval
# -----------------------------------------------------------------------------

@router.get(
    "/projects/{project_id}/files",
    response_model=list[FileResponse],
)
async def list_files(
    project_id: str,
    user=Depends(get_current_user),
):
    """Lists files belonging to a project."""

    return await file_controller.list_files(
        project_id=project_id,
        user=user,
    )


@router.get(
    "/files/{file_id}",
    response_model=FileResponse,
)
async def get_file(
    file_id: str,
    user=Depends(get_current_user),
):
    """Retrieves file metadata."""

    return await file_controller.get_file(
        file_id=file_id,
        user=user,
    )


# -----------------------------------------------------------------------------
# File Download
# -----------------------------------------------------------------------------

@router.get(
    "/files/{file_id}/download",
    response_model=FileDownloadResponse,
)
async def download_file(
    file_id: str,
    user=Depends(get_current_user),
):
    """Generates a temporary presigned S3 download URL."""

    return await file_controller.download_file(
        file_id=file_id,
        user=user,
    )


# -----------------------------------------------------------------------------
# File Management
# -----------------------------------------------------------------------------

@router.patch(
    "/files/{file_id}/rename",
    response_model=FileResponse,
)
async def rename_file(
    file_id: str,
    data: FileRenameRequest,
    user=Depends(get_current_user),
):
    """Renames a file's display name."""

    return await file_controller.rename_file(
        file_id=file_id,
        new_name=data.new_name,
        user=user,
    )


@router.delete(
    "/files/{file_id}",
    status_code=status.HTTP_200_OK,
)
async def delete_file(
    file_id: str,
    user=Depends(get_current_user),
):
    """Deletes a file and its associated versions."""

    return await file_controller.delete_file(
        file_id=file_id,
        user=user,
    )


# -----------------------------------------------------------------------------
# File Version Management
# -----------------------------------------------------------------------------

@router.get(
    "/files/{file_id}/versions",
    response_model=list[FileVersionResponse],
)
async def list_file_versions(
    file_id: str,
    user=Depends(get_current_user),
):
    """Lists all versions of an authorized file."""

    return await file_controller.list_file_versions(
        file_id=file_id,
        user=user,
    )


@router.get(
    "/files/{file_id}/versions/{version_number}/download",
    response_model=FileDownloadResponse,
)
async def download_file_version(
    file_id: str,
    version_number: int,
    user=Depends(get_current_user),
):
    """Generates a download URL for a specific file version."""

    return await file_controller.download_file_version(
        file_id=file_id,
        version_number=version_number,
        user=user,
    )


@router.post(
    "/files/{file_id}/versions/{version_number}/restore",
    response_model=FileVersionRestoreResponse,
)
async def restore_file_version(
    file_id: str,
    version_number: int,
    user=Depends(get_current_user),
):
    """Restores an earlier version as a new file version."""

    return await file_controller.restore_file_version(
        file_id=file_id,
        version_number=version_number,
        user=user,
    )


# -----------------------------------------------------------------------------
# AI Pipeline Status & Retry
# -----------------------------------------------------------------------------

@router.get("/files/{file_id}/ai-status")
async def get_file_ai_status(
    file_id: str,
    user=Depends(get_current_user),
):
    """Returns the current AI preprocessing status and progress percentage."""
    await file_controller.get_file(file_id=file_id, user=user)
    status_record = get_document_status(file_id)
    if not status_record:
        return {
            "document_id": file_id,
            "status": "PENDING",
            "progress_pct": 0,
            "error_message": None,
        }
    return status_record


@router.post(
    "/files/{file_id}/retry-processing",
    status_code=status.HTTP_202_ACCEPTED,
)
async def retry_file_processing(
    file_id: str,
    background_tasks: BackgroundTasks,
    user=Depends(get_current_user),
):
    """Retries AI preprocessing for a verified/uploaded file."""
    file_model = await file_controller.service._get_file_and_check_access(
        file_id, user.id
    )
    project, _ = await file_controller.service._get_project_and_check_access(
        str(file_model.projectId), user.id
    )

    background_tasks.add_task(
        run_s3_document_pipeline_async,
        file_id=str(file_model.id),
        s3_key=getattr(file_model, "objectKey", None) or getattr(file_model, "s3Key", None),
        file_name=file_model.name,
        organization_id=str(project.organizationId),
        project_id=str(project.id),
        content_type=getattr(file_model, "contentType", None),
        original_name=getattr(file_model, "originalName", None),
    )

    return {
        "document_id": str(file_model.id),
        "status": "PENDING",
        "message": "AI document processing queued.",
    }
