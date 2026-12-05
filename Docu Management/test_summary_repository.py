"""
Step-level test for Phase 3 & 8: Summary Repository & PostgreSQL Caching.
Run with:
    .\\venv\\Scripts\\python.exe test_summary_repository.py
"""

import sys
from pathlib import Path
from uuid import uuid4

PROJECT_ROOT = Path(__file__).resolve().parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from dotenv import load_dotenv
load_dotenv(PROJECT_ROOT / ".env")

from app.repositories.summary_repository import (
    compute_chunks_content_hash,
    get_cached_summary,
    save_summary_cache,
)
from app.schemas.summarization import SummaryChunk


def main():
    print("=" * 60)
    print("TEST: Phase 3 & 8 - Summary Repository & Cache")
    print("=" * 60)

    chunks = [
        SummaryChunk(chunk_index=0, text="Chunk zero text."),
        SummaryChunk(chunk_index=1, text="Chunk one text."),
    ]
    h1 = compute_chunks_content_hash(chunks)
    h2 = compute_chunks_content_hash([SummaryChunk(chunk_index=0, text="Modified.")])
    assert h1 != h2
    print(f"PASS: Content hash computed ({h1[:12]}...)")

    org, proj, doc = str(uuid4()), str(uuid4()), str(uuid4())
    save_summary_cache(org, proj, doc, "1", "full_document", "Cached summary text", "gemini-2.5-flash", "1.0.0", h1)

    hit = get_cached_summary(org, proj, doc, "1", "full_document", "gemini-2.5-flash", "1.0.0", h1)
    assert hit is not None and hit.summary_text == "Cached summary text"
    print("PASS: Cache hit verified.")

    miss = get_cached_summary(org, proj, doc, "1", "full_document", "gemini-2.5-flash", "1.0.0", h2)
    assert miss is None
    print("PASS: Cache invalidation on content_hash change verified.")


if __name__ == "__main__":
    main()
