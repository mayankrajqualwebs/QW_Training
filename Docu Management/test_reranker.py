"""
Verification test for Step 3: Cross-Encoder Precision Reranking.

Run with:
    .\\venv\\Scripts\\python.exe test_reranker.py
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
from app.services.documents.reranking import rerank_chunks
from app.services.documents.embedding import EmbeddingConfig, load_embedding_model


def test_reranker():
    print("=" * 70)
    print("STEP 3 VERIFICATION: Cross-Encoder Precision Reranking")
    print("=" * 70)

    # -------------------------------------------------------------------------
    # 1. Direct Unit Test of rerank_chunks() with a Distractor Passage
    # -------------------------------------------------------------------------
    print("\n1. Testing direct Cross-Encoder scoring against a keyword distractor...")
    query = "What is the penalty fee for late cancellation of flight bookings?"

    distractor_chunk = {
        "chunk_id": "c1",
        "chunk_index": 0,
        "text": (
            "Flight bookings are common for business travel. Standard flights require "
            "check-in 2 hours before departure at the main airport terminal. Luggage "
            "and carry-on bags are verified at the flight gate."
        ),
        "similarity": 0.85,
    }

    true_answer_chunk = {
        "chunk_id": "c2",
        "chunk_index": 1,
        "text": (
            "If a reserved flight booking is cancelled less than 24 hours prior to departure, "
            "a mandatory penalty fee of $150 applies and the remaining fare is credited to the company account."
        ),
        "similarity": 0.70,
    }

    unrelated_chunk = {
        "chunk_id": "c3",
        "chunk_index": 2,
        "text": "Office kitchen and pantry inventory is replenished on the first Monday of every month.",
        "similarity": 0.20,
    }

    candidates = [distractor_chunk, true_answer_chunk, unrelated_chunk]
    reranked = rerank_chunks(query, candidates, top_k=3)

    print(f"Reranked results count: {len(reranked)}")
    for rank, item in enumerate(reranked, start=1):
        print(f"  Rank #{rank}: [Chunk {item['chunk_id']}] Rerank Score: {item['rerank_score']:.4f} (Raw: {item['rerank_raw_score']:.4f})")
        print(f"           Text: {item['text'][:70]}...")

    assert reranked[0]["chunk_id"] == "c2", (
        f"Expected true answer (c2) to rank #1, but got {reranked[0]['chunk_id']}"
    )
    assert reranked[0]["rerank_score"] > reranked[1]["rerank_score"], (
        "True answer score must strictly exceed distractor score"
    )
    print("PASS: Cross-Encoder successfully distinguished true answer from keyword distractor.")

    # -------------------------------------------------------------------------
    # 2. End-to-End 2-Stage Retrieval via search_similar_chunks()
    # -------------------------------------------------------------------------
    print("\n2. Testing 2-Stage Retrieval in search_similar_chunks() with database persistence...")
    doc_id = str(uuid4())
    org_id = str(uuid4())
    proj_id = str(uuid4())

    config = EmbeddingConfig()
    model = load_embedding_model(config.model_name)

    test_passages = [
        # Passage 0: Distractor sharing keywords
        (
            "International flight bookings and flight reservations require valid passport details "
            "and visa verification before airport gate clearance."
        ),
        # Passage 1: The exact policy answer
        (
            "Late cancellation of any international or domestic flight booking incurs a non-refundable "
            "penalty fee of $200 unless certified medical documentation is submitted."
        ),
        # Passage 2: Other travel guidance
        (
            "Company employees are eligible for daily per diem allowances covering meals and incidental expenses."
        ),
    ]

    vectors = model.encode(test_passages, normalize_embeddings=True)
    embedded_chunks = []
    for idx, (text, vec) in enumerate(zip(test_passages, vectors)):
        embedded_chunks.append(
            EmbeddedChunk(
                chunk_id=idx + 1,
                chunk_index=idx,
                text=text,
                document_id=doc_id,
                document_name="travel_penalty_policy.pdf",
                document_type="pdf",
                organization_id=org_id,
                project_id=proj_id,
                embedding=vec.tolist(),
                embedding_model=config.model_name,
            )
        )

    doc = EmbeddedDocument(
        document_id=doc_id,
        document_name="travel_penalty_policy.pdf",
        document_type="pdf",
        organization_id=org_id,
        project_id=proj_id,
        chunks=embedded_chunks,
    )

    store_embedded_document(doc)
    print("PASS: Document stored in database.")

    # Run search with 2-stage reranking enabled
    search_query = "penalty fee for late cancellation of flight bookings"
    print(f"\nExecuting search_similar_chunks(query='{search_query}', rerank=True)...")

    results_reranked = search_similar_chunks(
        query=search_query,
        top_k=2,
        document_id=doc_id,
        organization_id=org_id,
        rerank=True,
    )

    assert len(results_reranked) == 2, f"Expected top 2 results, got {len(results_reranked)}"
    top_hit = results_reranked[0]
    print(f"Top 1 Hit: [Chunk {top_hit['chunk_index']}] Score: {top_hit['rerank_score']:.4f}")
    print(f"  Text: {top_hit['text'][:80]}...")

    assert top_hit["chunk_index"] == 1, (
        f"Expected Chunk 1 (exact penalty policy) to rank #1, got Chunk {top_hit['chunk_index']}"
    )
    assert "penalty fee of $200" in top_hit["text"]
    assert "rerank_score" in top_hit
    assert "reranker_model" in top_hit
    print("PASS: 2-stage retrieval via search_similar_chunks() correctly identified the exact penalty passage.")

    print("\n" + "=" * 70)
    print("ALL CROSS-ENCODER RERANKING TESTS PASSED SUCCESSFULLY!")
    print("=" * 70)


if __name__ == "__main__":
    test_reranker()
