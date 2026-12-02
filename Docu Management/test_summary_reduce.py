"""
Step-level test for Phase 6: Recursive Reduce.
Run with:
    .\\venv\\Scripts\\python.exe test_summary_reduce.py
"""

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.schemas.summarization import IntermediateMapSummary, SummaryConfig
from app.services.summarization.summary_reduce import reduce_summaries


def main():
    print("=" * 60)
    print("TEST: Phase 6 - Recursive Reduce")
    print("=" * 60)

    long_items = [
        IntermediateMapSummary(
            batch_index=i,
            summary_text=(f"Policy detail sentence number {i}. ") * 12,
            token_count=100,
            model_name="gemini-2.5-flash",
        )
        for i in range(4)
    ]

    res = reduce_summaries(
        long_items,
        config=SummaryConfig(max_final_context_tokens=300, max_reduce_input_tokens=600, parallel_workers=2),
        final_prompt_overhead_tokens=50,
    )
    print(f"  Reduced in {res.rounds_executed} round(s), depth={res.reduce_depth}, final_tokens={res.token_count}")
    assert res.rounds_executed >= 1 and res.token_count <= 250
    print("PASS: Recursive Reduce compressed summaries within final budget.")


if __name__ == "__main__":
    main()
