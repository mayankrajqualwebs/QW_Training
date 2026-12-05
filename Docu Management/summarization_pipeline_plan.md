# Intent Router & Recursive Map-Reduce Document Summarization Plan

## 1. Objective

Add a dedicated document summarization pipeline to the existing Docu Management AI system.

The new pipeline will run only when the user requests a global document summary.

- Normal questions continue using the existing RAG pipeline.
- Section-specific summaries use RAG or filtered section retrieval.
- Full-document summaries use Recursive Map-Reduce.
- Generated summaries are persisted in PostgreSQL and reused when valid.

The implementation must reuse the existing tenant-scoped chunk storage, token-counting utilities, Gemini client, and model fallback logic.

---

## 2. Architecture Overview

```mermaid
flowchart TD
    Q["User Question + active document_id"]
    Q --> R["Phase 1: Semantic Intent Classifier"]

    R -- "Normal Q&A / Specific Question" --> RAG["Existing RAG Pipeline"]
    R -- "Section Summary" --> SRAG["RAG / Filtered Section Summary"]

    R -- "Global Document Summary" --> CACHE["Phase 2: Check Summary Cache"]

    CACHE -- "Valid Cache" --> RETURN["Return Cached Summary"]
    CACHE -- "Cache Miss" --> FETCH["Phase 3: Fetch All Tenant-Scoped Chunks"]

    FETCH --> PACK["Phase 4: Token-Aware Batch Packing"]
    PACK --> MAP["Phase 5: Parallel Map Summarization"]

    MAP --> REDUCE{"Phase 6: Combined Summaries Fit?"}

    RED -- "No" --> REPACK["Re-pack Intermediate Summaries"]
    REPACK --> MAP

    RED -- "Yes" --> FINAL["Phase 7: Final Grounded Summary"]

    FINAL --> VALIDATE["Phase 8: Validate Context and Output"]
    VALIDATE --> SAVE["Phase 9: Persist Summary in PostgreSQL"]
    SAVE --> RETURN
```

---

## Phase 1: Semantic Intent Classification

**New File:** `app/services/documents/intent_router.py`

**Function:**

```python
route_user_intent(
    question: str,
    document_id: str | None = None
) -> IntentResult
```

### Behavior

- Receives the user question and active `document_id`.
- Does not query the database.
- Does not call Gemini or another LLM.
- Uses Sentence Transformer embeddings and cosine similarity.
- Reuses the existing embedding model where appropriate.

### Initial Intent Categories

```text
rag
section_summary
document_summary
```

### Classification Method

Create multiple representative descriptions for each intent.

Examples:

**document_summary**
- Summarize the entire document.
- Give me a complete overview of this file.
- Provide the main points of the whole PDF.
- Condense this entire document.

**section_summary**
- Summarize Chapter 4.
- Give me an overview of the pricing section.
- Summarize the OCR topic.

**rag**
- What is OCR?
- Explain the pricing table.
- What are the findings in Chapter 4?

Generate embeddings for these descriptions once and cache them in memory.

For each incoming question:

1. Generate its embedding.
2. Compare it with the intent-description embeddings.
3. Calculate the maximum similarity score for each intent.
4. Select the best intent.
5. Apply confidence and score-margin checks.

### Routing Safety

- If `document_id` is missing, do not trigger full-document summarization.
- If the question refers to a specific chapter, topic, page range, section, or table, avoid the global-summary route.
- If confidence is low or the top two intent scores are too close, default to RAG.
- Do not rely on keyword matching alone.

This approach supports indirect questions without an LLM call.

---

## Phase 2: Summary Cache Lookup

**New File:** `app/services/documents/summary_repository.py`

**Function:**

```python
get_cached_summary(
    document_id: str,
    organization_id: str,
    project_id: str
)
```

### Behavior

Before generating a summary:

1. Verify document access.
2. Check the PostgreSQL summary cache.
3. Confirm the cached summary matches the current document version.
4. Confirm the model and prompt configuration are compatible.
5. Return the cached summary if valid.

If no valid summary exists, continue to the summarization pipeline.

---

