"""
Step-level test for Phase 4: Token-Aware Summary Batcher.
Run with:
    .\\venv\\Scripts\\python.exe test_summary_batcher.py
"""

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.schemas.summarization import SummaryChunk, SummaryConfig
from app.services.summarization.summary_batcher import pack_chunks_into_batches


def main():
    print("=" * 60)
    print("TEST: Phase 4 - Token-Aware Batch Packer")
    print("=" * 60)

    cfg = SummaryConfig(map_batch_input_tokens=400)
    chunks = [
        SummaryChunk(
            chunk_index=i,
            text="Corporate travel policy requires advance approval for international flights. " * 6,
            section_path=["Travel Policy", f"Section {i}"],
            page_numbers=[i + 1],
        )
        for i in range(6)
    ]

    batches = pack_chunks_into_batches(chunks, config=cfg, prompt_overhead_tokens=50)
    assert len(batches) >= 2
    for b in batches:
        print(f"  Batch {b.batch_index}: {b.token_count} tokens, chunks={b.chunk_indices}")
        assert b.token_count <= 400

    print("PASS: All batches fit within token budget.")


if __name__ == "__main__":
    main()
