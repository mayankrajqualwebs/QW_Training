"""
AI Orchestrator
===============
Connects Stage 1 (Intent Routing + Retrieval), Stage 2 (Context Sufficiency
Evaluation), Controlled Escalation (max 1 broader retrieval or question-aware
Map-Reduce), and Grounded Answer Generation with structured observability logs.
"""

import logging
import os
from typing import Any

from app.schemas.ai import AIAssistantAskResponse
from app.schemas.summarization import SummaryRequest
from app.services.ai.gemini_service import gemini_service
from app.services.documents.answer_generation import generate_grounded_answer
from app.services.documents.context_builder import build_rag_context
from app.services.documents.search import search_similar_chunks
from app.services.documents.sufficiency_evaluator import evaluate_context_sufficiency
from app.services.summarization.intent_router import (
    route_intent_with_retrieval,
    route_user_intent,
)
from app.services.summarization.summary_service import summarize_document

logger = logging.getLogger("app.ai_orchestrator")


def _answer_question_from_summary(
    question: str,
    summary_text: str,
    model_name: str | None = None,
) -> tuple[str, str, bool]:
    """
    Use the full-document Map-Reduce summary to answer the user's specific
    analytical question (e.g., comparing sections) rather than returning a
    generic summary.

    Returns:
        (answer_text, model_name, question_answered)
    """
    api_key = os.getenv("GEMINI_API_KEY")
    selected_model = model_name or os.getenv("GEMINI_MODEL", "gemini-2.5-flash")
    if not api_key:
        return summary_text, selected_model, False

    prompt = (
        "Using ONLY the following comprehensive document summary, answer the user's "
        "specific question directly and accurately. Do not invent facts. "
        "If the summary does not contain enough information, clearly state that.\n\n"
        f"DOCUMENT SUMMARY:\n{summary_text}\n\n"
        f"USER QUESTION:\n{question}"
    )

    try:
        res = gemini_service.generate_text(
            service="ai_orchestrator",
            operation="answer_question_from_summary",
            contents=prompt,
            model=selected_model,
            fallback_models=(),
            temperature=0.2,
            max_output_tokens=1500,
            timeout_ms=20000,
            api_key=api_key,
        )
        ans = res.text

        lowered = ans.lower()
        unanswered_markers = (
            "does not contain",
            "does not provide enough information",
            "not mentioned in the summary",
            "not provided in the summary",
            "does not address",
        )
        if any(marker in lowered for marker in unanswered_markers):
            return ans, res.model, False

        return ans, res.model, True
    except Exception as exc:
        logger.warning("Question-aware summary synthesis failed, returning summary: %s", exc)
        return summary_text, selected_model, False


