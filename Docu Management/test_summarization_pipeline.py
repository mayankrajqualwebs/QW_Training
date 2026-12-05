
"""
End-to-End Verification for the Map-Reduce Document Summarization Pipeline.

Displays:
- Timestamped stage progress
- Elapsed time
- Live activity indicator during long operations
- Pipeline and cache verification
- Summary output preview

Run with:
    .\\venv\\Scripts\\python.exe test_summarization_pipeline.py
"""

import asyncio
import logging
import sys
import time
from datetime import datetime
from pathlib import Path
from uuid import uuid4

PROJECT_ROOT = Path(__file__).resolve().parent

if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from dotenv import load_dotenv

load_dotenv(PROJECT_ROOT / ".env")

from app.schemas.summarization import SummaryRequest
from app.services.documents.pipeline_runner import (
    process_document_pipeline_async,
)
from app.services.summarization.intent_router import (
    route_user_intent,
)
from app.services.summarization.summary_service import (
    summarize_document,
)


# ---------------------------------------------------------
# Logging configuration
# ---------------------------------------------------------

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)-7s | %(name)s | %(message)s",
    datefmt="%H:%M:%S",
)

# Reduce noisy third-party logs.
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("google").setLevel(logging.WARNING)
logging.getLogger("sentence_transformers").setLevel(logging.WARNING)


# ---------------------------------------------------------
# Progress helpers
# ---------------------------------------------------------

START_TIME = time.perf_counter()


def elapsed_time() -> str:
    elapsed = time.perf_counter() - START_TIME
    return f"{elapsed:.2f}s"


def print_stage(message: str) -> None:
    timestamp = datetime.now().strftime("%H:%M:%S")

    print(
        f"\n[{timestamp} | +{elapsed_time()}] "
        f"{message}",
        flush=True,
    )


def print_success(message: str) -> None:
    print(
        f"[PASS | +{elapsed_time()}] {message}",
        flush=True,
    )


def print_info(message: str) -> None:
    print(
        f"[INFO | +{elapsed_time()}] {message}",
        flush=True,
    )


async def run_with_progress(label: str, operation):
    """
    Run a blocking or async operation while displaying
    a live activity indicator.

    This indicates that the operation is still running.
    It does not represent exact Map/Reduce batch progress.
    """

    spinner = ["|", "/", "-", "\\"]
    operation_task = asyncio.create_task(operation)
    spinner_index = 0

    print(f"\n{label}", flush=True)

    try:
        while not operation_task.done():
            symbol = spinner[spinner_index % len(spinner)]

            print(
                f"\r  {symbol} Working... "
                f"(elapsed {elapsed_time()})",
                end="",
                flush=True,
            )

            spinner_index += 1

            try:
                await asyncio.wait_for(
                    asyncio.shield(operation_task),
                    timeout=0.5,
                )
            except asyncio.TimeoutError:
                continue

        result = await operation_task

        print(
            f"\r  Completed. "
            f"(elapsed {elapsed_time()})"
            + " " * 20,
            flush=True,
        )

        return result

    except Exception:
        print(
            f"\r  Failed. "
            f"(elapsed {elapsed_time()})"
            + " " * 20,
            flush=True,
        )

        raise


# ---------------------------------------------------------
# Main verification
# ---------------------------------------------------------

