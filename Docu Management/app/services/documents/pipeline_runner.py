import asyncio
from pathlib import Path
from typing import Any
from uuid import uuid4

from app.services.documents.chunking import ChunkingConfig, chunk_document
from app.services.documents.cleaning import clean_document
from app.services.documents.embedding import EmbeddingConfig, embed_enriched_document
from app.services.documents.enrichment import enrich_document_metadata
from app.services.documents.extraction import extract_document
from app.services.documents.ocr import run_ocr_on_pdf
from app.services.documents.parsing import parse_document_structure
from app.services.documents.storage import (
    store_embedded_document,
    update_document_status,
)


async def process_document_pipeline_async(
    file_path: str | Path,
    document_id: str | None = None,
    organization_id: str | None = None,
    project_id: str | None = None,
    document_name: str | None = None,
    chunking_config: ChunkingConfig | None = None,
    embedding_config: EmbeddingConfig | None = None,
    database_url: str | None = None,
) -> dict[str, Any]:
    """
    Asynchronously execute the full document ingestion pipeline (Stages 1-8)
    with stage-by-stage progress tracking in PostgreSQL.

    Designed for FastAPI BackgroundTasks or async worker queues.
    """
    path = Path(file_path)
    doc_id = document_id or str(uuid4())
    doc_name = document_name or path.name
    doc_type = path.suffix.lstrip(".").lower() or "unknown"

    def _set_status(status: str, progress: int, error: str | None = None) -> None:
        update_document_status(
            document_id=doc_id,
            status=status,
            progress_pct=progress,
            document_name=doc_name,
            document_type=doc_type,
            organization_id=organization_id,
            project_id=project_id,
            error_message=error,
            database_url=database_url,
        )

    try:
        await asyncio.to_thread(_set_status, "PENDING", 0)

        # Stage 1: Extraction
        await asyncio.to_thread(_set_status, "EXTRACTING", 10)
        extracted = await asyncio.to_thread(extract_document, path)
        extracted.document_name = doc_name

        # Stage 2: Parallel OCR fallback (PDF only)
        if path.suffix.lower() == ".pdf":
            await asyncio.to_thread(_set_status, "OCR", 25)
            extracted = await asyncio.to_thread(
                run_ocr_on_pdf, file_path=path, document=extracted
            )

        # Stage 3 & 4: Cleaning & Structural Parsing
        await asyncio.to_thread(_set_status, "PARSING", 40)
        cleaned = await asyncio.to_thread(clean_document, extracted)
        parsed = await asyncio.to_thread(parse_document_structure, cleaned)

        # Stage 5: Token-Aware & Table-Preserving Chunking
        await asyncio.to_thread(_set_status, "CHUNKING", 55)
        chunked = await asyncio.to_thread(chunk_document, parsed, chunking_config)

        # Stage 6: Contextual Enrichment
        await asyncio.to_thread(_set_status, "ENRICHING", 65)
        enriched = await asyncio.to_thread(
            enrich_document_metadata,
            chunked_document=chunked,
            document_id=doc_id,
            organization_id=organization_id,
            project_id=project_id,
        )

        # Stage 7: Embedding
        await asyncio.to_thread(_set_status, "EMBEDDING", 80)
        embedded = await asyncio.to_thread(
            embed_enriched_document, enriched, embedding_config
        )

        # Stage 8: Vector & Full-Text Storage
        await asyncio.to_thread(_set_status, "STORING", 90)
        stored_count = await asyncio.to_thread(
            store_embedded_document,
            embedded_document=embedded,
            organization_id=organization_id,
            project_id=project_id,
            database_url=database_url,
        )

        await asyncio.to_thread(_set_status, "READY", 100)

        return {
            "document_id": doc_id,
            "document_name": doc_name,
            "status": "READY",
            "progress_pct": 100,
            "chunks_stored": stored_count,
        }

    except Exception as exc:
        await asyncio.to_thread(_set_status, "FAILED", 0, str(exc))
        raise


def _resolve_doc_extension(
    file_name: str,
    s3_key: str,
    content_type: str | None = None,
    original_name: str | None = None,
) -> str | None:
    if content_type:
        ct = content_type.lower().split(";")[0].strip()
        if ct == "application/pdf":
            return ".pdf"
        if ct == "application/vnd.openxmlformats-officedocument.wordprocessingml.document":
            return ".docx"

    for candidate in (original_name, file_name, s3_key):
        if candidate:
            ext = Path(candidate).suffix.lower()
            if ext in {".pdf", ".docx"}:
                return ext
    return None


async def run_s3_document_pipeline_async(
    file_id: str,
    s3_key: str,
    file_name: str,
    organization_id: str | None = None,
    project_id: str | None = None,
    content_type: str | None = None,
    original_name: str | None = None,
    database_url: str | None = None,
) -> dict[str, Any] | None:
    """
    Download a verified file from S3 to a temporary local path and run the
    full document ingestion pipeline asynchronously.
    """
    import os
    import tempfile
    from app.services.storage_service import StorageService

    ext = _resolve_doc_extension(
        file_name=file_name,
        s3_key=s3_key,
        content_type=content_type,
        original_name=original_name,
    )
    if ext not in {".pdf", ".docx"}:
        # Unsupported file types for AI ingestion are skipped cleanly
        return None

    tmp_file = tempfile.NamedTemporaryFile(suffix=ext, delete=False)
    tmp_path = tmp_file.name
    tmp_file.close()

    try:
        storage = StorageService()
        await storage.download_file_to_path(s3_key, tmp_path)

        return await process_document_pipeline_async(
            file_path=tmp_path,
            document_id=file_id,
            organization_id=organization_id,
            project_id=project_id,
            document_name=file_name,
            database_url=database_url,
        )
    finally:
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass
