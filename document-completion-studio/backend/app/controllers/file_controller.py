"""
File Controller
===============
Maps file service outcomes and errors to HTTP responses.
"""

from fastapi import HTTPException, Response, status

from app.services.exceptions import ForbiddenError, NotFoundError
from app.services.file_service import FileService, file_service


class FileController:
    def __init__(self, service: FileService | None = None) -> None:
        self.service = service or file_service

    async def list_project_files(self, project_id: str, user):
        try:
            return await self.service.list_project_files(
                project_id=project_id,
                user_id=user.id,
            )
        except NotFoundError as exc:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=str(exc),
            ) from exc
        except ForbiddenError as exc:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=str(exc),
            ) from exc

    async def get_file_metadata(self, file_id: str, user):
        try:
            return await self.service.get_file_metadata(
                file_id=file_id,
                user_id=user.id,
            )
        except NotFoundError as exc:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=str(exc),
            ) from exc
        except ForbiddenError as exc:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=str(exc),
            ) from exc

    async def download_file(self, file_id: str, user):
        try:
            data, filename, content_type = await self.service.download_file(
                file_id=file_id,
                user_id=user.id,
            )
        except NotFoundError as exc:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=str(exc),
            ) from exc
        except ForbiddenError as exc:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=str(exc),
            ) from exc
        return Response(
            content=data,
            media_type=content_type,
            headers={
                "Content-Disposition": f'attachment; filename="{filename}"',
            },
        )


file_controller = FileController()