async def main():
    print("=" * 75)
    print("END-TO-END MAP-REDUCE SUMMARIZATION VERIFICATION")
    print("=" * 75)

    pdf_path = PROJECT_ROOT / "dummy_ai_qa_test_document.pdf"

    if not pdf_path.exists():
        raise FileNotFoundError(
            f"Test document not found: {pdf_path}"
        )

    doc_id = str(uuid4())
    org_id = str(uuid4())
    proj_id = str(uuid4())

    print_info(f"Test document: {pdf_path.name}")
    print_info(f"Document ID: {doc_id}")
    print_info(f"Organization ID: {org_id}")
    print_info(f"Project ID: {proj_id}")

    # -----------------------------------------------------
    # 1. Document ingestion
    # -----------------------------------------------------

    print_stage("PHASE 1: DOCUMENT INGESTION")

    ingest_res = await run_with_progress(
        "Extracting, processing, and storing document chunks...",
        process_document_pipeline_async(
            file_path=pdf_path,
            document_id=doc_id,
            organization_id=org_id,
            project_id=proj_id,
        ),
    )

    assert ingest_res["status"] == "READY"

    chunks_stored = ingest_res["chunks_stored"]

    assert chunks_stored > 0

    print_success(
        f"Document ingestion completed. "
        f"Chunks stored: {chunks_stored}"
    )

    # -----------------------------------------------------
    # 2. Intent router
    # -----------------------------------------------------

    print_stage("PHASE 2: INTENT ROUTER VERIFICATION")

    summary_question = "Summarize this document"
    rag_question = "What is the hotel nightly limit?"

    summary_intent = route_user_intent(
        summary_question,
        doc_id,
    )

    rag_intent = route_user_intent(
        rag_question,
        doc_id,
    )

    print_info(
        f"Question: {summary_question}"
    )
    print_info(
        f"Detected intent: {summary_intent}"
    )

    assert summary_intent == "document_summary"

    print_success(
        "Full-document summary intent detected correctly."
    )

    print_info(
        f"Question: {rag_question}"
    )
    print_info(
        f"Detected intent: {rag_intent}"
    )

    assert rag_intent == "rag"

    print_success(
        "Specific question routed to RAG correctly."
    )

    # -----------------------------------------------------
    # 3. First summarization - cache miss
    # -----------------------------------------------------

    print_stage(
        "PHASE 3: FULL-DOCUMENT SUMMARIZATION"
    )

    req = SummaryRequest(
        document_id=doc_id,
        organization_id=org_id,
        project_id=proj_id,
    )

    print_info("Expected cache result: MISS")
    print_info("Expected processing: Map -> Reduce -> Final summary")
    print_info("Waiting for summary generation...")
    print_info(
        "Detailed internal progress will appear if "
        "the summarization services emit INFO logs."
    )

    first_res = await run_with_progress(
        "Generating document summary...",
        asyncio.to_thread(
            summarize_document,
            req,
        ),
    )

    assert first_res.cached is False

    assert (
        first_res.source_chunks
        == chunks_stored
    )

    assert len(first_res.summary) > 100

    print_success(
        "Summary generated successfully."
    )

    print_info(
        f"Summary length: {len(first_res.summary)} characters"
    )

    print_info(
        f"Model: {first_res.model}"
    )

    print_info(
        f"Cache status: {first_res.cached}"
    )

    print_info(
        f"Source chunks: {first_res.source_chunks}"
    )

    print("\n" + "-" * 75)
    print("GENERATED SUMMARY PREVIEW")
    print("-" * 75)

    print(
        first_res.summary[:1000],
        flush=True,
    )

    if len(first_res.summary) > 1000:
        print("\n[Preview truncated to 1000 characters]")

    print("-" * 75)

    # -----------------------------------------------------
    # 4. Second summarization - cache hit
    # -----------------------------------------------------

    print_stage(
        "PHASE 4: SUMMARY CACHE VERIFICATION"
    )

    print_info("Expected cache result: HIT")
    print_info("Expected processing: Retrieve cached summary")

    second_res = await run_with_progress(
        "Checking summary cache...",
        asyncio.to_thread(
            summarize_document,
            req,
        ),
    )

    assert second_res.cached is True

    assert (
        second_res.summary
        == first_res.summary
    )

    print_success(
        "Cached summary returned successfully."
    )

    print_info(
        f"Cache status: {second_res.cached}"
    )

    print_info(
        "Summary content matches the first generated result."
    )

    # -----------------------------------------------------
    # Final result
    # -----------------------------------------------------

    print("\n" + "=" * 75)
    print("ALL SUMMARIZATION PIPELINE TESTS PASSED")
    print("=" * 75)

    print_info(
        f"Total execution time: {elapsed_time()}"
    )


if __name__ == "__main__":
    try:
        asyncio.run(main())

    except Exception as exc:
        print("\n" + "=" * 75)
        print("SUMMARIZATION PIPELINE TEST FAILED")
        print("=" * 75)

        print(f"Error: {exc}")

        logging.exception(
            "Detailed failure traceback"
        )

        sys.exit(1)
