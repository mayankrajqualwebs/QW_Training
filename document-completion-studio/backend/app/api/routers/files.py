"""
Files API Router
================
Project-scoped file listing plus creator-private-aware file metadata & download.
"""

from fastapi import APIRouter, Depends

from app.controllers.file_controller import file_controller
from app.core.dependencies import get_current_user
from app.schemas.file import ProjectFileListItem

router = APIRouter(
    prefix="/projects/{project_id}/files",
    tags=["Files"],
)

file_detail_router = APIRouter(
    prefix="/files",
    tags=["Files"],
)


@router.get("", response_model=list[ProjectFileListItem])
async def list_project_files(
    project_id: str,
    user=Depends(get_current_user),
):
    return await file_controller.list_project_files(
        project_id=project_id,
        user=user,
    )


@file_detail_router.get("/{file_id}", response_model=ProjectFileListItem)
async def get_file_metadata(
    file_id: str,
    user=Depends(get_current_user),
):
    return await file_controller.get_file_metadata(
        file_id=file_id,
        user=user,
    )


@file_detail_router.get("/{file_id}/download")
async def download_file(
    file_id: str,
    user=Depends(get_current_user),
):
    return await file_controller.download_file(
        file_id=file_id,
        user=user,
    )
