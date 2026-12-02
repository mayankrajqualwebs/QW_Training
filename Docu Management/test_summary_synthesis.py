"""
Step-level test for Phase 7: Final Synthesis & Context Budget Validation.
Run with:
    .\\venv\\Scripts\\python.exe test_summary_synthesis.py
"""

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.schemas.summarization import ReductionResult, SummaryConfig
from app.services.summarization.summary_synthesis import synthesize_final_summary


def main():
    print("=" * 60)
    print("TEST: Phase 7 - Final Synthesis & Validation")
    print("=" * 60)

    # 1. Context budget guard
    try:
        synthesize_final_summary(
            ReductionResult(reduced_text="word " * 200, token_count=200, reduce_depth=0, rounds_executed=0),
            document_name="d.pdf",
            document_type="pdf",
            config=SummaryConfig(max_final_context_tokens=50),
        )
        assert False, "Expected ValueError for oversized final prompt"
    except ValueError as exc:
        print(f"PASS: Context budget guard triggered: {exc}")

    # 2. Valid synthesis
    res = ReductionResult(
        reduced_text="Section 1 covers expense submission within 14 days. Section 2 sets hotel limits at $250/night.",
        token_count=25,
        reduce_depth=0,
        rounds_executed=0,
    )
    summary, model = synthesize_final_summary(
        reduction_result=res,
        document_name="travel_policy.pdf",
        document_type="pdf",
        section_outline=["1. Expense Submission", "2. Hotel Limits"],
    )
    print(f"  Model: {model}")
    print(f"  Summary: {summary[:120]}...")
    assert len(summary) > 0
    print("PASS: Final Synthesis generated non-empty grounded summary.")


if __name__ == "__main__":
    main()
