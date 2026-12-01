"""
Verification test for Step 5: Token-Aware & Table-Preserving Chunking.

Run with:
    .\\venv\\Scripts\\python.exe test_token_chunking.py
"""

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.services.documents.chunking import (
    ChunkingConfig,
    chunk_document,
    count_tokens,
    split_table,
    split_text_by_tokens,
)
from app.services.documents.schemas import (
    ParsedContentItem,
    ParsedDocument,
    ParsedSection,
)


def test_token_chunking():
    print("=" * 70)
    print("STEP 5 VERIFICATION: Token-Aware & Table-Preserving Chunking")
    print("=" * 70)

    # 1. Token counting
    print("\n1. Testing count_tokens()...")
    tok_count = count_tokens("Hello world, this is a token counting test.")
    assert tok_count > 0, "Expected positive token count"
    print(f"PASS: Token count = {tok_count}")

    # 2. Token-aware text splitting
    print("\n2. Testing split_text_by_tokens()...")
    long_text = " ".join(
        [f"Sentence number {i} explains corporate travel reimbursement rules." for i in range(1, 35)]
    )
    pieces = split_text_by_tokens(long_text, max_tokens=80, overlap_tokens=15)
    assert len(pieces) > 1, "Expected multiple token-bounded chunks"
    for idx, piece in enumerate(pieces):
        t = count_tokens(piece)
        print(f"  Piece {idx}: {t} tokens")
        assert t <= 80, f"Piece {idx} exceeded max_tokens (80): {t}"
    print("PASS: All paragraph pieces respect max_tokens.")

    # 3. Markdown Table-Preserving Splitting
    print("\n3. Testing Markdown table splitting with header preservation...")
    header = "| Employee ID | Department | Expense Limit | Approval Required |\n|---|---|---|---|"
    rows = [
        f"| EMP-{1000 + i} | Engineering | ${500 + i * 10} | Director |"
        for i in range(1, 16)
    ]
    md_table = header + "\n" + "\n".join(rows)

    table_chunks = split_table(md_table, max_limit=90, use_tokens=True)
    assert len(table_chunks) > 1, "Expected table to split into multiple chunks"
    for idx, tc in enumerate(table_chunks):
        lines = tc.splitlines()
        assert lines[0] == "| Employee ID | Department | Expense Limit | Approval Required |", (
            f"Chunk {idx} missing Markdown header row!"
        )
        assert lines[1] == "|---|---|---|---|", f"Chunk {idx} missing Markdown separator row!"
        t = count_tokens(tc)
        print(f"  Table Chunk {idx}: {len(lines)} lines, {t} tokens (Header preserved)")
        assert t <= 90, f"Table Chunk {idx} exceeded max_limit (90): {t}"
    print("PASS: Every Markdown table chunk preserved its header and separator.")

    # 4. End-to-End chunk_document() with token mode
    print("\n4. Testing chunk_document() in token mode...")
    doc = ParsedDocument(
        document_name="token_test.pdf",
        document_type="pdf",
        sections=[
            ParsedSection(
                section_id=1,
                title="Travel Policy",
                heading_level=1,
                content=[
                    ParsedContentItem(content_type="paragraph", text=long_text, page_number=1),
                    ParsedContentItem(content_type="table", text=md_table, page_number=2),
                ],
            )
        ],
    )
    cfg = ChunkingConfig(target_tokens=70, max_tokens=90, overlap_tokens=15, use_token_chunking=True)
    chunked = chunk_document(doc, config=cfg)

    assert chunked.metadata["chunking_mode"] == "token"
    assert chunked.metadata["largest_chunk_tokens"] <= 90, (
        f"Largest chunk exceeded 90 tokens: {chunked.metadata['largest_chunk_tokens']}"
    )
    print(
        f"PASS: Created {chunked.metadata['chunk_count']} chunks "
        f"(avg {chunked.metadata['average_chunk_tokens']} tokens, "
        f"max {chunked.metadata['largest_chunk_tokens']} tokens)."
    )

    print("\n" + "=" * 70)
    print("ALL TOKEN-AWARE & TABLE-PRESERVING CHUNKING TESTS PASSED!")
    print("=" * 70)


if __name__ == "__main__":
    test_token_chunking()
