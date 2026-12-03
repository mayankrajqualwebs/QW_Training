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
from app.services.documents.answer_generation import (
    generate_grounded_answer,
    generate_grounded_answer_stream,
)
from app.services.documents.context_builder import build_rag_context
from app.services.documents.pipeline_runner import run_s3_document_pipeline_async
from app.services.documents.search import search_similar_chunks
from app.services.documents.storage import get_document_status
from app.services.summarization.intent_router import route_user_intent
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

    intent = route_user_intent(data.question, data.document_id)

    if intent == "document_summary":
        try:
            summary_res = await asyncio.to_thread(
                summarize_document,
                SummaryRequest(
                    document_id=data.document_id,
                    organization_id=org_id or "",
                    project_id=project_id,
                ),
            )
            return AIAssistantAskResponse(
                intent="document_summary",
                model=summary_res.model,
                document_id=summary_res.document_id,
                summary=summary_res.summary,
                summary_type=summary_res.summary_type,
                cached=summary_res.cached,
                source_chunks=summary_res.source_chunks,
                metadata=summary_res.metadata,
            )
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))

    # RAG Pipeline
    results = await asyncio.to_thread(
        search_similar_chunks,
        query=data.question,
        top_k=data.top_k,
        document_id=data.document_id,
        organization_id=org_id,
        project_id=project_id,
        search_mode=data.search_mode,
        rerank=data.rerank,
    )
    rag_ctx = build_rag_context(
        results,
        max_context_chars=data.max_context_chars,
        reorder_for_attention=True,
    )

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

    answer_res = await asyncio.to_thread(
        generate_grounded_answer,
        question=data.question,
        rag_context=rag_ctx,
    )

    return AIAssistantAskResponse(
        intent="rag",
        model=answer_res.get("model"),
        answer=answer_res.get("answer"),
        sources=answer_res.get("sources", []),
        metadata={
            "used_chunks": rag_ctx.get("used_chunks"),
            "context_chars": rag_ctx.get("context_chars"),
        },
    )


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
