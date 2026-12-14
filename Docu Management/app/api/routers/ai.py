"""
AI Assistant API Router
=======================
Authenticated, tenant-scoped production endpoints for document Q&A (RAG)
and full-document Map-Reduce summarization.
"""

import asyncio
from datetime import datetime, timezone
import json

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, status
from fastapi.responses import StreamingResponse

from app.controllers.file_controller import file_controller
from app.core.dependencies import get_current_user
from app.schemas.ai import (
    AIAssistantAskRequest,
    AIAssistantAskResponse,
    DocumentEditCancelResponse,
    DocumentEditPlanActionRequest,
)
from app.schemas.pdf_edit import PDFReplaceTextResponse
from app.schemas.summarization import SummaryRequest
from app.services.ai.understanding import understand_request
from app.services.ai_orchestrator import finalize_rag_answer, orchestrate_ai_request
from app.services.document_edit_execution_service import document_edit_execution_service
from app.services.document_edit_proposal_service import document_edit_proposal_service
from app.services.documents.answer_generation import generate_grounded_answer_stream
from app.services.documents.pipeline_runner import run_s3_document_pipeline_async
from app.services.documents.storage import get_document_status
from app.services.exceptions import ConflictError, ForbiddenError, NotFoundError, ValidationError
from app.services.summarization.summary_service import summarize_document

router = APIRouter(tags=["AI Assistant"])


def _get_field(record, *names):
    for name in names:
        if isinstance(record, dict) and name in record and record[name] is not None:
            return record[name]
        if hasattr(record, name):
            val = getattr(record, name, None)
            if val is not None:
                return val
    return None


def _ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


async def _resolve_pending_plan_summary(
    *,
    plan_id: str,
    project_id: str,
    org_id: str,
    user_id: str,
) -> dict:
    """
    Resolve and authorize a PENDING edit plan for conversational context only.
    Never exposes another user's plan or document metadata and never authorizes execution.
    """
    clean_plan_id = str(plan_id).strip()
    if not clean_plan_id:
        raise NotFoundError("Pending edit plan not found")

    plan = await document_edit_execution_service.edit_plan_repo.get_plan_by_id(clean_plan_id)
    if not plan:
        raise NotFoundError("Pending edit plan not found")

    # Enforce user ownership, organization scope, and project scope without leaking existence.
    if (
        str(getattr(plan, "userId", "")) != str(user_id)
        or str(getattr(plan, "projectId", "")) != str(project_id)
        or str(getattr(plan, "organizationId", "")) != str(org_id)
    ):
        raise NotFoundError("Pending edit plan not found")

    status_val = getattr(plan.status, "value", plan.status)
    if status_val != "PENDING":
        raise ConflictError("Pending edit plan is no longer active.")

    now = datetime.now(timezone.utc)
    if _ensure_utc(plan.expiresAt) <= now:
        raise ConflictError("Pending edit plan has expired.")

    try:
        file_model = await file_controller.service._get_file_and_check_access(
            str(plan.fileId), user_id
        )
    except (NotFoundError, ForbiddenError) as exc:
        raise NotFoundError("Pending edit plan not found") from exc

    if str(getattr(file_model, "projectId", "")) != str(project_id):
        raise NotFoundError("Pending edit plan not found")

    payload = dict(getattr(plan, "editPayload", None) or {})
    return {
        "document_name": getattr(file_model, "name", "") or "",
        "source_version": int(getattr(plan, "sourceVersion", 1)),
        "replacements": dict(payload.get("replacements") or {}),
        "status": "PENDING",
    }