## Phase 3: Fetch All Document Chunks

**File:** `app/services/documents/storage.py` or a dedicated summary repository.

**Function:**

```python
fetch_document_chunks(
    document_id: str,
    organization_id: str,
    project_id: str
) -> list[dict]
```

### Behavior

- Query `document_chunks`, joined with `documents` where necessary.
- Filter strictly by `organization_id`.
- Filter strictly by `project_id`.
- Filter strictly by `document_id`.
- Order by `chunk_index ASC`.
- Preserve section, page, and provenance metadata.

This phase must enforce tenant isolation because it loads all chunks rather than using semantic retrieval.

If the document contains no chunks, return a controlled error.

---

## Phase 4: Token-Aware Batch Packing

**New File:** `app/services/documents/summary_batcher.py`

**Function:**

```python
pack_chunks_into_batches(
    chunks: list[dict],
    max_batch_tokens: int = 10000
) -> list[str]
```

### Behavior

- Reuse `count_tokens()` from the existing chunking utilities.
- Account for prompt instructions and metadata.
- Format chunks with lightweight metadata:

```text
[Chunk 12 | Pages: 5-6 | Section: Introduction]
Chunk text...
```

- Accumulate chunks in document order.
- Start a new batch before exceeding the token budget.
- Safely split a single oversized chunk using the existing token-aware splitting utility.

### Initial Configuration

```text
max_batch_tokens = 10000
```

The budget applies to the complete Gemini input request, not only raw chunk text.

---

## Phase 5: Map — Bounded Parallel Summarization

**New File:** `app/services/documents/summary_map.py`

**Function:**

```python
summarize_batch(
    batch_text: str,
    batch_index: int
) -> str
```

### Behavior

- Reuse the existing Gemini client.
- Reuse the existing model fallback mechanism.
- Summarize each batch independently.
- Preserve important facts, findings, definitions, and technical details.
- Remain strictly grounded in the provided batch.
- Preserve section/page references where useful.

### Initial Configuration

```text
max_workers = 8
target_summary_chars = 1200
retry_attempts = 3
```

Use bounded concurrency rather than launching every batch simultaneously.

The implementation should support:

- Retry with exponential backoff and jitter.
- HTTP 429 and 503 handling.
- Per-request timeout.
- Controlled failure after retries.
- Logging of batch index and processing time.
- Preserving batch order in the final collection.

Concurrency is configurable and must be tuned using actual Gemini rate limits and measured performance.

---

## Phase 6: Recursive Reduce

**File:** `app/services/documents/summary_reduce.py`

**Function:**

```python
reduce_summaries(
    summaries: list[str],
    max_reduce_tokens: int = 10000,
    max_depth: int = 5
) -> str
```

### Behavior

1. Count the combined intermediate-summary tokens.
2. Check whether they fit within the final synthesis budget.
3. If they fit, proceed to final synthesis.
4. Otherwise, pack summaries into token-aware batches.
5. Summarize each batch.
6. Repeat until the summaries fit.

### Safety Guards

- `max_depth` prevents infinite recursion.
- `max_reduce_tokens` limits reduction input.
- A progress check verifies that token count decreases.
- The final synthesis input must always fit the configured context budget.

### Failure Handling

If reduction reaches `max_depth` or stops making progress:

- Do not pass oversized summaries to Gemini.
- Do not blindly truncate or randomly sample summaries.
- Attempt a bounded reduction strategy if possible.
- Otherwise, return a controlled processing error.

The system must never silently discard important document sections.

---

## Phase 7: Final Grounded Summary

**File:** `app/services/documents/summarization.py`

**Function:**

```python
generate_final_summary(
    reduced_summaries: list[str],
    document_metadata: dict
) -> str
```

### Behavior

Generate the final summary using:

- Reduced intermediate summaries.
- Document name and type.
- Relevant section structure.
- Instructions for comprehensive document coverage.

### Output Requirements

- Preserve the main topics and findings.
- Maintain important technical terminology.
- Avoid unsupported claims.
- Avoid unnecessary repetition.
- Respect the configured output-token limit.

Initial configuration:

