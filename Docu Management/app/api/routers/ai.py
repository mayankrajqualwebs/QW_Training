"""
AI Assistant API Router
=======================
Authenticated, tenant-scoped production endpoints for document Q&A (RAG)
and full-document Map-Reduce summarization.
"""

import asyncio
from datetime import datetime, timezone
import json

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Response, status
from fastapi.responses import StreamingResponse

from app.controllers.file_controller import file_controller
from app.core.dependencies import get_current_user
from app.repositories.conversation_repository import _UNSET
from app.schemas.ai import (
    AIAssistantAskRequest,
    AIAssistantAskResponse,
    ChatMessageResponse,
    ConversationCreateRequest,
    ConversationDetailResponse,
    ConversationMessageSendRequest,
    ConversationMessageSendResponse,
    ConversationSummaryResponse,
    ConversationUpdateRequest,
    DocumentEditCancelResponse,
    DocumentEditPlanActionRequest,
    ProposedEditPlan,
)
from app.schemas.pdf_edit import PDFReplaceTextResponse
from app.schemas.summarization import SummaryRequest
from app.services.ai.understanding import understand_request
from app.services.ai_orchestrator import finalize_rag_answer, orchestrate_ai_request
from app.services.conversation_service import conversation_service
from app.services.document_edit_execution_service import document_edit_execution_service
from app.services.document_edit_proposal_service import document_edit_proposal_service
from app.services.documents.answer_generation import (
    generate_grounded_answer_stream,
    refine_previous_answer,
)
from app.services.documents.context_builder import build_rag_context
from app.services.documents.pipeline_runner import run_s3_document_pipeline_async
from app.services.documents.storage import get_document_status
from app.services.exceptions import ConflictError, ForbiddenError, NotFoundError, ValidationError
from app.services.summarization.summary_service import (
    refine_summary_text,
    resolve_authoritative_sections,
    summarize_document,
)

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


def _serialize_conversation(convo) -> ConversationSummaryResponse:
    active_doc = getattr(convo, "activeDocument", None)
    return ConversationSummaryResponse(
        id=str(convo.id),
        project_id=str(convo.projectId),
        organization_id=str(convo.organizationId),
        active_document_id=str(convo.activeDocumentId) if convo.activeDocumentId else None,
        active_document_name=getattr(active_doc, "name", None) if active_doc else None,
        title=convo.title,
        rolling_summary=getattr(convo, "rollingSummary", None),
        context_state=dict(getattr(convo, "contextState", None) or {}),
        created_at=convo.createdAt,
        updated_at=convo.updatedAt,
    )


def _serialize_message(msg) -> ChatMessageResponse:
    proposed_edit = None
    edit_plan = getattr(msg, "editPlan", None)
    meta = dict(getattr(msg, "metadata", None) or {})
    if edit_plan is not None:
        payload = dict(getattr(edit_plan, "editPayload", None) or {})
        pages_val = payload.get("pages")
        if isinstance(pages_val, list) and len(pages_val) == 2:
            pages_tuple = (int(pages_val[0]), int(pages_val[1]))
        elif isinstance(pages_val, tuple) and len(pages_val) == 2:
            pages_tuple = pages_val
        else:
            pages_tuple = None
        proposed_edit = ProposedEditPlan(
            plan_id=str(edit_plan.id),
            file_id=str(edit_plan.fileId),
            document_name=meta.get("document_name") or "",
            source_version=int(edit_plan.sourceVersion),
            replacements=dict(payload.get("replacements") or {}),
            use_regex=bool(payload.get("use_regex", False)),
            whole_span=bool(payload.get("whole_span", False)),
            pages=pages_tuple,
            expected_replacements=int(edit_plan.expectedReplacements),
            affected_pages=list(edit_plan.expectedModifiedPages or []),
            warnings=list(meta.get("warnings") or []),
            status=str(getattr(edit_plan.status, "value", edit_plan.status)),
            expires_at=edit_plan.expiresAt,
        )
    return ChatMessageResponse(
        id=str(msg.id),
        conversation_id=str(msg.conversationId),
        role=str(getattr(msg.role, "value", msg.role)),
        content=msg.content,
        intent=getattr(msg, "intent", None),
        document_id=str(msg.documentId) if getattr(msg, "documentId", None) else None,
        edit_plan_id=str(msg.editPlanId) if getattr(msg, "editPlanId", None) else None,
        proposed_edit=proposed_edit,
        metadata=meta,
        created_at=msg.createdAt,
    )


