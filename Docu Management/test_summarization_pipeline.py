"""
End-to-End Verification for the Map-Reduce Document Summarization Pipeline.

Run with:
    .\\venv\\Scripts\\python.exe test_summarization_pipeline.py
"""

import asyncio
import sys
from pathlib import Path
from uuid import uuid4

PROJECT_ROOT = Path(__file__).resolve().parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from dotenv import load_dotenv
load_dotenv(PROJECT_ROOT / ".env")

from app.schemas.summarization import SummaryRequest
from app.services.documents.pipeline_runner import process_document_pipeline_async
from app.services.summarization.intent_router import route_user_intent
from app.services.summarization.summary_service import summarize_document


async def main():
    print("=" * 70)
    print("PHASE 9 VERIFICATION: End-to-End Map-Reduce Summarization & Caching")
    print("=" * 70)

    pdf_path = PROJECT_ROOT / "dummy_ai_qa_test_document.pdf"
    doc_id = str(uuid4())
    org_id = str(uuid4())
    proj_id = str(uuid4())

    # 1. Ingest document with tenant scoping
    print("\n1. Ingesting document...")
    ingest_res = await process_document_pipeline_async(
        file_path=pdf_path,
        document_id=doc_id,
        organization_id=org_id,
        project_id=proj_id,
    )
    assert ingest_res["status"] == "READY"
    print(f"PASS: Ingested {ingest_res['chunks_stored']} chunks.")

    # 2. Verify Intent Router
    print("\n2. Verifying Intent Router...")
    assert route_user_intent("Summarize this document", doc_id) == "document_summary"
    assert route_user_intent("What is the hotel nightly limit?", doc_id) == "rag"
    print("PASS: Intent Router classified summary vs RAG accurately.")

    # 3. Run Full-Document Summarization (Cache Miss -> Generate & Persist)
    print("\n3. Running summarize_document() (first call, expecting cached=False)...")
    req = SummaryRequest(
        document_id=doc_id,
        organization_id=org_id,
        project_id=proj_id,
    )
    first_res = await asyncio.to_thread(summarize_document, req)
    assert first_res.cached is False
    assert first_res.source_chunks == ingest_res["chunks_stored"]
    assert len(first_res.summary) > 100
    print(f"PASS: Generated summary ({len(first_res.summary)} chars, model={first_res.model}, cached={first_res.cached})")
    print(f"Preview:\n{first_res.summary[:200]}...")

    # 4. Run Full-Document Summarization Again (Cache Hit)
    print("\n4. Running summarize_document() again (expecting cached=True)...")
    second_res = await asyncio.to_thread(summarize_document, req)
    assert second_res.cached is True
    assert second_res.summary == first_res.summary
    print(f"PASS: Returned cached summary (cached={second_res.cached}).")

    print("\n" + "=" * 70)
    print("ALL END-TO-END SUMMARIZATION TESTS PASSED SUCCESSFULLY!")
    print("=" * 70)


if __name__ == "__main__":
    asyncio.run(main())
