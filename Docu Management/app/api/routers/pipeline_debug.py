"""
Pipeline Debug & Testing API Router
===================================
Provides interactive endpoints to test and inspect each stage of the
document preprocessing and RAG pipeline via Swagger UI (/docs) or Postman.
"""

import asyncio
import os
from pathlib import Path
import tempfile
from typing import Optional

from fastapi import APIRouter, File, HTTPException, UploadFile, status
from pydantic import BaseModel, Field

from app.schemas.summarization import SummaryRequest
from app.services.documents.answer_generation import generate_grounded_answer
from app.services.documents.chunking import ChunkingConfig, chunk_document
from app.services.documents.cleaning import clean_document
from app.services.documents.context_builder import build_rag_context
from app.services.documents.enrichment import enrich_document_metadata
from app.services.documents.extraction import extract_document
from app.services.documents.ocr import run_ocr_on_pdf
from app.services.documents.parsing import parse_document_structure
from app.services.documents.search import search_similar_chunks
from app.services.summarization.intent_router import route_user_intent
from app.services.summarization.summary_service import summarize_document

router = APIRouter(prefix="/debug/pipeline", tags=["Pipeline Debug"])


async def _save_upload_to_temp(upload: UploadFile) -> str:
    filename = upload.filename or "document.pdf"
    ext = Path(filename).suffix.lower()
    if ext not in {".pdf", ".docx"}:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Only .pdf and .docx files are supported.",
        )

    content = await upload.read()
    tmp = tempfile.NamedTemporaryFile(suffix=ext, delete=False)
    tmp.write(content)
    tmp.close()
    return tmp.name


def _cleanup_temp(path: str) -> None:
    if path and os.path.exists(path):
        try:
            os.remove(path)
        except OSError:
            pass


def _run_extract_and_ocr(tmp_path: str):
    extracted = extract_document(tmp_path)
    if Path(tmp_path).suffix.lower() == ".pdf":
        extracted = run_ocr_on_pdf(file_path=tmp_path, document=extracted)
    return extracted


@router.post("/extract")
async def debug_extract(file: UploadFile = File(...)):
    """Run Stage 1 (Extraction) & Stage 2 (Parallel OCR) and return raw blocks."""
    tmp_path = await _save_upload_to_temp(file)
    try:
        extracted = await asyncio.to_thread(_run_extract_and_ocr, tmp_path)
        return extracted.to_dict()
    finally:
        _cleanup_temp(tmp_path)


@router.post("/parse")
async def debug_parse(file: UploadFile = File(...)):
    """Run Stages 1-4 (Extract, OCR, Clean, Structural Parse) and return sections."""
    tmp_path = await _save_upload_to_temp(file)
    try:
        def _run():
            extracted = _run_extract_and_ocr(tmp_path)
            cleaned = clean_document(extracted)
            return parse_document_structure(cleaned)

        parsed = await asyncio.to_thread(_run)
        return parsed.to_dict()
    finally:
        _cleanup_temp(tmp_path)


@router.post("/chunk")
async def debug_chunk(
    file: UploadFile = File(...),
    target_tokens: int = 250,
    max_tokens: int = 350,
    overlap_tokens: int = 35,
):
    """Run Stages 1-5 and return token-aware, table-preserving chunks."""
    tmp_path = await _save_upload_to_temp(file)
    try:
        def _run():
            extracted = _run_extract_and_ocr(tmp_path)
            cleaned = clean_document(extracted)
            parsed = parse_document_structure(cleaned)
            cfg = ChunkingConfig(
                target_tokens=target_tokens,
                max_tokens=max_tokens,
                overlap_tokens=overlap_tokens,
                use_token_chunking=True,
            )
            return chunk_document(parsed, config=cfg)

        chunked = await asyncio.to_thread(_run)
        return chunked.to_dict()
    finally:
        _cleanup_temp(tmp_path)


@router.post("/enrich")
async def debug_enrich(
    file: UploadFile = File(...),
    document_id: Optional[str] = None,
    organization_id: Optional[str] = None,
    project_id: Optional[str] = None,
):
    """Run Stages 1-6 and return chunks with contextual breadcrumbs."""
    tmp_path = await _save_upload_to_temp(file)
    try:
        def _run():
            extracted = _run_extract_and_ocr(tmp_path)
            cleaned = clean_document(extracted)
            parsed = parse_document_structure(cleaned)
            chunked = chunk_document(parsed)
            return enrich_document_metadata(
                chunked_document=chunked,
                document_id=document_id,
                organization_id=organization_id,
                project_id=project_id,
            )

        enriched = await asyncio.to_thread(_run)
        return enriched.to_dict()
    finally:
        _cleanup_temp(tmp_path)


class DebugSearchRequest(BaseModel):
    query: str = Field(..., min_length=1)
    top_k: int = Field(5, ge=1, le=50)
    document_id: Optional[str] = None
    organization_id: Optional[str] = None
    project_id: Optional[str] = None
    search_mode: str = Field("hybrid", pattern="^(hybrid|vector|text)$")
    rerank: bool = True


@router.post("/search")
async def debug_search(data: DebugSearchRequest):
    """Run Stage 9 (Hybrid Search + Cross-Encoder Reranking) and inspect scores."""
    results = await asyncio.to_thread(
        search_similar_chunks,
        query=data.query,
        top_k=data.top_k,
        document_id=data.document_id,
        organization_id=data.organization_id,
        project_id=data.project_id,
        search_mode=data.search_mode,
        rerank=data.rerank,
    )
    return {"count": len(results), "results": results}


class DebugAskRequest(BaseModel):
    question: str = Field(..., min_length=1)
    top_k: int = Field(5, ge=1, le=20)
    document_id: Optional[str] = None
    organization_id: Optional[str] = None
    project_id: Optional[str] = None
    search_mode: str = Field("hybrid", pattern="^(hybrid|vector|text)$")
    rerank: bool = True
    max_context_chars: int = Field(12000, ge=500, le=50000)


@router.post("/ask")
async def debug_ask(data: DebugAskRequest):
    """
    Run Intent Router -> either Full-Document Map-Reduce Summarization
    or Stages 9-11 (RAG Retrieval, Lost-in-the-Middle Context, Grounded Answer).
    """
    intent = route_user_intent(data.question, data.document_id)

    if intent == "document_summary":
        if not data.document_id or not data.organization_id or not data.project_id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="document_id, organization_id, and project_id are required for full-document summarization.",
            )
        try:
            summary_result = await asyncio.to_thread(
                summarize_document,
                SummaryRequest(
                    document_id=data.document_id,
                    organization_id=data.organization_id,
                    project_id=data.project_id,
                ),
            )
            return summary_result.to_dict()
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))

    def _run():
        results = search_similar_chunks(
            query=data.question,
            top_k=data.top_k,
            document_id=data.document_id,
            organization_id=data.organization_id,
            project_id=data.project_id,
            search_mode=data.search_mode,
            rerank=data.rerank,
        )
        rag_ctx = build_rag_context(
            results,
            max_context_chars=data.max_context_chars,
            reorder_for_attention=True,
        )
        answer = generate_grounded_answer(
            question=data.question,
            rag_context=rag_ctx,
        )
        return {
            "answer": answer.get("answer"),
            "model": answer.get("model"),
            "sources": answer.get("sources"),
            "context_stats": {
                "used_chunks": rag_ctx.get("used_chunks"),
                "context_chars": rag_ctx.get("context_chars"),
            },
        }

    return await asyncio.to_thread(_run)