def _extract_assistant_content(resp: AIAssistantAskResponse) -> str:
    if resp.summary:
        return resp.summary
    if resp.answer:
        return resp.answer
    if resp.proposed_edit is not None:
        count = resp.proposed_edit.expected_replacements
        doc_name = resp.proposed_edit.document_name
        return f"Prepared edit proposal on '{doc_name}' ({count} replacement(s) matched)."
    return ""


def _extract_last_assistant_answer(history) -> str | None:
    for item in reversed(list(history or [])):
        role = item.get("role") if isinstance(item, dict) else getattr(item, "role", None)
        content = item.get("content") if isinstance(item, dict) else getattr(item, "content", None)
        if str(role).lower() == "assistant" and isinstance(content, str):
            clean = content.strip()
            if clean and not clean.startswith("[Earlier conversation summary"):
                return clean
    return None


async def _execute_ai_turn(
    *,
    project_id: str,
    org_id: str,
    user,
    question: str,
    document_id: str | None,
    active_file_model,
    active_document_name: str | None,
    history,
    pending_plan_summary: dict | None,
    context_state: dict | None = None,
    previous_sources: list[dict] | None = None,
    top_k: int,
    search_mode: str,
    rerank: bool,
    max_context_chars: int,
    stream: bool,
):
    current_version = (
        int(getattr(active_file_model, "currentVersion"))
        if active_file_model is not None and getattr(active_file_model, "currentVersion", None) is not None
        else None
    )
    understanding = await asyncio.to_thread(
        understand_request,
        question=question,
        document_id=document_id,
        active_document_name=active_document_name,
        history=history,
        pending_plan_summary=pending_plan_summary,
        context_state=context_state,
        current_version=current_version,
    )

    if understanding.execution_mode == "clarify" or understanding.intent == "clarification":
        return (
            AIAssistantAskResponse(
                intent="clarification",
                model=understanding.model,
                document_id=document_id,
                answer=(
                    understanding.clarification_question
                    or "Could you please clarify what you would like me to do?"
                ),
                metadata={
                    "decision_source": understanding.decision_source,
                    "action": understanding.action,
                    "ambiguity_reason": understanding.ambiguity_reason,
                },
            ),
            understanding,
        )

    # Historical version retrieval safeguard: never silently substitute current version.
    ver_ref = understanding.target_version_reference
    if ver_ref is not None and (
        ver_ref.kind == "previous"
        or (
            ver_ref.kind == "explicit"
            and current_version is not None
            and ver_ref.version_number is not None
            and ver_ref.version_number < current_version
        )
    ):
        return (
            AIAssistantAskResponse(
                intent="clarification",
                model=understanding.model,
                document_id=document_id,
                answer=(
                    "Historical version retrieval is not yet supported. "
                    "Previous file versions are preserved in FileVersion/S3, but chunk "
                    f"extraction and AI indexing currently cover only the latest version (Version {current_version})."
                ),
                metadata={
                    "decision_source": understanding.decision_source,
                    "follow_up_type": "version_query",
                    "ambiguity_reason": "historical_version_deferred",
                },
            ),
            understanding,
        )

    # Answer refinement: use previous assistant answer without rerunning RAG.
    if understanding.follow_up_type == "refine_answer" and not stream:
        prev_answer = _extract_last_assistant_answer(history)
        if not prev_answer:
            return (
                AIAssistantAskResponse(
                    intent="clarification",
                    model=understanding.model,
                    document_id=document_id,
                    answer="There is no previous answer in this conversation to refine. Please ask a question first.",
                    metadata={"ambiguity_reason": "no_previous_answer"},
                ),
                understanding,
            )
        refined = await asyncio.to_thread(
            refine_previous_answer,
            instruction=question,
            previous_answer=prev_answer,
            previous_sources=previous_sources,
        )
        return (
            AIAssistantAskResponse(
                intent="rag",
                model=refined["model"],
                document_id=document_id,
                answer=refined["answer"],
                sources=refined["sources"],
                metadata={
                    "follow_up_type": "refine_answer",
                    "decision_source": understanding.decision_source,
                    "rag_skipped": True,
                },
            ),
            understanding,
        )

    if understanding.intent == "document_edit":
        try:
            edit_resp = await document_edit_proposal_service.create_edit_proposal(
                question=question,
                project_id=project_id,
                user=user,
                document_id=document_id,
                pre_parsed_instruction=understanding.to_parsed_edit_instruction(),
                pre_parsed_model=understanding.model,
                referenced_document=understanding.referenced_document,
            )
            return edit_resp, understanding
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

    # Summary refinement: reuse valid cached summary for current version, then refine (never return unrefined cache).
    if understanding.intent == "document_summary" and understanding.follow_up_type == "refine_summary" and document_id:
        base_summary = await asyncio.to_thread(
            summarize_document,
            SummaryRequest(
                document_id=document_id,
                organization_id=org_id,
                project_id=project_id,
                document_version=current_version or 1,
            ),
        )
        refined_summary = await asyncio.to_thread(
            refine_summary_text,
            base_summary=base_summary,
            instruction=question,
        )
        return (
            AIAssistantAskResponse(
                intent="document_summary",
                model=refined_summary.model,
                document_id=refined_summary.document_id,
                summary=refined_summary.summary,
                summary_type=refined_summary.summary_type,
                cached=False,
                source_chunks=refined_summary.source_chunks,
                metadata=refined_summary.metadata,
            ),
            understanding,
        )

    # Authoritative section resolution: validate section_references against stored document structure.
    if (
        document_id
        and understanding.intent == "rag"
        and not stream
        and (
            understanding.follow_up_type == "section_reference"
            or understanding.section_references
        )
    ):
        requested_sections = (
            understanding.section_references
            or list((context_state or {}).get("section_references") or [])
        )
        if requested_sections:
            sec_res = await asyncio.to_thread(
                resolve_authoritative_sections,
                document_id=document_id,
                organization_id=org_id,
                project_id=project_id,
                requested_sections=requested_sections,
            )
            if sec_res.get("ambiguous"):
                opts = ", ".join(sec_res.get("matched_sections") or [])
                return (
                    AIAssistantAskResponse(
                        intent="clarification",
                        model=understanding.model,
                        document_id=document_id,
                        answer=(
                            f"Multiple sections in '{sec_res['document_name']}' match your request: "
                            f"{opts}. Which section did you mean?"
                        ),
                        metadata={
                            "ambiguity_reason": "ambiguous_section_match",
                            "matched_sections": sec_res.get("matched_sections") or [],
                        },
                    ),
                    understanding,
                )
            if not sec_res["matched_chunks"]:
                avail = ", ".join(sec_res["available_sections"][:8]) or "none detected"
                return (
                    AIAssistantAskResponse(
                        intent="clarification",
                        model=understanding.model,
                        document_id=document_id,
                        answer=(
                            f"I could not find a section matching {', '.join(requested_sections)} "
                            f"in '{sec_res['document_name']}'. Available sections: {avail}."
                        ),
                        metadata={
                            "ambiguity_reason": "section_not_found",
                            "available_sections": sec_res["available_sections"],
                        },
                    ),
                    understanding,
                )
            sec_rag_ctx = build_rag_context(
                sec_res["matched_chunks"],
                max_context_chars=max_context_chars,
            )
            sec_resp = await asyncio.to_thread(
                finalize_rag_answer,
                understanding.resolved_query or question,
                sec_rag_ctx,
            )
            sec_resp.metadata = {
                **(sec_resp.metadata or {}),
                "matched_sections": sec_res["matched_sections"],
                "follow_up_type": "section_reference",
            }
            return sec_resp, understanding

    effective_question = understanding.resolved_query or question
    try:
        orch = await asyncio.to_thread(
            orchestrate_ai_request,
            question=effective_question,
            project_id=project_id,
            organization_id=org_id,
            document_id=document_id,
            top_k=top_k,
            search_mode=search_mode,
            rerank=rerank,
            max_context_chars=max_context_chars,
            precomputed_intent=understanding.intent,
            precomputed_decision_source=understanding.decision_source,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))

    if orch["response"] is not None:
        return orch["response"], understanding

    rag_ctx = orch["rag_context"]

    if stream:
        def _sse_generator():
            yield f"data: {json.dumps({'type': 'sources', 'sources': rag_ctx.get('sources', [])})}\n\n"
            for token_chunk in generate_grounded_answer_stream(
                question=question,
                rag_context=rag_ctx,
            ):
                yield f"data: {json.dumps({'type': 'token', 'text': token_chunk})}\n\n"
            yield "data: {\"type\": \"done\"}\n\n"

        return StreamingResponse(_sse_generator(), media_type="text/event-stream"), understanding

    rag_resp = await asyncio.to_thread(finalize_rag_answer, question, rag_ctx)
    return rag_resp, understanding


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
    Automatically routes between full-document summarization, 2-stage RAG, and PDF edit proposals.
    Supports optional persistent conversation_id while remaining backward-compatible.
    """
    convo = None
    try:
        if data.conversation_id:
            ctx = await conversation_service.load_understanding_context(
                conversation_id=data.conversation_id,
                project_id=project_id,
                user_id=user.id,
                override_document_id=data.document_id,
                override_pending_plan_id=data.pending_plan_id,
            )
            convo = ctx["conversation"]
            org_id = ctx["organization_id"]
            active_file_model = ctx["active_file_model"]
            active_document_name = ctx["active_document_name"]
            effective_document_id = ctx["active_document_id"]
            effective_history = ctx["history"]
            pending_plan_summary = ctx["pending_plan_summary"]
            context_state = ctx["context_state"]
            previous_sources = ctx.get("previous_sources") or []
        else:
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
            effective_document_id = data.document_id
            effective_history = data.history
            context_state = None
            previous_sources = []
    except NotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=exc.detail) from exc
    except ForbiddenError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=exc.detail) from exc
    except ConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=exc.detail) from exc

    result, understanding = await _execute_ai_turn(
        project_id=project_id,
        org_id=org_id,
        user=user,
        question=data.question,
        document_id=effective_document_id,
        active_file_model=active_file_model,
        active_document_name=active_document_name,
        history=effective_history,
        pending_plan_summary=pending_plan_summary,
        context_state=context_state,
        previous_sources=previous_sources,
        top_k=data.top_k,
        search_mode=data.search_mode,
        rerank=data.rerank,
        max_context_chars=data.max_context_chars,
        stream=data.stream,
    )

    if convo is not None and not isinstance(result, StreamingResponse):
        assistant_text = _extract_assistant_content(result)
        if assistant_text:
            edit_plan_id = result.proposed_edit.plan_id if result.proposed_edit else None
            meta = {
                "model": result.model,
                "cached": result.cached,
                "sources": result.sources,
            }
            if result.proposed_edit:
                meta["document_name"] = result.proposed_edit.document_name
                meta["warnings"] = list(result.proposed_edit.warnings or [])
            await conversation_service.record_turn(
                conversation=convo,
                user_question=data.question,
                assistant_content=assistant_text,
                intent=result.intent,
                document_id=result.document_id or effective_document_id,
                active_document_name=active_document_name,
                referenced_document=understanding.referenced_document,
                edit_plan_id=edit_plan_id,
                section_references=understanding.section_references,
                page_start=understanding.page_start,
                page_end=understanding.page_end,
                assistant_metadata=meta,
                entities=understanding.entities,
                follow_up_type=understanding.follow_up_type,
                proposed_replacements=result.proposed_edit.replacements if result.proposed_edit else None,
                version_number=(
                    result.proposed_edit.source_version
                    if result.proposed_edit
                    else getattr(active_file_model, "currentVersion", None)
                ),
            )

    return result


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

    try:
        await conversation_service.clear_pending_edit_plan_reference(
            plan_id=data.plan_id,
            user_id=user.id,
            project_id=project_id,
            new_status="EXECUTED",
            executed_version=result.get("new_version_number"),
        )
    except Exception:
        pass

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

    try:
        await conversation_service.clear_pending_edit_plan_reference(
            plan_id=data.plan_id,
            user_id=user.id,
            project_id=project_id,
            new_status="CANCELLED",
        )
    except Exception:
        pass

    return DocumentEditCancelResponse(**result)


@router.post(
    "/projects/{project_id}/ai/conversations",
    response_model=ConversationSummaryResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_conversation(
    project_id: str,
    data: ConversationCreateRequest,
    user=Depends(get_current_user),
):
    """Create a new persistent AI Assistant conversation scoped to the user and project."""
    try:
        convo = await conversation_service.create_conversation(
            project_id=project_id,
            user_id=user.id,
            title=data.title,
            active_document_id=data.active_document_id,
        )
        return _serialize_conversation(convo)
    except NotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=exc.detail) from exc
    except ForbiddenError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=exc.detail) from exc


@router.get(
    "/projects/{project_id}/ai/conversations",
    response_model=list[ConversationSummaryResponse],
)
async def list_conversations(
    project_id: str,
    limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0),
    user=Depends(get_current_user),
):
    """List persistent conversations belonging to the authenticated user in this project."""
    try:
        rows = await conversation_service.list_conversations(
            project_id=project_id,
            user_id=user.id,
            limit=limit,
            offset=offset,
        )
        return [_serialize_conversation(r) for r in rows]
    except NotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=exc.detail) from exc
    except ForbiddenError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=exc.detail) from exc


@router.get(
    "/projects/{project_id}/ai/conversations/{conversation_id}",
    response_model=ConversationDetailResponse,
)
async def get_conversation(
    project_id: str,
    conversation_id: str,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    user=Depends(get_current_user),
):
    """Retrieve a persistent conversation and its paginated messages."""
    try:
        convo, messages, total = await conversation_service.get_conversation_with_messages(
            conversation_id=conversation_id,
            project_id=project_id,
            user_id=user.id,
            limit=limit,
            offset=offset,
        )
        return ConversationDetailResponse(
            conversation=_serialize_conversation(convo),
            messages=[_serialize_message(m) for m in messages],
            total_messages=total,
        )
    except NotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=exc.detail) from exc
    except ForbiddenError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=exc.detail) from exc


@router.patch(
    "/projects/{project_id}/ai/conversations/{conversation_id}",
    response_model=ConversationSummaryResponse,
)
async def update_conversation(
    project_id: str,
    conversation_id: str,
    data: ConversationUpdateRequest,
    user=Depends(get_current_user),
):
    """Update a conversation title or synchronize its active document."""
    try:
        active_doc_arg = (
            data.active_document_id
            if "active_document_id" in data.model_fields_set
            else _UNSET
        )
        convo = await conversation_service.update_conversation(
            conversation_id=conversation_id,
            project_id=project_id,
            user_id=user.id,
            title=data.title,
            active_document_id=active_doc_arg,
        )
        return _serialize_conversation(convo)
    except NotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=exc.detail) from exc
    except ForbiddenError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=exc.detail) from exc


@router.delete(
    "/projects/{project_id}/ai/conversations/{conversation_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def delete_conversation(
    project_id: str,
    conversation_id: str,
    user=Depends(get_current_user),
):
    """Delete an authorized conversation and cascade-delete its messages."""
    try:
        await conversation_service.delete_conversation(
            conversation_id=conversation_id,
            project_id=project_id,
            user_id=user.id,
        )
        return Response(status_code=status.HTTP_204_NO_CONTENT)
    except NotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=exc.detail) from exc
    except ForbiddenError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=exc.detail) from exc


@router.post(
    "/projects/{project_id}/ai/conversations/{conversation_id}/messages",
    response_model=ConversationMessageSendResponse,
)
async def send_conversation_message(
    project_id: str,
    conversation_id: str,
    data: ConversationMessageSendRequest,
    user=Depends(get_current_user),
):
    """
    Send a message within a persistent conversation.
    Loads authoritative history and context from PostgreSQL and persists the
    user/assistant turn only after successful completion.
    """
    try:
        ctx = await conversation_service.load_understanding_context(
            conversation_id=conversation_id,
            project_id=project_id,
            user_id=user.id,
            override_document_id=data.document_id,
            override_pending_plan_id=data.pending_plan_id,
        )
    except NotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=exc.detail) from exc
    except ForbiddenError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=exc.detail) from exc

    ai_resp, understanding = await _execute_ai_turn(
        project_id=project_id,
        org_id=ctx["organization_id"],
        user=user,
        question=data.question,
        document_id=ctx["active_document_id"],
        active_file_model=ctx["active_file_model"],
        active_document_name=ctx["active_document_name"],
        history=ctx["history"],
        pending_plan_summary=ctx["pending_plan_summary"],
        context_state=ctx["context_state"],
        previous_sources=ctx.get("previous_sources") or [],
        top_k=data.top_k,
        search_mode=data.search_mode,
        rerank=data.rerank,
        max_context_chars=data.max_context_chars,
        stream=False,
    )

    assistant_text = _extract_assistant_content(ai_resp)
    if not assistant_text:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Assistant produced an empty response.",
        )

    edit_plan_id = ai_resp.proposed_edit.plan_id if ai_resp.proposed_edit else None
    meta = {
        "model": ai_resp.model,
        "cached": ai_resp.cached,
        "sources": ai_resp.sources,
    }
    if ai_resp.proposed_edit:
        meta["document_name"] = ai_resp.proposed_edit.document_name
        meta["warnings"] = list(ai_resp.proposed_edit.warnings or [])

    user_msg, assistant_msg = await conversation_service.record_turn(
        conversation=ctx["conversation"],
        user_question=data.question,
        assistant_content=assistant_text,
        intent=ai_resp.intent,
        document_id=ai_resp.document_id or ctx["active_document_id"],
        active_document_name=ctx["active_document_name"],
        referenced_document=understanding.referenced_document,
        edit_plan_id=edit_plan_id,
        section_references=understanding.section_references,
        page_start=understanding.page_start,
        page_end=understanding.page_end,
        assistant_metadata=meta,
        entities=understanding.entities,
        follow_up_type=understanding.follow_up_type,
        proposed_replacements=ai_resp.proposed_edit.replacements if ai_resp.proposed_edit else None,
        version_number=(
            ai_resp.proposed_edit.source_version
            if ai_resp.proposed_edit
            else getattr(ctx["active_file_model"], "currentVersion", None)
        ),
    )

    return ConversationMessageSendResponse(
        conversation_id=str(ctx["conversation"].id),
        user_message=_serialize_message(user_msg),
        assistant_message=_serialize_message(assistant_msg),
        response=ai_resp,
    )
