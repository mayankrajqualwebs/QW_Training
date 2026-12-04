"""
AI Orchestrator
===============

Connects:

Stage 1:
    Intent Routing + Initial Retrieval

Stage 2:
    Context Sufficiency Evaluation

Controlled Escalation:
    Maximum one broader retrieval attempt.
    Full-document Map-Reduce when a selected document is available.

Final Stage:
    Grounded Answer Generation.

The orchestrator also provides structured observability logs.
"""

import logging
import os
from typing import Any

from google import genai
from google.genai import types

from app.schemas.ai import AIAssistantAskResponse
from app.schemas.summarization import SummaryRequest

from app.services.documents.answer_generation import (
    generate_grounded_answer,
)

from app.services.documents.context_builder import (
    build_rag_context,
)

from app.services.documents.search import (
    search_similar_chunks,
)

from app.services.documents.sufficiency_evaluator import (
    evaluate_context_sufficiency,
)

from app.services.summarization.intent_router import (
    route_intent_with_retrieval,
)

from app.services.summarization.summary_service import (
    summarize_document,
)


logger = logging.getLogger("app.ai_orchestrator")


# ============================================================
# Question-Aware Summary Answering
# ============================================================

def _answer_question_from_summary(
    question: str,
    summary_text: str,
    model_name: str | None = None,
) -> tuple[str, str, bool]:
    """
    Answer a specific analytical question using the comprehensive
    Map-Reduce summary.

    Returns:
        answer_text
        model_name
        question_answered

    question_answered=False means the system returned the generic
    summary because question-specific generation was unavailable
    or unsuccessful.
    """

    api_key = os.getenv("GEMINI_API_KEY")

    selected_model = (
        model_name
        or os.getenv("GEMINI_MODEL", "gemini-2.5-flash")
    )

    if not api_key:
        logger.warning(
            "Question-aware summary synthesis skipped: "
            "GEMINI_API_KEY is not configured."
        )

        return summary_text, selected_model, False

    prompt = (
        "You are answering a user's question using a comprehensive "
        "summary generated from a document.\n\n"

        "STRICT RULES:\n"
        "1. Use ONLY information contained in the supplied summary.\n"
        "2. Do not invent facts, values, dates, names, or conclusions.\n"
        "3. Answer the user's specific question directly.\n"
        "4. If the summary does not contain enough information, "
        "clearly state that the available summary does not provide "
        "enough information to answer.\n"
        "5. Do not return a generic document summary unless the "
        "user explicitly requested one.\n\n"

        f"DOCUMENT SUMMARY:\n{summary_text}\n\n"

        f"USER QUESTION:\n{question}"
    )

    client = None

    try:
        client = genai.Client(
            api_key=api_key,
            http_options=types.HttpOptions(
                timeout=20000,
                retry_options=types.HttpRetryOptions(
                    attempts=1,
                ),
            ),
        )

        response = client.models.generate_content(
            model=selected_model,
            contents=prompt,
            config=types.GenerateContentConfig(
                temperature=0.2,
                max_output_tokens=1500,
            ),
        )

        answer = (response.text or "").strip()

        if not answer:
            logger.warning(
                "Question-aware summary synthesis returned empty output."
            )

            return summary_text, selected_model, False

        return answer, selected_model, True

    except Exception:
        logger.exception(
            "Question-aware summary synthesis failed."
        )

        return summary_text, selected_model, False

    finally:
        if client is not None:
            try:
                client.close()
            except Exception:
                logger.warning(
                    "Failed to close Gemini client.",
                    exc_info=True,
                )


# ============================================================
# Response Helpers
# ============================================================

def _build_insufficient_evidence_response(
    reason: str,
    metrics: dict[str, Any] | None = None,
    requires_document_selection: bool = False,
) -> dict[str, Any]:
    """
    Build a consistent insufficient-evidence response.

    This response intentionally does not contain retrieved sources
    because no grounded answer was generated from them.
    """

    if requires_document_selection:
        answer = (
            "Please select a specific document before requesting "
            "a document summary."
        )
    else:
        answer = (
            "I could not find enough relevant information in the "
            "available documents to answer this question reliably. "
            "Please select a specific document or ask a more focused "
            "question."
        )

    return {
        "response": AIAssistantAskResponse(
            intent="rag",
            model=None,
            answer=answer,
            sources=[],
            metadata={
                "insufficient_evidence": True,
                "requires_document_selection": (
                    requires_document_selection
                ),
                "reason": reason,
                "evaluation": metrics or {},
            },
        ),
        "rag_context": None,
    }


