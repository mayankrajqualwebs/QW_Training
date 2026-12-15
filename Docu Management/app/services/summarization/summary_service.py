"""
Summary Service
===============
Orchestrates the full Map-Reduce Document Summarization pipeline with
tenant-scoped chunk retrieval, PostgreSQL caching, and final synthesis.
"""

import os
from typing import Any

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
from app.services.ai.gemini_service import gemini_service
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


def refine_summary_text(
    *,
    base_summary: FinalDocumentSummary,
    instruction: str,
    model_name: str | None = None,
) -> FinalDocumentSummary:
    """
    Refine an existing authoritative document summary (e.g. shorter, key takeaways,
    important points, expanded bullets) without returning the unrefined cache.
    """
    clean_instruction = (instruction or "").strip()
    if not clean_instruction:
        raise ValueError("Summary refinement instruction cannot be empty.")

    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        raise RuntimeError("GEMINI_API_KEY is missing from environment.")
    target_model = model_name or os.getenv("GEMINI_MODEL", "gemini-2.5-flash")

    system_instruction = (
        "You are a document summarization assistant.\n"
        "Refine the provided authoritative document summary according to the user's "
        "formatting or length request. Only include information supported by the "
        "provided summary. Do not invent new facts."
    )
    prompt = (
        f"AUTHORITATIVE DOCUMENT SUMMARY:\n{base_summary.summary[:10000]}\n\n"
        f"USER REFINEMENT REQUEST:\n{clean_instruction}\n\n"
        "Produce the refined summary."
    )
    gen = gemini_service.generate_text(
        service="summary_service",
        operation="refine_summary_text",
        contents=prompt,
        model=target_model,
        fallback_models=("gemini-2.5-flash", "gemini-2.0-flash"),
        temperature=0.2,
        max_output_tokens=1500,
        system_instruction=system_instruction,
        timeout_ms=25000,
        http_retry_attempts=2,
        api_key=api_key,
    )
    refined_text = (gen.text or "").strip()
    if not refined_text:
        raise RuntimeError("Gemini returned an empty refined summary.")

    return FinalDocumentSummary(
        document_id=base_summary.document_id,
        summary=refined_text,
        summary_type="refined",
        cached=False,
        model=gen.model,
        source_chunks=base_summary.source_chunks,
        reduce_depth=base_summary.reduce_depth,
        metadata={
            **(base_summary.metadata or {}),
            "refined_from_cached": base_summary.cached,
            "refinement_instruction": clean_instruction[:200],
        },
    )


def resolve_authoritative_sections(
    *,
    document_id: str,
    organization_id: str,
    project_id: str | None,
    requested_sections: list[str],
    database_url: str | None = None,
) -> dict[str, Any]:
    """
    Validate requested section names against the document's actual stored
    section_path structure and return matching chunks in document order.
    """
    doc_info, chunks = fetch_document_chunks_for_summary(
        document_id=document_id,
        organization_id=organization_id,
        project_id=project_id,
        database_url=database_url,
    )

    clean_targets = [s.strip().lower() for s in requested_sections if s and s.strip()]
    available_sections: list[str] = []
    seen_avail: set[str] = set()
    section_chunks_map: dict[str, list[dict[str, Any]]] = {}
    matched_section_names: list[str] = []
    exact_section_names: list[str] = []

    for chunk in chunks:
        path = getattr(chunk, "section_path", None) or []
        label = " > ".join(str(p) for p in path if p) if path else ""
        if label and label not in seen_avail:
            seen_avail.add(label)
            available_sections.append(label)

        label_lower = label.lower()
        text_lower = (getattr(chunk, "text", "") or "")[:200].lower()
        is_exact = bool(label_lower and any(t == label_lower for t in clean_targets))
        is_match = is_exact or (
            bool(label_lower and any(t in label_lower for t in clean_targets))
            or (not label_lower and any(t in text_lower for t in clean_targets))
        )

        if is_match:
            bucket_key = label or "__unheaded__"
            if label and label not in matched_section_names:
                matched_section_names.append(label)
            if is_exact and label not in exact_section_names:
                exact_section_names.append(label)
            section_chunks_map.setdefault(bucket_key, []).append(
                {
                    "document_id": str(doc_info["document_id"]),
                    "document_name": doc_info["document_name"],
                    "chunk_index": getattr(chunk, "chunk_index", 0),
                    "page_numbers": list(getattr(chunk, "page_numbers", None) or []),
                    "section_path": list(path),
                    "text": getattr(chunk, "text", ""),
                }
            )

    # Prefer exact full-path match if one exists; otherwise detect ambiguous duplicate titles.
    if len(exact_section_names) == 1:
        selected_names = exact_section_names
        raw_selected = section_chunks_map.get(exact_section_names[0], [])
    elif len(matched_section_names) > 1:
        return {
            "document_name": doc_info["document_name"],
            "ambiguous": True,
            "matched_sections": matched_section_names,
            "available_sections": available_sections[:25],
            "matched_chunks": [],
        }
    else:
        selected_names = matched_section_names
        raw_selected = []
        for items in section_chunks_map.values():
            raw_selected.extend(items)

    matched_chunks = [
        {"source_id": f"S{idx + 1}", **item}
        for idx, item in enumerate(raw_selected)
    ]

    return {
        "document_name": doc_info["document_name"],
        "ambiguous": False,
        "matched_sections": selected_names,
        "available_sections": available_sections[:25],
        "matched_chunks": matched_chunks,
    }