def orchestrate_ai_request(
    question: str,
    project_id: str,
    organization_id: str | None = None,
    document_id: str | None = None,
    top_k: int = 5,
    search_mode: str = "hybrid",
    rerank: bool = True,
    max_context_chars: int = 12000,
    precomputed_intent: str | None = None,
    precomputed_decision_source: str | None = None,
) -> dict[str, Any]:
    """
    Execute the two-stage AI Assistant orchestration:
    1. Stage 1: Intent routing (reusing vector search results).
    2. Stage 2: Context sufficiency evaluation & controlled escalation.
    3. Final grounded answer or question-aware summary.

    Returns a dict containing `response` (AIAssistantAskResponse) and optional
    `rag_context` (for SSE streaming).
    """
    # -------------------------------------------------------------------------
    # Stage 1: Intent Routing (skip re-classification if already understood)
    # -------------------------------------------------------------------------
    if precomputed_intent in ("rag", "document_summary"):
        routing_intent = precomputed_intent
        routing_source = precomputed_decision_source or "understanding_engine"
        initial_chunks: list[dict[str, Any]] = []
        if routing_intent == "rag" and document_id:
            initial_chunks = search_similar_chunks(
                query=question,
                top_k=top_k,
                document_id=document_id,
                organization_id=organization_id,
                project_id=project_id,
                search_mode=search_mode,
                rerank=rerank,
            ) or []
        logger.info(
            "intent_precomputed intent=%s source=%s",
            routing_intent,
            routing_source,
        )
    else:
        routing = route_intent_with_retrieval(
            question=question,
            document_id=document_id,
            organization_id=organization_id,
            project_id=project_id,
            top_k=top_k,
            search_mode=search_mode,
            rerank=rerank,
        )
        routing_intent = routing.intent
        initial_chunks = routing.initial_chunks
        logger.info(
            "intent_detected intent=%s source=%s confidence=%.2f",
            routing.intent,
            routing.decision_source,
            routing.confidence,
        )

    if routing_intent == "document_summary":
        summary_res = summarize_document(
            SummaryRequest(
                document_id=document_id or "",
                organization_id=organization_id or "",
                project_id=project_id,
            )
        )
        logger.info(
            "summary_escalation cached=%s source_chunks=%s",
            summary_res.cached,
            summary_res.source_chunks,
        )
        return {
            "response": AIAssistantAskResponse(
                intent="document_summary",
                model=summary_res.model,
                document_id=summary_res.document_id,
                summary=summary_res.summary,
                summary_type=summary_res.summary_type,
                cached=summary_res.cached,
                source_chunks=summary_res.source_chunks,
                metadata=summary_res.metadata,
            ),
            "rag_context": None,
        }

    # -------------------------------------------------------------------------
    # Stage 2: Retain Stage 1 Chunks & Evaluate Sufficiency
    # -------------------------------------------------------------------------
    chunks = initial_chunks

    if not chunks and document_id is None:
        chunks = search_similar_chunks(
            query=question,
            top_k=top_k,
            document_id=None,
            organization_id=organization_id,
            project_id=project_id,
            search_mode=search_mode,
            rerank=rerank,
        )

    logger.info(
        "embedding_search_completed chunks_found=%d reused_from_stage1=%s",
        len(chunks),
        bool(initial_chunks),
    )

    eval_result = evaluate_context_sufficiency(
        question=question,
        chunks=chunks,
        can_expand=True,
    )
    logger.info(
        "context_assessment_completed sufficient=%s action=%s",
        eval_result.context_sufficient,
        eval_result.recommended_action,
    )

    # Controlled Escalation: at most 1 broader retrieval attempt
    if eval_result.recommended_action == "broader_retrieval":
        broader_top_k = max(top_k * 3, 15)
        chunks = search_similar_chunks(
            query=question,
            top_k=broader_top_k,
            document_id=document_id,
            organization_id=organization_id,
            project_id=project_id,
            search_mode=search_mode,
            rerank=rerank,
            candidate_limit=max(broader_top_k * 2, 40),
        )
        logger.info(
            "retrieval_expanded broader_top_k=%d chunks_found=%d",
            broader_top_k,
            len(chunks),
        )
        eval_result = evaluate_context_sufficiency(
            question=question,
            chunks=chunks,
            can_expand=False,
        )
        logger.info(
            "context_assessment_completed sufficient=%s action=%s",
            eval_result.context_sufficient,
            eval_result.recommended_action,
        )

    # Escalate to Full-Document Map-Reduce if required
    if eval_result.recommended_action == "document_summary" and document_id:
        summary_res = summarize_document(
            SummaryRequest(
                document_id=document_id,
                organization_id=organization_id or "",
                project_id=project_id,
            )
        )
        logger.info(
            "summary_escalation cached=%s source_chunks=%s",
            summary_res.cached,
            summary_res.source_chunks,
        )
        # Preserve original question if it wasn't a generic summary request
        is_generic = route_user_intent(question, document_id) == "document_summary"
        if is_generic:
            logger.info("answer_generated intent=document_summary model=%s", summary_res.model)
            return {
                "response": AIAssistantAskResponse(
                    intent="document_summary",
                    model=summary_res.model,
                    document_id=summary_res.document_id,
                    summary=summary_res.summary,
                    summary_type=summary_res.summary_type,
                    cached=summary_res.cached,
                    source_chunks=summary_res.source_chunks,
                    metadata=summary_res.metadata,
                ),
                "rag_context": None,
            }

        final_text, final_model, question_answered = _answer_question_from_summary(
            question=question,
            summary_text=summary_res.summary,
            model_name=summary_res.model,
        )

        if not question_answered:
            logger.info("answer_generated intent=rag status=insufficient_evidence escalation=summary_missed")
            return {
                "response": AIAssistantAskResponse(
                    intent="rag",
                    model=final_model,
                    answer=(
                        "I could not find enough specific information in the document "
                        "to answer this question reliably."
                    ),
                    sources=[],
                    cached=False,
                    metadata={
                        "insufficient_evidence": True,
                        "escalation": True,
                        "question_answered": False,
                        "generic_summary_fallback": False,
                        "reason": eval_result.reason,
                    },
                ),
                "rag_context": None,
            }

        logger.info("answer_generated intent=rag_summary_escalation model=%s", final_model)
        esc_metadata = dict(summary_res.metadata or {})
        esc_metadata.update({
            "escalation": True,
            "question_answered": True,
            "generic_summary_fallback": False,
        })
        return {
            "response": AIAssistantAskResponse(
                intent="rag",
                model=final_model,
                document_id=summary_res.document_id,
                answer=final_text,
                sources=[],
                cached=False,
                source_chunks=summary_res.source_chunks,
                metadata=esc_metadata,
            ),
            "rag_context": None,
        }

    
    # Insufficient evidence or summary escalation without a document
    if (
        eval_result.recommended_action == "insufficient_evidence"
        or (
            eval_result.recommended_action == "document_summary"
            and not document_id
        )
        or not chunks
    ):
        logger.info(
            "answer_generated intent=rag status=insufficient_evidence "
            "reason=%s",
            eval_result.reason,
        )

        return {
            "response": AIAssistantAskResponse(
                intent="rag",
                model=None,
                answer=(
                    "I could not find enough relevant information "
                    "to answer this question reliably. Please select "
                    "a specific document or ask a more focused question."
                ),
                sources=[],
                metadata={
                    "insufficient_evidence": True,
                    "reason": eval_result.reason,
                    "evaluation": eval_result.metrics,
                },
            ),
            "rag_context": None,
        }


    # Standard Grounded RAG Generation
    rag_ctx = build_rag_context(
        chunks,
        max_context_chars=max_context_chars,
        reorder_for_attention=True,
    )
    return {
        "response": None,
        "rag_context": rag_ctx,
    }


def finalize_rag_answer(question: str, rag_ctx: dict[str, Any]) -> AIAssistantAskResponse:
    answer_res = generate_grounded_answer(question=question, rag_context=rag_ctx)
    logger.info("answer_generated intent=rag model=%s", answer_res.get("model"))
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
