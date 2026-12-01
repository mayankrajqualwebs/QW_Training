"""
End-to-end smoke test for the Docu Management document pipeline.

Run from the backend/project root:
    python -u test_full_document_pipeline.py

Optional environment variables:
    TEST_DOCUMENT_PATH   PDF/DOCX path (default: dummy_ai_qa_test_document.pdf)
    TEST_QUERY           Question to ask against the test document
    TEST_DOCUMENT_ID     Stable ID for this test run (otherwise generated)

WARNING:
- This test stores embedded chunks in your configured vector database.
- Use a test document and test database/project environment.
"""

import os
import sys
import traceback
from pathlib import Path
from uuid import uuid4

PROJECT_ROOT = Path(__file__).resolve().parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.services.documents.extraction import extract_document
from app.services.documents.ocr import run_ocr_on_pdf
from app.services.documents.cleaning import clean_document
from app.services.documents.parsing import parse_document_structure
from app.services.documents.chunking import chunk_document
from app.services.documents.enrichment import enrich_document_metadata
from app.services.documents.embedding import embed_enriched_document
from app.services.documents.storage import store_embedded_document
from app.services.documents.search import search_similar_chunks
from app.services.documents.context_builder import build_rag_context
from app.services.documents.answer_generation import generate_grounded_answer


def stage(name: str, fn):
    print(f"\n{'=' * 70}", flush=True)
    print(name, flush=True)
    print("=" * 70, flush=True)
    result = fn()
    print(f"PASS: {name}", flush=True)
    return result


def print_sources(sources: list[dict]) -> None:
    """Print a compact source summary instead of dumping large metadata."""
    print("\nSources:", flush=True)
    if not sources:
        print("  No sources returned.", flush=True)
        return

    for source in sources:
        if not isinstance(source, dict):
            print(f"  {source}", flush=True)
            continue

        print(
            "  "
            f"{source.get('source_id', '?')} | "
            f"{source.get('document_name', 'Unknown document')} | "
            f"page(s): {source.get('page_numbers', source.get('page_number', '?'))} | "
            f"chunk: {source.get('chunk_index', '?')} | "
            f"similarity: {source.get('similarity', '?')}",
            flush=True,
        )


def main():
    file_path = Path(
        os.getenv(
            "TEST_DOCUMENT_PATH",
            "dummy_ai_qa_test_document.pdf",
        )
    ).resolve()

    if not file_path.exists():
        raise FileNotFoundError(
            f"Test document not found: {file_path}\n"
            "Set TEST_DOCUMENT_PATH to an existing PDF or DOCX."
        )

    if file_path.suffix.lower() not in {".pdf", ".docx"}:
        raise ValueError("Pipeline test supports PDF and DOCX only.")

    document_id = os.getenv("TEST_DOCUMENT_ID") or str(uuid4())
    question = os.getenv(
        "TEST_QUERY",
        "Under what circumstances can an employee book accommodation "
        "or transportation above the standard policy limits, and "
        "whose approval is required?",
    )

    print(f"Document: {file_path}", flush=True)
    print(f"Test document ID: {document_id}", flush=True)
    print(
        "WARNING: This test stores chunks in your configured vector database.",
        flush=True,
    )

    extracted = stage(
        "Stage 1 - Extraction",
        lambda: extract_document(file_path),
    )

    if file_path.suffix.lower() == ".pdf":
        extracted = stage(
            "Stage 2 - OCR fallback",
            lambda: run_ocr_on_pdf(
                file_path=file_path,
                document=extracted,
            ),
        )
    else:
        print(
            "\nStage 2 - OCR fallback: SKIPPED "
            "(DOCX is digitally parsed)",
            flush=True,
        )

    cleaned = stage(
        "Stage 3 - Cleaning",
        lambda: clean_document(extracted),
    )

    parsed = stage(
        "Stage 4 - Structural parsing",
        lambda: parse_document_structure(cleaned),
    )

    chunked = stage(
        "Stage 5 - Chunking",
        lambda: chunk_document(parsed),
    )

    chunks = getattr(chunked, "chunks", None)
    if not chunks:
        raise RuntimeError("Chunking produced zero chunks.")
    print(f"Chunks created: {len(chunks)}", flush=True)

    enriched = stage(
        "Stage 6 - Metadata enrichment",
        lambda: enrich_document_metadata(
            chunked_document=chunked,
            document_id=document_id,
        ),
    )

    embedded = stage(
        "Stage 7 - Embedding",
        lambda: embed_enriched_document(enriched),
    )

    stage(
        "Stage 8 - Vector storage",
        lambda: store_embedded_document(embedded),
    )

    stored_document_id = (
        getattr(enriched, "document_id", None) or document_id
    )

    search_results = stage(
        "Stage 9 - Retrieval",
        lambda: search_similar_chunks(
            question,
            top_k=5,
            document_id=stored_document_id,
        ),
    )

    if not search_results:
        raise RuntimeError(
            "Retrieval returned no chunks. Confirm vector storage completed "
            "and the document ID matches the stored records."
        )

    print(f"Retrieved chunks: {len(search_results)}", flush=True)

    rag_context = stage(
        "Stage 10 - Context building",
        lambda: build_rag_context(
            search_results,
            max_context_chars=12000,
        ),
    )

    answer_result = stage(
        "Stage 11 - Grounded answer generation",
        lambda: generate_grounded_answer(
            question=question,
            rag_context=rag_context,
        ),
    )

    # Do not claim the generation stage passed if the answer is blank.
    answer = (answer_result.get("answer") or "").strip()
    structured = answer_result.get("structured_answer") or {}

    if not answer:
        raise RuntimeError(
            "Stage 11 returned an empty answer. "
            f"Structured result: {structured!r}"
        )

    print("\n" + "=" * 70, flush=True)
    print("PIPELINE COMPLETED SUCCESSFULLY", flush=True)
    print("=" * 70, flush=True)

    print(f"\nQuestion:\n{question}", flush=True)
    print(f"\nAnswer:\n{answer}", flush=True)

    if structured:
        print("\nStructured answer fields:", flush=True)
        print(f"Status: {structured.get('status')}", flush=True)

        key_points = structured.get("key_points") or []
        if key_points:
            print("\nKey points:", flush=True)
            for point in key_points:
                print(f"- {point}", flush=True)

        citations = structured.get("citations") or []
        print(f"\nVerified citations: {len(citations)}", flush=True)
        for citation in citations:
            print(
                f"  {citation.get('source_id')} | "
                f"{citation.get('document_name')} | "
                f"page: {citation.get('page_number')}",
                flush=True,
            )

        limitations = structured.get("limitations") or []
        if limitations:
            print("\nLimitations:", flush=True)
            for limitation in limitations:
                print(f"- {limitation}", flush=True)

    print_sources(answer_result.get("sources") or rag_context.get("sources", []))
    print(f"\nModel: {answer_result.get('model')}", flush=True)


if __name__ == "__main__":
    try:
        main()
    except Exception:
        traceback.print_exc()
        sys.exit(1)
