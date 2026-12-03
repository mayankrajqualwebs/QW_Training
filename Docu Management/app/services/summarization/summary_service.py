"""
Summary Service
===============
Orchestrates the full Map-Reduce Document Summarization pipeline with
tenant-scoped chunk retrieval, PostgreSQL caching, and final synthesis.
"""

import os

from app.repositories.summary_repository import (
    _coerce_uuid,
    compute_chunks_content_hash,
    fetch_document_chunks_for_summary,
    get_cached_summary,
    save_summary_cache,
)
from app.schemas.summarization import (
    FinalDocumentSummary,
    SummaryConfig,
    SummaryRequest,
)
from app.services.summarization.summary_batcher import pack_chunks_into_batches
from app.services.summarization.summary_map import map_summarize_batches
from app.services.summarization.summary_reduce import reduce_summaries
from app.services.summarization.summary_synthesis import synthesize_final_summary


def summarize_document(
    request: SummaryRequest,
    config: SummaryConfig | None = None,
    database_url: str | None = None,
) -> FinalDocumentSummary:
    """
    Execute the end-to-end Map-Reduce summarization pipeline for a document,
    returning a cached summary when valid or generating and caching a new one.
    """
    cfg = config or SummaryConfig()
    target_model = request.model_name or os.getenv("GEMINI_MODEL", "gemini-2.5-flash")

    # 1. Securely fetch all ordered chunks for the tenant/project/document
    doc_info, chunks = fetch_document_chunks_for_summary(
        document_id=request.document_id,
        organization_id=request.organization_id,
        project_id=request.project_id,
        database_url=database_url,
    )

    content_hash = compute_chunks_content_hash(chunks)

    # 2. Check summary cache
    if cfg.cache_enabled and not request.force_refresh:
        cached = get_cached_summary(
            organization_id=request.organization_id,
            project_id=request.project_id,
            document_id=request.document_id,
            document_version=request.document_version,
            summary_type=request.summary_type,
            model_name=target_model,
            prompt_version=cfg.prompt_version,
            content_hash=content_hash,
            database_url=database_url,
        )
        if cached is not None:
            return FinalDocumentSummary(
                document_id=request.document_id,
                summary=cached.summary_text,
                summary_type=cached.summary_type,
                cached=True,
                model=cached.model_name,
                source_chunks=len(chunks),
                reduce_depth=0,
                metadata={"content_hash": content_hash, "prompt_version": cfg.prompt_version},
            )

    # 3. Token-aware batch packing
    batches = pack_chunks_into_batches(chunks, config=cfg)

    # 4. Bounded parallel Map summarization
    map_summaries = map_summarize_batches(
        batches,
        config=cfg,
        model_name=target_model,
    )

    # 5. Recursive Reduce
    reduction_result = reduce_summaries(
        map_summaries,
        config=cfg,
        model_name=target_model,
    )

    # Extract unique section outline in document order
    seen_sections: set[str] = set()
    section_outline: list[str] = []
    for chunk in chunks:
        if chunk.section_path:
            label = " > ".join(chunk.section_path)
            if label not in seen_sections:
                seen_sections.add(label)
                section_outline.append(label)

    # 6. Final Synthesis
    final_text, model_used = synthesize_final_summary(
        reduction_result=reduction_result,
        document_name=doc_info["document_name"],
        document_type=doc_info["document_type"],
        section_outline=section_outline,
        config=cfg,
        model_name=target_model,
    )

    if str(doc_info["document_id"]) != str(_coerce_uuid(request.document_id)):
        raise ValueError(
            f"Document ID mismatch: expected {request.document_id}, "
            f"got {doc_info['document_id']}."
        )

    # 7. Persist to cache
    if cfg.cache_enabled:
        save_summary_cache(
            organization_id=request.organization_id,
            project_id=request.project_id,
            document_id=request.document_id,
            document_version=request.document_version,
            summary_type=request.summary_type,
            summary_text=final_text,
            model_name=target_model,
            prompt_version=cfg.prompt_version,
            content_hash=content_hash,
            status="completed",
            database_url=database_url,
        )

    return FinalDocumentSummary(
        document_id=request.document_id,
        summary=final_text,
        summary_type=request.summary_type,
        cached=False,
        model=model_used,
        source_chunks=len(chunks),
        reduce_depth=reduction_result.reduce_depth,
        metadata={
            "content_hash": content_hash,
            "prompt_version": cfg.prompt_version,
            "batches_used": len(batches),
            "reduce_rounds": reduction_result.rounds_executed,
        },
    )