# ============================================================
# Main Orchestrator
# ============================================================

def orchestrate_ai_request(
    question: str,
    project_id: str,
    organization_id: str | None = None,
    document_id: str | None = None,
    top_k: int = 5,
    search_mode: str = "hybrid",
    rerank: bool = True,
    max_context_chars: int = 12000,
) -> dict[str, Any]:
    """
    Execute the AI Assistant orchestration.

    Flow:

        1. Stage 1: Intent routing and initial retrieval.
        2. Direct Map-Reduce for generic summary requests.
        3. Stage 2: Context sufficiency evaluation.
        4. One broader retrieval attempt when recommended.
        5. Map-Reduce escalation when a selected document exists.
        6. Insufficient-evidence response when context is inadequate.
        7. Grounded RAG context construction.

    Returns:
        {
            "response": AIAssistantAskResponse | None,
            "rag_context": dict | None,
        }

    If response is not None:
        The request has already been completed.

    If rag_context is not None:
        The caller should continue with grounded answer generation.
    """

    # --------------------------------------------------------
    # Validate basic request parameters
    # --------------------------------------------------------

    if not question or not question.strip():
        return _build_insufficient_evidence_response(
            reason="The question is empty.",
        )

    if not project_id:
        raise ValueError(
            "project_id is required for AI orchestration."
        )

    if top_k < 1:
        raise ValueError("top_k must be greater than zero.")

    # --------------------------------------------------------
    # Stage 1: Intent Routing + Initial Retrieval
    # --------------------------------------------------------

    routing = route_intent_with_retrieval(
        question=question,
        document_id=document_id,
        organization_id=organization_id,
        project_id=project_id,
        top_k=top_k,
        search_mode=search_mode,
        rerank=rerank,
    )

    logger.info(
        "intent_detected intent=%s source=%s confidence=%.2f",
        routing.intent,
        routing.decision_source,
        routing.confidence,
    )

    # --------------------------------------------------------
    # Direct Full-Document Summary
    # --------------------------------------------------------

    if routing.intent == "document_summary":

        if not document_id:
            logger.info(
                "summary_request_rejected reason=document_not_selected"
            )

            return _build_insufficient_evidence_response(
                reason="A document must be selected before summarization.",
                requires_document_selection=True,
            )

        summary_res = summarize_document(
            SummaryRequest(
                document_id=document_id,
                organization_id=organization_id or "",
                project_id=project_id,
            )
        )

        logger.info(
            "summary_completed type=direct cached=%s source_chunks=%s",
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

    # --------------------------------------------------------
    # Stage 2: Context Sufficiency Evaluation
    # --------------------------------------------------------

    chunks = routing.initial_chunks or []

    logger.info(
        "embedding_search_completed chunks_found=%d reused_from_stage1=%s",
        len(chunks),
        bool(chunks),
    )

    eval_result = evaluate_context_sufficiency(
        question=question,
        chunks=chunks,
        can_expand=True,
    )

    logger.info(
        "context_assessment_completed "
        "sufficient=%s action=%s confidence=%.4f "
        "score_source=%s coverage=%.4f",
        eval_result.context_sufficient,
        eval_result.recommended_action,
        eval_result.confidence,
        eval_result.metrics.get("score_source", "unknown"),
        eval_result.metrics.get("query_coverage", 0.0),
    )

    # --------------------------------------------------------
    # Controlled Escalation: One Broader Retrieval Attempt
    # --------------------------------------------------------

    if eval_result.recommended_action == "broader_retrieval":

        broader_top_k = max(top_k * 3, 15)

        broader_candidate_limit = max(
            broader_top_k * 2,
            40,
        )

        chunks = search_similar_chunks(
            query=question,
            top_k=broader_top_k,
            document_id=document_id,
            organization_id=organization_id,
            project_id=project_id,
            search_mode=search_mode,
            rerank=rerank,
            candidate_limit=broader_candidate_limit,
        )

        logger.info(
            "retrieval_expanded broader_top_k=%d "
            "candidate_limit=%d chunks_found=%d",
            broader_top_k,
            broader_candidate_limit,
            len(chunks),
        )

        # Re-evaluate after expansion.
        # can_expand=False prevents another retrieval request.
        eval_result = evaluate_context_sufficiency(
            question=question,
            chunks=chunks,
            can_expand=False,
        )

        logger.info(
            "context_assessment_completed "
            "sufficient=%s action=%s confidence=%.4f "
            "score_source=%s coverage=%.4f",
            eval_result.context_sufficient,
            eval_result.recommended_action,
            eval_result.confidence,
            eval_result.metrics.get("score_source", "unknown"),
            eval_result.metrics.get("query_coverage", 0.0),
        )

    # --------------------------------------------------------
    # Full-Document Map-Reduce Escalation
    # --------------------------------------------------------

    if eval_result.recommended_action == "document_summary":

        if not document_id:
            logger.info(
                "summary_escalation_skipped "
                "reason=document_not_selected"
            )

            return _build_insufficient_evidence_response(
                reason=eval_result.reason,
                metrics=eval_result.metrics,
            )

        summary_res = summarize_document(
            SummaryRequest(
                document_id=document_id,
                organization_id=organization_id or "",
                project_id=project_id,
            )
        )

        logger.info(
            "summary_escalation_completed cached=%s source_chunks=%s",
            summary_res.cached,
            summary_res.source_chunks,
        )

        # A direct generic summary request was already handled
        # before retrieval. Reaching this branch means that a
        # question-specific RAG request required escalation.
        #
        # Therefore, preserve the original question and use the
        # comprehensive summary to answer it.
        final_text, final_model, question_answered = (
            _answer_question_from_summary(
                question=question,
                summary_text=summary_res.summary,
                model_name=summary_res.model,
            )
        )

        logger.info(
            "answer_generated intent=document_summary "
            "model=%s question_answered=%s fallback_used=%s",
            final_model,
            question_answered,
            not question_answered,
        )

        summary_metadata = dict(
            summary_res.metadata or {}
        )

        summary_metadata.update({
            "escalation": True,
            "question_answered": question_answered,
            "generic_summary_fallback": not question_answered,
            "sufficiency_reason": eval_result.reason,
            "sufficiency_evaluation": eval_result.metrics,
        })

        return {
            "response": AIAssistantAskResponse(
                intent="document_summary",
                model=final_model,
                document_id=summary_res.document_id,
                summary=final_text,
                summary_type=summary_res.summary_type,
                cached=summary_res.cached,
                source_chunks=summary_res.source_chunks,
                metadata=summary_metadata,
            ),
            "rag_context": None,
        }

    # --------------------------------------------------------
    # Final Evidence Gate
    # --------------------------------------------------------

    # Do not proceed to RAG generation if the evaluator rejected
    # the context, regardless of whether chunks were retrieved.
    #
    # This also catches unexpected or unsupported evaluator actions.

    if (
        not eval_result.context_sufficient
        or eval_result.recommended_action != "answer"
        or not chunks
    ):

        logger.info(
            "answer_generation_blocked "
            "reason=insufficient_evidence evaluator_action=%s",
            eval_result.recommended_action,
        )

        return _build_insufficient_evidence_response(
            reason=eval_result.reason,
            metrics=eval_result.metrics,
        )

    # --------------------------------------------------------
    # Standard Grounded RAG Context Construction
    # --------------------------------------------------------

    rag_ctx = build_rag_context(
        chunks,
        max_context_chars=max_context_chars,
        reorder_for_attention=True,
    )

    if not rag_ctx:
        logger.warning(
            "rag_context_construction_failed"
        )

        return _build_insufficient_evidence_response(
            reason="Unable to construct a usable RAG context.",
            metrics=eval_result.metrics,
        )

    logger.info(
        "rag_context_built used_chunks=%s context_chars=%s",
        rag_ctx.get("used_chunks"),
        rag_ctx.get("context_chars"),
    )

    return {
        "response": None,
        "rag_context": rag_ctx,
    }


# ============================================================
# Final Grounded Answer Generation
# ============================================================

def finalize_rag_answer(
    question: str,
    rag_ctx: dict[str, Any],
) -> AIAssistantAskResponse:
    """
    Generate the final answer using the constructed RAG context.

    The answer generator is responsible for:
        - Using only supplied context.
        - Avoiding unsupported claims.
        - Abstaining when evidence is insufficient.
        - Returning source references for the answer.
    """

    if not rag_ctx:
        return AIAssistantAskResponse(
            intent="rag",
            model=None,
            answer=(
                "I could not construct enough document context "
                "to answer this question reliably."
            ),
            sources=[],
            metadata={
                "insufficient_evidence": True,
            },
        )

    answer_res = generate_grounded_answer(
        question=question,
        rag_context=rag_ctx,
    )

    logger.info(
        "answer_generated intent=rag model=%s",
        answer_res.get("model"),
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