```text
max_output_tokens = 1500
```

---

## Phase 8: Context and Output Validation

Before returning the final summary:

- Validate that the final prompt fits the context budget.
- Validate that the generated output is non-empty.
- Confirm that the response belongs to the requested document.
- Record the number of chunks and batches processed.
- Record the reduction depth and model used.

If validation fails, return a controlled error rather than an incomplete or unsafe response.

---

## Phase 9: PostgreSQL Persistence and Cache Invalidation

**Recommended Design:** Add a dedicated `document_summaries` table.

### Proposed Fields

```text
id
organization_id
project_id
document_id
summary_type
summary_text
model_name
document_version
content_hash
prompt_version
status
created_at
updated_at
```

### Cache Uniqueness

Use a suitable uniqueness constraint based on:

```text
organization_id
project_id
document_id
document_version
summary_type
model_name
prompt_version
```

### Cache Invalidation

A cached summary becomes invalid when:

- Document content changes.
- A new document version is uploaded.
- Reprocessing changes the chunk content.
- The summarization prompt version changes.
- The selected model changes, if model-specific caching is enabled.

Use the actual document version or content hash rather than the filename.

### Persistence Flow

```text
Cache Miss
    ↓
Generate Summary
    ↓
Validate Summary
    ↓
Save to PostgreSQL
    ↓
Return Summary
```

For simultaneous requests, use a database-backed processing status or locking strategy to avoid duplicate expensive generation where practical.

---

## Phase 10: API Integration

**File:** `app/api/routers/pipeline_debug.py`

Integrate the router into the existing:

```text
POST /debug/pipeline/ask
```

### Routing Logic

```python
result = intent_classifier.classify(user_question)

if result.intent == "document_summary":
    return await summarize_document(
        document_id=document_id,
        organization_id=organization_id,
        project_id=project_id,
    )

elif result.intent == "section_summary":
    return await existing_rag_pipeline(user_question)

else:
    return await existing_rag_pipeline(user_question)
```

The exact request and response schemas should follow the current API implementation.

The existing RAG behavior must remain unchanged.

---

## Phase 11: Testing

### Intent Router

- Normal question → RAG.
- Global summary → Map-Reduce.
- Chapter-specific summary → RAG or section handling.
- Indirect global summary → Map-Reduce.
- Ambiguous question → RAG.

### Summarization

- Small document.
- 50-page document.
- 200-page document.
- Empty document.
- Oversized chunk.
- Gemini 429/503.
- Permanent Gemini failure.
- Maximum reduce depth.
- Reduction progress failure.

### Persistence

- First request generates and saves summary.
- Second request returns cached summary.
- Updated document invalidates old summary.
- Changed prompt version invalidates incompatible cache.
- Simultaneous requests do not unnecessarily duplicate generation.

### Security

- Cross-organization document access is denied.
- Cross-project document access is denied.
- Summary cache respects tenant boundaries.

### Performance Metrics

Track:

- Total processing time.
- Number of map batches.
- Number of reduce levels.
- Input/output tokens.
- Retry count.
- Cache hit rate.
- Gemini failure rate.

---

## Final Implementation Order

1. Inspect existing Gemini client, storage interfaces, and token utilities.
2. Implement semantic intent classification.
3. Implement tenant-scoped chunk retrieval.
4. Implement token-aware batch packing.
5. Implement bounded parallel Map summarization.
6. Implement recursive Reduce with safety guards.
7. Implement final synthesis and validation.
8. Add PostgreSQL summary persistence and cache invalidation.
9. Integrate into the existing AI question endpoint.
10. Run unit, integration, security, and large-document tests.

## Definition of Completion

The feature is complete when:

- Existing RAG questions work unchanged.
- Global summaries process all document chunks.
- Large documents are handled without context overflow.
- Recursive reduction never sends oversized prompts.
- Tenant isolation is enforced.
- Valid summaries are cached and reused.
- Updated documents do not return stale summaries.
- Failures are handled safely and visibly.

**Recommended approach:** Implement each phase independently and test it before integration. This minimizes risk to the existing RAG pipeline while adding reliable full-document summarization.
