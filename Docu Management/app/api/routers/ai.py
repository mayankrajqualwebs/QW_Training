"""
AI Assistant API Router
=======================
Authenticated, tenant-scoped production endpoints for document Q&A (RAG)
and full-document Map-Reduce summarization.
"""

import asyncio
import json

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import StreamingResponse

from app.controllers.file_controller import file_controller
from app.core.dependencies import get_current_user
from app.schemas.ai import AIAssistantAskRequest, AIAssistantAskResponse
from app.schemas.summarization import SummaryRequest
from app.services.ai_orchestrator import finalize_rag_answer, orchestrate_ai_request
from app.services.documents.answer_generation import generate_grounded_answer_stream
from app.services.documents.pipeline_runner import run_s3_document_pipeline_async
from app.services.documents.storage import get_document_status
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
    project, _ = await file_controller.service._get_project_and_check_access(
        project_id, user.id
    )
    org_id = str(project.organizationId)

    if data.document_id:
        file_model = await file_controller.service._get_file_and_check_access(
            data.document_id, user.id
        )
        file_id_val = str(file_model.id)
        # Auto-ingest if the file was uploaded before pipeline integration or failed earlier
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
                    project_id=project_id,
                    content_type=getattr(file_model, "contentType", None),
                    original_name=getattr(file_model, "originalName", None),
                )

    try:
        orch = await asyncio.to_thread(
            orchestrate_ai_request,
            question=data.question,
            project_id=project_id,
            organization_id=org_id,
            document_id=data.document_id,
            top_k=data.top_k,
            search_mode=data.search_mode,
            rerank=data.rerank,
            max_context_chars=data.max_context_chars,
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
