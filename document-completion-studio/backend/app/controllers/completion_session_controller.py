"""
Completion Session Controller
=============================
HTTP transport adapter for Document Completion Engine sessions.
"""

from __future__ import annotations

from typing import Any

from fastapi import HTTPException, status

from app.schemas.completion_extraction import CompletionMessageRequest
from app.schemas.completion_session import (
    CompletionAnswersSubmitRequest,
    CompletionSessionCreateRequest,
)
from app.services.completion.document_generation_service import (
    DocumentGenerationService,
    document_generation_service,
)
from app.services.completion_session_service import (
    CompletionSessionService,
    completion_session_service,
)
from app.services.exceptions import (
    ConflictError,
    ForbiddenError,
    NotFoundError,
    ServiceError,
    ServiceUnavailableError,
    ValidationError as ServiceValidationError,
)


class CompletionSessionController:
    """Controller for completion session endpoints."""

    def __init__(
        self,
        service: CompletionSessionService = completion_session_service,
        generation_service: DocumentGenerationService = document_generation_service,
    ):
        self.service = service
        self.generation_service = generation_service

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

    async def start_session(
        self,
        *,
        project_id: str,
        data: CompletionSessionCreateRequest,
        user: Any,
    ):
        try:
            return await self.service.start_session(
                project_id=project_id,
                user_id=user.id,
                template_id=data.templateId,
            )
        except ServiceError as exc:
            self._handle_service_error(exc)

    async def get_session(
        self,
        *,
        project_id: str,
        session_id: str,
        user: Any,
    ):
        try:
            return await self.service.get_session(
                project_id=project_id,
                session_id=session_id,
                user_id=user.id,
            )
        except ServiceError as exc:
            self._handle_service_error(exc)

    async def submit_answers(
        self,
        *,
        project_id: str,
        session_id: str,
        data: CompletionAnswersSubmitRequest,
        user: Any,
    ):
        try:
            return await self.service.submit_answers(
                project_id=project_id,
                session_id=session_id,
                user_id=user.id,
                answers=data.answers,
            )
        except ServiceError as exc:
            self._handle_service_error(exc)

    async def get_validation_state(
        self,
        *,
        project_id: str,
        session_id: str,
        user: Any,
    ):
        try:
            return await self.service.get_validation_state(
                project_id=project_id,
                session_id=session_id,
                user_id=user.id,
            )
        except ServiceError as exc:
            self._handle_service_error(exc)

    async def process_message(
        self,
        *,
        project_id: str,
        session_id: str,
        data: CompletionMessageRequest,
        user: Any,
    ):
        try:
            return await self.service.process_message(
                project_id=project_id,
                session_id=session_id,
                user_id=user.id,
                message=data.message,
                conversation_context=data.conversationContext,
            )
        except ServiceError as exc:
            self._handle_service_error(exc)

    async def render_document(
        self,
        *,
        project_id: str,
        session_id: str,
        user: Any,
    ):
        try:
            return await self.generation_service.render_session_document(
                project_id=project_id,
                session_id=session_id,
                user_id=user.id,
            )
        except ServiceError as exc:
            self._handle_service_error(exc)

    async def get_generated_document(
        self,
        *,
        project_id: str,
        session_id: str,
        user: Any,
    ):
        try:
            return await self.generation_service.get_generated_document(
                project_id=project_id,
                session_id=session_id,
                user_id=user.id,
            )
        except ServiceError as exc:
            self._handle_service_error(exc)

    async def finalize_document(
        self,
        *,
        project_id: str,
        session_id: str,
        user: Any,
    ):
        try:
            return await self.generation_service.finalize_session_document(
                project_id=project_id,
                session_id=session_id,
                user_id=user.id,
            )
        except ServiceError as exc:
            self._handle_service_error(exc)


completion_session_controller = CompletionSessionController()
