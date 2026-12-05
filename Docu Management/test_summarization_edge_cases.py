"""
Edge-Case Verification for the Map-Reduce Document Summarization Pipeline.

Run from the Docu Management project root:

    .\\venv\\Scripts\\python.exe test_summarization_edge_cases.py

This is an integration test against the configured PostgreSQL, embedding, and
Gemini services. It creates fresh document/tenant IDs for each run.

Covered:
- Intent-router regression checks
- Empty batcher input
- Token-budget guarantees for packed batches
- End-to-end summary generation
- Cache hit behavior
- Tenant-scope rejection (when enabled below)

Important:
- This script does not delete test records from your database.
- Use a small, non-sensitive test PDF/DOCX.
- Set RUN_TENANT_NEGATIVE_TEST = True only if summarize_document()
  is expected to reject a document request under the wrong tenant.
"""

import asyncio
import logging
import sys
import time
from pathlib import Path
from uuid import uuid4

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

load_dotenv(PROJECT_ROOT / ".env")

from app.schemas.summarization import SummaryRequest, SummaryChunk, SummaryConfig
from app.services.documents.pipeline_runner import process_document_pipeline_async
from app.services.documents.chunking import count_tokens
from app.services.summarization.intent_router import route_user_intent
from app.services.summarization.summary_batcher import pack_chunks_into_batches
from app.services.summarization.summary_service import summarize_document


# Adjust this to a small test document in the project root.
TEST_DOCUMENT = PROJECT_ROOT / "dummy_ai_qa_test_document.pdf"

# Enable after confirming the service raises an authorization/not-found
# exception for a document requested with a different organization/project.
RUN_TENANT_NEGATIVE_TEST = False

# Must match the configured Map input token budget in SummaryConfig.
PROMPT_OVERHEAD_TOKENS = 250

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)-7s | %(name)s | %(message)s",
    datefmt="%H:%M:%S",
)
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("sentence_transformers").setLevel(logging.WARNING)

START = time.perf_counter()


def log(message: str) -> None:
    print(f"[+{time.perf_counter() - START:.1f}s] {message}", flush=True)


def check(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)
    log(f"PASS: {message}")


def test_intent_router() -> None:
    log("TEST: Intent router")

    cases = [
        ("Summarize this document", "document_summary"),
        ("Give me an overall summary of the entire file", "document_summary"),
        ("What is the hotel nightly limit?", "rag"),
        ("Which page mentions reimbursement?", "rag"),
    ]

    fake_document_id = str(uuid4())

    for question, expected in cases:
        actual = route_user_intent(question, fake_document_id)
        check(
            actual == expected,
            f"Router: {question!r} -> {actual!r} (expected {expected!r})",
        )


def test_empty_batcher() -> None:
    log("TEST: Empty batcher input")

    batches = pack_chunks_into_batches([])
    check(batches == [], "Empty chunk list returns an empty batch list")


def test_batch_token_budget(chunks: list[SummaryChunk]) -> None:
    log("TEST: Batcher token-budget guarantee")

    config = SummaryConfig()
    batches = pack_chunks_into_batches(
        chunks,
        config=config,
        prompt_overhead_tokens=PROMPT_OVERHEAD_TOKENS,
    )

    check(bool(batches), "Non-empty chunks produce batches")

    for batch in batches:
        actual_text_tokens = count_tokens(batch.text)
        expected_total = actual_text_tokens + PROMPT_OVERHEAD_TOKENS

        check(
            batch.token_count == expected_total,
            f"Batch {batch.batch_index} token_count matches recalculation",
        )

        check(
            batch.token_count <= config.map_batch_input_tokens,
            f"Batch {batch.batch_index} stays within configured token budget",
        )


async def test_summary_and_cache(
    document_id: str,
    organization_id: str,
    project_id: str,
    expected_chunk_count: int,
) -> None:
    log("TEST: First summary request (cache miss expected)")

    request = SummaryRequest(
        document_id=document_id,
        organization_id=organization_id,
        project_id=project_id,
    )

    first = await asyncio.to_thread(summarize_document, request)

    check(first.cached is False, "First request is a cache miss")
    check(
        first.source_chunks == expected_chunk_count,
        "Summary reports the ingested source chunk count",
    )
    check(
        isinstance(first.summary, str) and len(first.summary.strip()) > 100,
        "Generated summary is non-empty and substantial",
    )

    log(f"Summary length: {len(first.summary)} characters")
    log(f"Model: {first.model}")

    log("TEST: Second summary request (cache hit expected)")

    second = await asyncio.to_thread(summarize_document, request)

    check(second.cached is True, "Second request is a cache hit")
    check(second.summary == first.summary, "Cached summary matches generated summary")


async def test_wrong_tenant_scope(
    document_id: str,
    project_id: str,
) -> None:
    """
    Negative tenant test. Enable only after confirming the service's expected
    authorization failure behavior. A successful summary here is a security bug.
    """

    log("TEST: Wrong-tenant access must be rejected")

    wrong_tenant_request = SummaryRequest(
        document_id=document_id,
        organization_id=str(uuid4()),
        project_id=project_id,
    )

    try:
        await asyncio.to_thread(
            summarize_document,
            wrong_tenant_request,
        )
    except Exception as exc:
        log(f"PASS: Wrong-tenant request rejected ({type(exc).__name__})")
        return

    raise AssertionError(
        "SECURITY FAILURE: Summary was returned for a mismatched organization."
    )


async def main() -> None:
    print("=" * 75)
    print("SUMMARIZATION EDGE-CASE TESTS")
    print("=" * 75)

    check(TEST_DOCUMENT.exists(), f"Test document exists: {TEST_DOCUMENT.name}")

    test_intent_router()
    test_empty_batcher()

    document_id = str(uuid4())
    organization_id = str(uuid4())
    project_id = str(uuid4())

    log("TEST: Ingest fresh test document")

    ingestion = await process_document_pipeline_async(
        file_path=TEST_DOCUMENT,
        document_id=document_id,
        organization_id=organization_id,
        project_id=project_id,
    )

    check(ingestion["status"] == "READY", "Document ingestion reaches READY")
    check(ingestion["chunks_stored"] > 0, "Ingestion stores at least one chunk")

    # Construct representative chunks from the actual source chunks only if
    # your pipeline exposes them. This smoke test uses the batcher separately
    # through a minimal synthetic chunk below.
    synthetic_chunks = [
        SummaryChunk(
            chunk_index=0,
            text="A short test paragraph used to validate batch token accounting.",
            section_path=["Testing", "Batcher"],
            page_numbers=[1],
            content_types=[],
            metadata={},
        ),
        SummaryChunk(
            chunk_index=1,
            text="A second paragraph verifies that adjacent chunks are packed.",
            section_path=["Testing", "Batcher"],
            page_numbers=[1],
            content_types=[],
            metadata={},
        ),
    ]

    test_batch_token_budget(synthetic_chunks)

    await test_summary_and_cache(
        document_id=document_id,
        organization_id=organization_id,
        project_id=project_id,
        expected_chunk_count=ingestion["chunks_stored"],
    )

    if RUN_TENANT_NEGATIVE_TEST:
        await test_wrong_tenant_scope(document_id, project_id)
    else:
        log(
            "SKIP: Wrong-tenant test is disabled. Enable it after verifying "
            "the service's expected authorization exception."
        )

    print("\\n" + "=" * 75)
    print("EDGE-CASE TESTS COMPLETED")
    print("=" * 75)
    log("Review any SKIP messages: they are not counted as passing tests.")


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except Exception:
        logging.exception("Summarization edge-case test failed")
        sys.exit(1)
