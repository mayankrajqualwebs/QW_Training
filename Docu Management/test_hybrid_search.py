"""
Verification test for Step 2: Hybrid Search (Dense Vector + BM25 Full-Text Search via RRF).

Run with:
    .\\venv\\Scripts\\python.exe test_hybrid_search.py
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


def test_hybrid_search():
    print("=" * 70)
    print("STEP 2 VERIFICATION: Hybrid Search (Dense Vector + BM25 RRF)")
    print("=" * 70)

    doc_id = str(uuid4())
    org_id = str(uuid4())
    proj_id = str(uuid4())

    config = EmbeddingConfig()
    model = load_embedding_model(config.model_name)

    # 3 distinct test chunks:
    # Chunk 0: Has an exact rare technical code / identifier
    # Chunk 1: General procedural operations
    # Chunk 2: Financial balance sheet concepts
    texts = [
        "System failure triggered on cluster node A with exact error code ERR-9941-FATAL during memory dump.",
        "Standard operating procedure requires cloud servers to be patched and rebooted every Sunday at midnight.",
        "Annual financial earnings report indicates high EBITDA margins and reduced debt leverage across all subsidiaries.",
    ]

    print("\n1. Generating embeddings and storing test chunks...")
    vectors = model.encode(texts, normalize_embeddings=True)

    chunks = []
    for idx, (text, vec) in enumerate(zip(texts, vectors)):
        chunks.append(
            EmbeddedChunk(
                chunk_id=idx + 1,
                chunk_index=idx,
                text=text,
                document_id=doc_id,
                document_name="hybrid_test_doc.pdf",
                document_type="pdf",
                organization_id=org_id,
                project_id=proj_id,
                embedding=vec.tolist(),
                embedding_model=config.model_name,
            )
        )

    doc = EmbeddedDocument(
        document_id=doc_id,
        document_name="hybrid_test_doc.pdf",
        document_type="pdf",
        organization_id=org_id,
        project_id=proj_id,
        chunks=chunks,
    )

    stored_count = store_embedded_document(doc)
    assert stored_count == 3, f"Expected 3 chunks stored, got {stored_count}"
    print(f"PASS: Stored {stored_count} chunks with full-text search_vector generated.")

    # -------------------------------------------------------------------------
    # Test 1: Exact keyword match query (ERR-9941-FATAL)
    # In pure vector search, random hashes / codes often fail or have low similarity.
    # In Hybrid Search, BM25 finds the exact token and RRF ranks it #1!
    # -------------------------------------------------------------------------
    print("\n2. Testing exact code retrieval query: 'ERR-9941-FATAL'...")
    results_hybrid = search_similar_chunks(
        query="ERR-9941-FATAL",
        top_k=3,
        document_id=doc_id,
        organization_id=org_id,
        search_mode="hybrid",
    )
    assert len(results_hybrid) > 0, "Expected at least 1 result"
    top_result = results_hybrid[0]
    print(f"Top result rank 1: [Chunk {top_result['chunk_index']}] '{top_result['text'][:60]}...'")
    print(f"  RRF Score: {top_result.get('rrf_score')}, Sparse Rank: {top_result.get('sparse_rank')}, Dense Rank: {top_result.get('dense_rank')}")
    assert top_result["chunk_index"] == 0, f"Expected Chunk 0 to rank #1, got Chunk {top_result['chunk_index']}"
    assert "ERR-9941-FATAL" in top_result["text"], "Expected exact code in result text"
    print("PASS: Exact keyword query ranked #1 via Hybrid Search RRF.")

    # -------------------------------------------------------------------------
    # Test 2: Semantic natural language query
    # -------------------------------------------------------------------------
    print("\n3. Testing conceptual semantic query: 'corporate revenue and earnings growth'...")
    results_semantic = search_similar_chunks(
        query="corporate revenue and earnings growth",
        top_k=3,
        document_id=doc_id,
        organization_id=org_id,
        search_mode="hybrid",
    )
    assert len(results_semantic) > 0
    top_semantic = results_semantic[0]
    print(f"Top result rank 1: [Chunk {top_semantic['chunk_index']}] '{top_semantic['text'][:60]}...'")
    print(f"  RRF Score: {top_semantic.get('rrf_score')}, Dense Rank: {top_semantic.get('dense_rank')}")
    assert top_semantic["chunk_index"] == 2, f"Expected Chunk 2 (earnings) to rank #1, got Chunk {top_semantic['chunk_index']}"
    print("PASS: Conceptual query ranked #1 via dense component in Hybrid Search.")

    # -------------------------------------------------------------------------
    # Test 3: Search mode selection ("vector", "text", "hybrid")
    # -------------------------------------------------------------------------
    print("\n4. Testing search_mode switch ('vector' vs 'text' vs 'hybrid')...")
    vec_results = search_similar_chunks(
        query="reboot schedule weekly",
        top_k=1,
        document_id=doc_id,
        organization_id=org_id,
        search_mode="vector",
    )
    assert len(vec_results) == 1
    assert vec_results[0]["chunk_index"] == 1
    assert "similarity" in vec_results[0]
    print(f"  'vector' mode top match similarity: {vec_results[0]['similarity']:.4f}")

    text_results = search_similar_chunks(
        query="reboot Sunday midnight",
        top_k=1,
        document_id=doc_id,
        organization_id=org_id,
        search_mode="text",
    )
    assert len(text_results) == 1
    assert text_results[0]["chunk_index"] == 1
    assert "text_rank" in text_results[0]
    print(f"  'text' mode top match text_rank: {text_results[0]['text_rank']:.4f}")

    hybrid_results = search_similar_chunks(
        query="reboot Sunday midnight",
        top_k=1,
        document_id=doc_id,
        organization_id=org_id,
        search_mode="hybrid",
    )
    assert len(hybrid_results) == 1
    assert hybrid_results[0]["chunk_index"] == 1
    assert "rrf_score" in hybrid_results[0]
    print(f"  'hybrid' mode top match RRF score: {hybrid_results[0]['rrf_score']:.6f}")
    print("PASS: Search modes verified.")

    print("\n" + "=" * 70)
    print("ALL HYBRID SEARCH VERIFICATION TESTS PASSED SUCCESSFULLY!")
    print("=" * 70)


if __name__ == "__main__":
    test_hybrid_search()
