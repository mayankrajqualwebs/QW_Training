# Document Preprocessing & RAG Pipeline Improvement Plan

This document details the progressive 8-step roadmap to enhance the document preprocessing and RAG pipeline located at `app/services/documents`.

---

## Architecture Overview

```mermaid
flowchart TD
    subgraph Ingestion ["Ingestion & Extraction"]
        A["Raw Document (PDF/DOCX)"] --> B["Layout-Aware Parser / PyMuPDF4LLM"]
        B --> C["Parallel OCR (Preprocessed Tesseract)"]
    end

    subgraph Structuring ["Cleaning & Chunking"]
        C --> D["Cleaned & Structured Sections"]
        D --> E["Token-Aware Chunking & Table Preservation"]
        E --> F["Contextual Enrichment (Breadcrumbs & Hierarchy)"]
    end

    subgraph Storage ["Multi-Tenant Storage"]
        F --> G["Dense Vector Embedding (384/1024d)"]
        F --> H["Sparse tsvector (BM25 Full-Text)"]
        G --> I[("PostgreSQL + pgvector (Scoped by org_id, project_id)")]
        H --> I
    end

    subgraph Retrieval ["Hybrid Retrieval & Reranking"]
        Q["User Query"] --> J["Hybrid Retrieval (RRF Fusion)"]
        I --> J
        J --> K["Top 25 Candidates"]
        K --> L["Cross-Encoder Reranker (Top 5)"]
    end

    subgraph Generation ["Context & Generation"]
        L --> M["Lost-in-the-Middle Context Reordering"]
        M --> N["Streaming Grounded Generation (Gemini)"]
    end
```

---

## Roadmap Phases

### Step 1: Multi-Tenant Scoping & Storage Security
- **Goal:** Ensure all stored document chunks and vector search queries are strictly partitioned by `organization_id` and `project_id`. Prevent cross-tenant data leakage.
- **Affected Files:**
  - `app/services/documents/schemas.py`: Add `organization_id` and `project_id` to `EnrichedDocument`, `EmbeddedDocument`, and chunk models.
  - `app/services/documents/enrichment.py`: Accept and pass through tenant IDs.
  - `app/services/documents/storage.py`: Add `organization_id UUID` and `project_id UUID` columns, composite indexes, and write operations.
  - `app/services/documents/search.py`: Enforce mandatory `organization_id` filter and optional `project_id` filter.
- **Verification:** Assert querying across tenant boundaries returns zero matches.

---

### Step 2: Hybrid Search (Dense Vector + BM25 Full-Text)
- **Goal:** Overcome pure semantic vector search failure on exact codes, SKUs, invoice numbers, and acronyms.
- **Affected Files:**
  - `app/services/documents/storage.py`: Add `search_vector tsvector` column and GIN index. Populate using `to_tsvector('english', ...)`.
  - `app/services/documents/search.py`: Implement Reciprocal Rank Fusion (RRF):
    $$\text{RRF Score} = \frac{1}{60 + \text{rank}_{\text{dense}}} + \frac{1}{60 + \text{rank}_{\text{sparse}}}$$
- **Verification:** Verify that searching for exact strings (e.g., `#INV-2024-99`) retrieves the target chunk even with low semantic similarity.

---

### Step 3: Cross-Encoder Reranking
- **Goal:** Implement a 2-stage retrieval pipeline. Retrieve 25–30 candidates via Hybrid Search, then score each `(query, passage)` pair with a cross-encoder to select the true top 5.
- **Affected Files:**
  - `app/services/documents/reranking.py` *(new)*: CrossEncoder model loading (`BAAI/bge-reranker-base` or `ms-marco-MiniLM-L-6-v2`) and scoring.
  - `app/services/documents/search.py`: Option to run reranker on search candidates.
- **Verification:** Test against distractor chunks sharing keywords but differing in semantics.

---

### Step 4: Contextual Chunk Enrichment
- **Goal:** Anchor standalone sentences and subsections to their document context before embedding.
- **Affected Files:**
  - `app/services/documents/enrichment.py`: Construct `contextual_text = "[Document: {name} | Section: {breadcrumbs}]\n{text}"`.
  - `app/services/documents/embedding.py`: Embed the contextual representation while preserving raw text for display.
- **Verification:** Compare cosine similarity on ambiguous sentences before and after enrichment.

---

### Step 5: Token-Aware & Table-Preserving Chunking
- **Goal:** Replace naive character slicing (`target_chars=1200`) with tokenizer-aware sizing, and prevent tables from being split mid-row without repeating column headers.
- **Affected Files:**
  - `app/services/documents/chunking.py`: Integrate HuggingFace / tiktoken token counter; implement markdown table row chunker with header repetition.
- **Verification:** Chunk a multi-page table and confirm subsequent chunks include column definitions.

---

### Step 6: Layout-Aware Parsing & Parallel OCR
- **Goal:** Preserve PDF/DOCX table structure as Markdown and accelerate OCR throughput.
- **Affected Files:**
  - `app/services/documents/extraction.py`: Introduce `pymupdf4llm` or structured layout parsing.
  - `app/services/documents/ocr.py`: Parallelize page OCR with `ThreadPoolExecutor` / `ProcessPoolExecutor` and add OpenCV image binarization.
- **Verification:** Process multi-page scanned PDF and verify multi-core speedup and table markdown formatting.

---

### Step 7: Context Window Optimization & Streaming Generation
- **Goal:** Avoid LLM "Lost-in-the-Middle" attention drops and deliver low time-to-first-token (TTFT).
- **Affected Files:**
  - `app/services/documents/context_builder.py`: Implement U-shaped chunk ordering (top-scoring at start and end).
  - `app/services/documents/answer_generation.py`: Implement `generate_grounded_answer_stream()` yielding tokens via Gemini streaming.
- **Verification:** Benchmark TTFT (<500ms) and verify source attribution accuracy.

---

### Step 8: Asynchronous Pipeline Runner & Status Tracking
- **Goal:** Decouple document ingestion from synchronous HTTP requests; track stage-by-stage progress in the database.
- **Affected Files:**
  - `app/services/documents/pipeline_runner.py` *(new)*: Async pipeline orchestrator with stages: `PENDING` $\to$ `PARSING` $\to$ `CHUNKING` $\to$ `EMBEDDING` $\to$ `READY`.
- **Verification:** Test background task dispatch and status polling via API endpoints.
