"""
Completion Sessions API Router
==============================
Project-scoped endpoints for starting completion sessions, submitting
structured field answers, and inspecting validation state.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, status

from app.controllers.completion_session_controller import completion_session_controller
from app.core.dependencies import get_current_user
from app.schemas.completion_extraction import (
    CompletionMessageRequest,
    CompletionMessageResponse,
)
from app.schemas.completion_session import (
    CompletionAnswersSubmitRequest,
    CompletionMissingFieldsResponse,
    CompletionSessionCreateRequest,
    CompletionSessionResponse,
)
from app.schemas.generated_document import GeneratedDocumentResponse

router = APIRouter(
    prefix="/projects/{project_id}/completion-sessions",
    tags=["Completion Sessions"],
)


@router.post(
    "",
    response_model=CompletionSessionResponse,
    status_code=status.HTTP_201_CREATED,
)
async def start_completion_session(
    project_id: str,
    data: CompletionSessionCreateRequest,
    user=Depends(get_current_user),
):
    """Start a new completion session pinned to a template's published version."""
    return await completion_session_controller.start_session(
        project_id=project_id,
        data=data,
        user=user,
    )


@router.get(
    "/{session_id}",
    response_model=CompletionSessionResponse,
)
async def get_completion_session(
    project_id: str,
    session_id: str,
    user=Depends(get_current_user),
):
    """Retrieve a completion session and its structured field states."""
    return await completion_session_controller.get_session(
        project_id=project_id,
        session_id=session_id,
        user=user,
    )


@router.patch(
    "/{session_id}/answers",
    response_model=CompletionSessionResponse,
)
async def submit_completion_answers(
    project_id: str,
    session_id: str,
    data: CompletionAnswersSubmitRequest,
    user=Depends(get_current_user),
):
    """Submit or update one or more field answers and recalculate completeness."""
    return await completion_session_controller.submit_answers(
        project_id=project_id,
        session_id=session_id,
        data=data,
        user=user,
    )


@router.get(
    "/{session_id}/validation",
    response_model=CompletionMissingFieldsResponse,
)
async def get_completion_validation_state(
    project_id: str,
    session_id: str,
    user=Depends(get_current_user),
):
    """Retrieve missing required fields and field-level validation errors."""
    return await completion_session_controller.get_validation_state(
        project_id=project_id,
        session_id=session_id,
        user=user,
    )


@router.post(
    "/{session_id}/messages",
    response_model=CompletionMessageResponse,
)
async def submit_completion_message(
    project_id: str,
    session_id: str,
    data: CompletionMessageRequest,
    user=Depends(get_current_user),
):
    """Extract, validate, and persist candidate field values from natural language."""
    return await completion_session_controller.process_message(
        project_id=project_id,
        session_id=session_id,
        data=data,
        user=user,
    )


@router.post(
    "/{session_id}/render",
    response_model=GeneratedDocumentResponse,
)
async def render_completion_document(
    project_id: str,
    session_id: str,
    user=Depends(get_current_user),
):
    """Deterministically render a draft DOCX or fillable PDF from validated session values."""
    return await completion_session_controller.render_document(
        project_id=project_id,
        session_id=session_id,
        user=user,
    )


@router.get(
    "/{session_id}/document",
    response_model=GeneratedDocumentResponse,
)
async def get_completion_document(
    project_id: str,
    session_id: str,
    user=Depends(get_current_user),
):
    """Retrieve the current generated draft document metadata and download URL."""
    return await completion_session_controller.get_generated_document(
        project_id=project_id,
        session_id=session_id,
        user=user,
    )


@router.post(
    "/{session_id}/finalize",
    response_model=GeneratedDocumentResponse,
)
async def finalize_completion_document(
    project_id: str,
    session_id: str,
    user=Depends(get_current_user),
):
    """Explicitly confirm and finalize the fresh draft document."""
    return await completion_session_controller.finalize_document(
        project_id=project_id,
        session_id=session_id,
        user=user,
    )
