"""
Verification test for Step 8: Asynchronous Pipeline Runner & Status Tracking.

Run with:
    .\\venv\\Scripts\\python.exe test_pipeline_runner.py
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

from app.services.documents.pipeline_runner import process_document_pipeline_async
from app.services.documents.storage import get_document_status


async def main():
    print("=" * 70)
    print("STEP 8 VERIFICATION: Async Pipeline Runner & Status Tracking")
    print("=" * 70)

    pdf_path = PROJECT_ROOT / "dummy_ai_qa_test_document.pdf"
    assert pdf_path.exists(), f"Test PDF not found: {pdf_path}"

    doc_id = str(uuid4())
    org_id = str(uuid4())
    proj_id = str(uuid4())

    print(f"\n1. Running process_document_pipeline_async() for {pdf_path.name}...")
    result = await process_document_pipeline_async(
        file_path=pdf_path,
        document_id=doc_id,
        organization_id=org_id,
        project_id=proj_id,
    )

    assert result["status"] == "READY", f"Expected READY, got {result['status']}"
    assert result["progress_pct"] == 100
    assert result["chunks_stored"] > 0
    print(f"PASS: Async pipeline finished with {result['chunks_stored']} chunks stored.")

    print("\n2. Polling get_document_status() from PostgreSQL...")
    status_record = get_document_status(doc_id)
    assert status_record is not None, "Expected status record in DB"
    assert status_record["status"] == "READY"
    assert status_record["progress_pct"] == 100
    assert status_record["error_message"] is None
    print(f"PASS: DB status record = {status_record}")

    print("\n3. Testing FAILED status tracking on missing file...")
    bad_doc_id = str(uuid4())
    try:
        await process_document_pipeline_async(
            file_path=PROJECT_ROOT / "non_existent_file.pdf",
            document_id=bad_doc_id,
            organization_id=org_id,
        )
        assert False, "Expected FileNotFoundError"
    except Exception:
        pass

    failed_record = get_document_status(bad_doc_id)
    assert failed_record is not None
    assert failed_record["status"] == "FAILED"
    assert failed_record["progress_pct"] == 0
    assert failed_record["error_message"] is not None
    print(f"PASS: Failure recorded cleanly: status={failed_record['status']}")

    print("\n" + "=" * 70)
    print("ALL STEP 8 ASYNC PIPELINE & STATUS TRACKING TESTS PASSED!")
    print("=" * 70)


if __name__ == "__main__":
    asyncio.run(main())
