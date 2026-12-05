"""
Verification test for Step 7: Lost-in-the-Middle Context Reordering & Streaming Generation.

Run with:
    .\\venv\\Scripts\\python.exe test_context_and_streaming.py
"""

import sys
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.services.documents.context_builder import (
    build_rag_context,
    reorder_lost_in_middle,
)
from app.services.documents.answer_generation import generate_grounded_answer_stream


def test_context_and_streaming():
    print("=" * 70)
    print("STEP 7 VERIFICATION: Lost-in-the-Middle & Streaming Generation")
    print("=" * 70)

    # 1. Test Lost-in-the-Middle U-shaped reordering
    print("\n1. Testing reorder_lost_in_middle()...")
    mock_results = [
        {"chunk_index": 0, "text": "Rank 1 (Highest)", "similarity": 0.99},
        {"chunk_index": 1, "text": "Rank 2 (Second)", "similarity": 0.90},
        {"chunk_index": 2, "text": "Rank 3 (Third)", "similarity": 0.80},
        {"chunk_index": 3, "text": "Rank 4 (Fourth)", "similarity": 0.70},
        {"chunk_index": 4, "text": "Rank 5 (Lowest)", "similarity": 0.60},
    ]
    reordered = reorder_lost_in_middle(mock_results)
    indices = [r["chunk_index"] for r in reordered]
    print(f"  Original order:  [0, 1, 2, 3, 4]")
    print(f"  Reordered order: {indices}")
    assert indices == [0, 2, 4, 3, 1], f"Unexpected order: {indices}"
    print("PASS: Highest-relevance chunks placed at start (0) and end (1).")

    # 2. Test build_rag_context with reordering
    print("\n2. Testing build_rag_context(reorder_for_attention=True)...")
    rag_ctx = build_rag_context(mock_results, max_context_chars=12000, reorder_for_attention=True)
    assert rag_ctx["used_chunks"] == 5
    assert rag_ctx["sources"][0]["chunk_index"] == 0
    assert rag_ctx["sources"][-1]["chunk_index"] == 1
    print("PASS: Context built with U-shaped attention ordering.")

    # 3. Test Streaming Generation
    print("\n3. Testing generate_grounded_answer_stream()...")
    sample_ctx = {
        "context": (
            "[S1] Document: travel_policy.pdf | Chunk: 0 | Pages: [1]\n"
            "Employees may book economy class flights for domestic trips under 6 hours.\n\n"
            "[S2] Document: travel_policy.pdf | Chunk: 1 | Pages: [2]\n"
            "Department director approval is required for any hotel exceeding $250/night."
        ),
        "sources": [
            {"source_id": "S1", "document_name": "travel_policy.pdf", "chunk_index": 0, "page_numbers": [1]},
            {"source_id": "S2", "document_name": "travel_policy.pdf", "chunk_index": 1, "page_numbers": [2]},
        ],
    }

    start = time.perf_counter()
    first_token_time = None
    chunks_received = []

    for piece in generate_grounded_answer_stream(
        question="What is the hotel nightly limit and who approves exceptions?",
        rag_context=sample_ctx,
    ):
        if first_token_time is None:
            first_token_time = time.perf_counter() - start
        chunks_received.append(piece)

    total_time = time.perf_counter() - start
    full_answer = "".join(chunks_received).strip()

    print(f"  Chunks streamed: {len(chunks_received)}")
    print(f"  Time to first token: {first_token_time:.2f}s | Total: {total_time:.2f}s")
    print(f"  Answer preview: {full_answer[:120]}...")
    assert len(chunks_received) >= 1, "Expected at least 1 streamed chunk"
    assert len(full_answer) > 0, "Expected non-empty streamed answer"
    print("PASS: Streaming generation verified.")

    print("\n" + "=" * 70)
    print("ALL STEP 7 TESTS PASSED SUCCESSFULLY!")
    print("=" * 70)


if __name__ == "__main__":
    test_context_and_streaming()
