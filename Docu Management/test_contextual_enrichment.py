"""
Verification test for Step 4: Contextual Chunk Enrichment (Breadcrumb Hierarchy Prefixing).

Run with:
    .\\venv\\Scripts\\python.exe test_contextual_enrichment.py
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
    ChunkedDocument,
    DocumentChunk,
)
from app.services.documents.enrichment import (
    enrich_document_metadata,
    build_contextual_text,
)
from app.services.documents.embedding import embed_enriched_document
from app.services.documents.storage import store_embedded_document
from app.services.documents.search import search_similar_chunks


def test_contextual_enrichment():
    print("=" * 70)
    print("STEP 4 VERIFICATION: Contextual Chunk Enrichment")
    print("=" * 70)

    # -------------------------------------------------------------------------
    # 1. Unit Test: build_contextual_text formatting
    # -------------------------------------------------------------------------
    print("\n1. Testing breadcrumb hierarchy construction...")
    prefix_sample = build_contextual_text(
        document_name="employee_benefits_guide.pdf",
        section_path=["Section 3: Healthcare", "Dental & Vision Coverage", "Deductibles"],
        text="The annual family out-of-pocket maximum is capped at $1,500.",
    )
    expected_header = "[Document: Employee Benefits Guide | Section: Section 3: Healthcare > Dental & Vision Coverage > Deductibles]\n"
    assert prefix_sample.startswith(expected_header), f"Unexpected prefix output:\n{prefix_sample}"
    assert prefix_sample.endswith("The annual family out-of-pocket maximum is capped at $1,500.")
    print("PASS: Contextual breadcrumbs accurately constructed.")
    print(f"Sample output preview:\n{prefix_sample}")

    # -------------------------------------------------------------------------
    # 2. Ambiguity Disambiguation Retrieval Test
    # Two chunks with identical amounts and sentence structures, but different parent sections.
    # -------------------------------------------------------------------------
    print("\n2. Testing contextual retrieval with ambiguous standalone passages...")
    doc_id = str(uuid4())
    org_id = str(uuid4())

    raw_chunk_lodging = DocumentChunk(
        chunk_id=1,
        chunk_index=0,
        # Notice: The word "hotel" or "lodging" is absent from this text!
        text="The reimbursement cap is strictly $350 per night and requires an itemized folio bill.",
        section_path=["Travel Policy", "Lodging & Accommodations", "Nightly Limits"],
    )

    raw_chunk_it = DocumentChunk(
        chunk_id=2,
        chunk_index=1,
        # Identical structure, but belonging to IT hardware
        text="The reimbursement cap is strictly $350 per purchase and requires manager approval.",
        section_path=["Information Technology", "Hardware Procurement", "Peripheral Limits"],
    )

    chunked_doc = ChunkedDocument(
        document_name="global_corporate_policy.pdf",
        document_type="pdf",
        chunks=[raw_chunk_lodging, raw_chunk_it],
    )

    # Stage 6: Enrichment
    enriched_doc = enrich_document_metadata(
        chunked_document=chunked_doc,
        document_id=doc_id,
        organization_id=org_id,
    )

    assert enriched_doc.chunks[0].contextual_text is not None
    assert "Lodging & Accommodations" in enriched_doc.chunks[0].contextual_text
    assert enriched_doc.chunks[0].text == raw_chunk_lodging.text  # Pristine clean text preserved

    # Stage 7: Embedding (encodes the enriched contextual text)
    print("\n3. Generating embeddings from contextual text...")
    embedded_doc = embed_enriched_document(enriched_doc)
    assert embedded_doc.chunks[0].contextual_text is not None

    # Stage 8: Storage
    print("\n4. Persisting chunks and full-text search_vector in database...")
    stored_count = store_embedded_document(embedded_doc)
    assert stored_count == 2
    print("PASS: Chunks stored with contextual text.")

    # -------------------------------------------------------------------------
    # Search Query: "hotel room nightly spending limit"
    # Even though the word "hotel" was NOT in raw chunk text, the contextual
    # breadcrumb ("Lodging & Accommodations") should enable finding Chunk 0 as #1!
    # -------------------------------------------------------------------------
    print("\n5. Searching for 'hotel room nightly spending limit'...")
    search_results = search_similar_chunks(
        query="hotel room nightly spending limit",
        top_k=2,
        document_id=doc_id,
        organization_id=org_id,
    )

    assert len(search_results) == 2, f"Expected 2 results, got {len(search_results)}"
    top_chunk = search_results[0]
    print(f"Top 1 Hit: [Chunk {top_chunk['chunk_index']}] Score: {top_chunk['similarity']:.4f}")
    print(f"  Pristine Text: {top_chunk['text']}")
    print(f"  Contextual Text: {top_chunk.get('contextual_text', '')[:90]}...")

    assert top_chunk["chunk_index"] == 0, (
        f"Expected Chunk 0 (Lodging) to rank #1, but got Chunk {top_chunk['chunk_index']}"
    )
    assert "folio bill" in top_chunk["text"]
    assert top_chunk.get("contextual_text") is not None
    print("PASS: Contextual Chunk Enrichment successfully resolved ambiguous passage to Lodging section.")

    print("\n" + "=" * 70)
    print("ALL CONTEXTUAL CHUNK ENRICHMENT TESTS PASSED SUCCESSFULLY!")
    print("=" * 70)


if __name__ == "__main__":
    test_contextual_enrichment()
