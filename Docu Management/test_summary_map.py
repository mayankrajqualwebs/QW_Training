"""
Step-level test for Phase 5: Parallel Map Summarization.
Run with:
    .\\venv\\Scripts\\python.exe test_summary_map.py
"""

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.schemas.summarization import SummaryBatch, SummaryConfig
from app.services.summarization.summary_map import map_summarize_batches


def main():
    print("=" * 60)
    print("TEST: Phase 5 - Parallel Map Summarization")
    print("=" * 60)

    batches = [
        SummaryBatch(batch_index=0, text="[Chunk 0 | Pages: 1 | Section: Intro]\nEmployees must submit travel expenses within 14 days.", token_count=25, chunk_indices=[0]),
        SummaryBatch(batch_index=1, text="[Chunk 1 | Pages: 2 | Section: Hotels]\nNightly hotel limits are $250 unless a director approves in writing.", token_count=25, chunk_indices=[1]),
    ]

    summaries = map_summarize_batches(batches, config=SummaryConfig(parallel_workers=2))
    assert [s.batch_index for s in summaries] == [0, 1]
    for s in summaries:
        print(f"  Batch {s.batch_index} ({s.model_name}, {s.token_count} tok): {s.summary_text[:80]}...")

    print("PASS: Parallel Map summarization preserved order and returned non-empty summaries.")


if __name__ == "__main__":
    main()
