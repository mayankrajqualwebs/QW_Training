"""
Test Tenant Isolation and Multi-Tenancy Scoping in Storage & Search.
Run with:
    .\\venv\\Scripts\\python.exe test_tenant_isolation.py
"""

import os
import sys
from pathlib import Path
from uuid import uuid4

PROJECT_ROOT = Path(__file__).resolve().parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from dotenv import load_dotenv
load_dotenv(PROJECT_ROOT / ".env")

from app.services.documents.schemas import (
    EmbeddedChunk,
    EmbeddedDocument,
)
from app.services.documents.storage import store_embedded_document
from app.services.documents.search import search_similar_chunks
from app.services.documents.embedding import EmbeddingConfig, load_embedding_model


def run_test():
    print("=" * 70)
    print("STEP 1 VERIFICATION: Tenant Isolation & Multi-Tenancy Scoping")
    print("=" * 70)

    org_a = str(uuid4())
    proj_a = str(uuid4())
    doc_id_a = str(uuid4())

    org_b = str(uuid4())
    proj_b = str(uuid4())
    doc_id_b = str(uuid4())

    print(f"Tenant A -> Org: {org_a}, Project: {proj_a}, Doc: {doc_id_a}")
    print(f"Tenant B -> Org: {org_b}, Project: {proj_b}, Doc: {doc_id_b}")

    # Generate real 384-d embeddings using the configured model
    config = EmbeddingConfig()
    model = load_embedding_model(config.model_name)

    text_a = "Alpha Corp financial report states Q3 net revenue reached $50 million."
    vector_a = model.encode([text_a], normalize_embeddings=True)[0].tolist()

    text_b = "Beta Inc human resources policy allows 25 days of annual paid leave."
    vector_b = model.encode([text_b], normalize_embeddings=True)[0].tolist()

    # Create Embedded Document for Tenant A
    chunk_a = EmbeddedChunk(
        chunk_id=1,
        chunk_index=0,
        text=text_a,
        document_id=doc_id_a,
        document_name="alpha_financials.pdf",
        document_type="pdf",
        organization_id=org_a,
        project_id=proj_a,
        embedding=vector_a,
        embedding_model=config.model_name,
    )
    doc_a = EmbeddedDocument(
        document_id=doc_id_a,
        document_name="alpha_financials.pdf",
        document_type="pdf",
        organization_id=org_a,
        project_id=proj_a,
        chunks=[chunk_a],
    )

    # Create Embedded Document for Tenant B
    chunk_b = EmbeddedChunk(
        chunk_id=1,
        chunk_index=0,
        text=text_b,
        document_id=doc_id_b,
        document_name="beta_hr_policy.pdf",
        document_type="pdf",
        organization_id=org_b,
        project_id=proj_b,
        embedding=vector_b,
        embedding_model=config.model_name,
    )
    doc_b = EmbeddedDocument(
        document_id=doc_id_b,
        document_name="beta_hr_policy.pdf",
        document_type="pdf",
        organization_id=org_b,
        project_id=proj_b,
        chunks=[chunk_b],
    )

    # Store both documents
    print("\n1. Storing documents for both tenants...")
    stored_a = store_embedded_document(doc_a)
    stored_b = store_embedded_document(doc_b)
    assert stored_a == 1, f"Expected 1 chunk stored for A, got {stored_a}"
    assert stored_b == 1, f"Expected 1 chunk stored for B, got {stored_b}"
    print("PASS: Stored documents successfully.")

    # Test Query 1: Search within Tenant A
    print("\n2. Searching within Tenant A with query 'revenue financial'...")
    results_a = search_similar_chunks(
        query="revenue financial report",
        top_k=5,
        organization_id=org_a,
    )
    assert len(results_a) == 1, f"Expected 1 result for Tenant A, got {len(results_a)}"
    assert results_a[0]["document_id"] == doc_id_a, "Result did not match Doc A"
    assert results_a[0]["organization_id"] == org_a, "Organization ID mismatch"
    assert results_a[0]["project_id"] == proj_a, "Project ID mismatch"
    print(f"PASS: Tenant A isolated query correctly returned: '{results_a[0]['text'][:50]}...'")

    # Test Query 2: Search within Tenant B
    print("\n3. Searching within Tenant B with query 'annual leave paid days'...")
    results_b = search_similar_chunks(
        query="annual leave paid days",
        top_k=5,
        organization_id=org_b,
    )
    assert len(results_b) == 1, f"Expected 1 result for Tenant B, got {len(results_b)}"
    assert results_b[0]["document_id"] == doc_id_b, "Result did not match Doc B"
    assert results_b[0]["organization_id"] == org_b, "Organization ID mismatch"
    print(f"PASS: Tenant B isolated query correctly returned: '{results_b[0]['text'][:50]}...'")

    # Test Query 3: Cross-tenant isolation test
    print("\n4. Verifying cross-tenant leakage prevention...")
    # Tenant A searching for Tenant B's content
    cross_results = search_similar_chunks(
        query="annual leave paid days",
        top_k=5,
        organization_id=org_a,
    )
    for r in cross_results:
        assert r["organization_id"] == org_a, f"Data leakage detected! Found chunk from {r['organization_id']}"
        assert r["document_id"] != doc_id_b, "Data leakage detected! Found Doc B in Tenant A results"
    print("PASS: Cross-tenant leakage strictly prevented (Tenant A cannot see Tenant B chunks).")

    # Test Query 4: Project-level scoping
    print("\n5. Verifying project-level filtering...")
    proj_results = search_similar_chunks(
        query="revenue financial",
        top_k=5,
        organization_id=org_a,
        project_id=proj_a,
    )
    assert len(proj_results) == 1, "Expected 1 result for Project A"

    wrong_proj_results = search_similar_chunks(
        query="revenue financial",
        top_k=5,
        organization_id=org_a,
        project_id=str(uuid4()),
    )
    assert len(wrong_proj_results) == 0, "Expected 0 results for non-matching project"
    print("PASS: Project-level filtering working as expected.")

    print("\n" + "=" * 70)
    print("ALL TENANT ISOLATION TESTS PASSED SUCCESSFULLY!")
    print("=" * 70)


if __name__ == "__main__":
    run_test()