@router.post(
    "/projects/{project_id}/ai/ask",
    response_model=AIAssistantAskResponse,
)
async def ask_ai_assistant(
    project_id: str,
    data: AIAssistantAskRequest,
    user=Depends(get_current_user),
):
    """
    Authenticated AI Assistant endpoint.
    Automatically routes between full-document summarization and 2-stage RAG.
    """
    try:
        project, _ = await file_controller.service._get_project_and_check_access(
            project_id, user.id
        )
        org_id = str(project.organizationId)

        active_file_model = None
        active_document_name = None
        if data.document_id:
            active_file_model = await file_controller.service._get_file_and_check_access(
                data.document_id, user.id
            )
            active_document_name = active_file_model.name

        pending_plan_summary = None
        if data.pending_plan_id is not None:
            pending_plan_summary = await _resolve_pending_plan_summary(
                plan_id=data.pending_plan_id,
                project_id=project_id,
                org_id=org_id,
                user_id=user.id,
            )
    except NotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=exc.detail) from exc
    except ForbiddenError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=exc.detail) from exc
    except ConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=exc.detail) from exc

    understanding = await asyncio.to_thread(
        understand_request,
        question=data.question,
        document_id=data.document_id,
        active_document_name=active_document_name,
        history=data.history,
        pending_plan_summary=pending_plan_summary,
    )

    if understanding.execution_mode == "clarify" or understanding.intent == "clarification":
        return AIAssistantAskResponse(
            intent="clarification",
            model=understanding.model,
            document_id=data.document_id,
            answer=(
                understanding.clarification_question
                or "Could you please clarify what you would like me to do?"
            ),
            metadata={
                "decision_source": understanding.decision_source,
                "action": understanding.action,
                "ambiguity_reason": understanding.ambiguity_reason,
            },
        )

    if understanding.intent == "document_edit":
        try:
            return await document_edit_proposal_service.create_edit_proposal(
                question=data.question,
                project_id=project_id,
                user=user,
                document_id=data.document_id,
                pre_parsed_instruction=understanding.to_parsed_edit_instruction(),
                pre_parsed_model=understanding.model,
                referenced_document=understanding.referenced_document,
            )
        except NotFoundError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=exc.detail) from exc
        except ForbiddenError as exc:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=exc.detail) from exc
        except ConflictError as exc:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=exc.detail) from exc
        except ValidationError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=exc.detail
            ) from exc

    if active_file_model is not None:
        file_id_val = str(active_file_model.id)
        # Auto-ingest if the file was uploaded before pipeline integration or failed earlier
        doc_status = await asyncio.to_thread(get_document_status, file_id_val)
        if doc_status is None or doc_status.get("status") != "READY":
            s3_key = (
                getattr(active_file_model, "objectKey", None)
                or getattr(active_file_model, "s3Key", None)
                or getattr(active_file_model, "s3_key", None)
            )
            if s3_key:
                await run_s3_document_pipeline_async(
                    file_id=file_id_val,
                    s3_key=s3_key,
                    file_name=active_file_model.name,
                    organization_id=org_id,
                    project_id=project_id,
                    content_type=getattr(active_file_model, "contentType", None),
                    original_name=getattr(active_file_model, "originalName", None),
                )

    effective_question = understanding.resolved_query or data.question
    try:
        orch = await asyncio.to_thread(
            orchestrate_ai_request,
            question=effective_question,
            project_id=project_id,
            organization_id=org_id,
            document_id=data.document_id,
            top_k=data.top_k,
            search_mode=data.search_mode,
            rerank=data.rerank,
            max_context_chars=data.max_context_chars,
            precomputed_intent=understanding.intent,
            precomputed_decision_source=understanding.decision_source,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))

    if orch["response"] is not None:
        return orch["response"]

    rag_ctx = orch["rag_context"]

    if data.stream:
        def _sse_generator():
            yield f"data: {json.dumps({'type': 'sources', 'sources': rag_ctx.get('sources', [])})}\n\n"
            for token_chunk in generate_grounded_answer_stream(
                question=data.question,
                rag_context=rag_ctx,
            ):
                yield f"data: {json.dumps({'type': 'token', 'text': token_chunk})}\n\n"
            yield "data: {\"type\": \"done\"}\n\n"

        return StreamingResponse(_sse_generator(), media_type="text/event-stream")

    return await asyncio.to_thread(finalize_rag_answer, data.question, rag_ctx)


@router.get("/files/{file_id}/summary")
async def get_file_summary(
    file_id: str,
    force_refresh: bool = False,
    user=Depends(get_current_user),
):
    """
    Fetch (from cache) or generate a full-document summary for an authorized file.
    """
    file_model = await file_controller.service._get_file_and_check_access(
        file_id, user.id
    )
    project, _ = await file_controller.service._get_project_and_check_access(
        str(file_model.projectId), user.id
    )
    file_id_val = str(file_model.id)
    org_id = str(project.organizationId)
    proj_id = str(project.id)

    doc_status = await asyncio.to_thread(get_document_status, file_id_val)
    if doc_status is None or doc_status.get("status") != "READY":
        s3_key = (
            getattr(file_model, "objectKey", None)
            or getattr(file_model, "s3Key", None)
            or getattr(file_model, "s3_key", None)
        )
        if s3_key:
            await run_s3_document_pipeline_async(
                file_id=file_id_val,
                s3_key=s3_key,
                file_name=file_model.name,
                organization_id=org_id,
                project_id=proj_id,
                content_type=getattr(file_model, "contentType", None),
                original_name=getattr(file_model, "originalName", None),
            )

    try:
        summary_res = await asyncio.to_thread(
            summarize_document,
            SummaryRequest(
                document_id=file_id_val,
                organization_id=org_id,
                project_id=proj_id,
                force_refresh=force_refresh,
            ),
        )
        return summary_res.to_dict()
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))


@router.post(
    "/projects/{project_id}/ai/edit/confirm",
    response_model=PDFReplaceTextResponse,
)
async def confirm_ai_edit_plan(
    project_id: str,
    data: DocumentEditPlanActionRequest,
    background_tasks: BackgroundTasks,
    user=Depends(get_current_user),
):
    """Confirm and execute a server-persisted PENDING DocumentEditPlan."""
    try:
        result = await document_edit_execution_service.confirm_plan(
            plan_id=data.plan_id,
            project_id=project_id,
            user=user,
        )
    except NotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=exc.detail) from exc
    except ForbiddenError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=exc.detail) from exc
    except ConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=exc.detail) from exc
    except ValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=exc.detail
        ) from exc

    reprocess_queued = False
    if result.get("version_created") and result.get("reprocess_ai", True):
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
        warnings=result.get("warnings", []),
        reprocess_queued=reprocess_queued,
    )


@router.post(
    "/projects/{project_id}/ai/edit/cancel",
    response_model=DocumentEditCancelResponse,
)
async def cancel_ai_edit_plan(
    project_id: str,
    data: DocumentEditPlanActionRequest,
    user=Depends(get_current_user),
):
    """Cancel a PENDING DocumentEditPlan without altering any document."""
    try:
        result = await document_edit_execution_service.cancel_plan(
            plan_id=data.plan_id,
            project_id=project_id,
            user=user,
        )
    except NotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=exc.detail) from exc
    except ForbiddenError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=exc.detail) from exc
    except ConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=exc.detail) from exc
    except ValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=exc.detail
        ) from exc

    return DocumentEditCancelResponse(**result)
