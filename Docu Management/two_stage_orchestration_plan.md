# Two-Stage AI Assistant Orchestration Plan

This plan upgrades the AI Assistant into a **two-stage decision architecture** that reuses your existing embedding/hybrid search, Cross-Encoder reranker, grounded RAG generator, and cached Map-Reduce summarization pipeline without duplicating vector searches or model calls.

---

## Architecture Overview

```mermaid
flowchart TD
    Q["User Question + active document_id"] --> S1["Stage 1: Intent Router (Phrase + Retrieval Confidence + Gemini Fallback)"]
    S1 -- "document_summary" --> MR["Map-Reduce Summary Service (Cached)"]
    S1 -- "rag (retains retrieved chunks)" --> S2["Stage 2: Context Sufficiency Evaluator (LLM JSON)"]

    S2 -- "answer" --> RAG["Grounded RAG Generation / SSE Stream"]
    S2 -- "broader_retrieval (max 1 retry)" --> BR["Expanded Search + Rerank"] --> S2B["Final Sufficiency Check"]
    S2B -- "answer" --> RAG
    S2B -- "document_summary" --> MR
    S2B -- "insufficient_evidence" --> INS["Grounded Limitation Response"]

    S2 -- "document_summary" --> MR
    S2 -- "insufficient_evidence" --> INS

    MR --> QA["Question-Aware Final Answer Synthesis (using Map-Reduce summary)"]
    QA --> OUT["Final Chat Response + Citations"]
    RAG --> OUT
    INS --> OUT
```

---

## Phase-by-Phase Implementation Plan

### Phase 1 — Upgrade Intent-Routing Service (`app/services/summarization/intent_router.py`)
**Goal:** Classify `"rag"` vs `"document_summary"` before expensive generation, while retaining any vector search results for Phase 2.

1. **Inputs:** `question`, `document_id`, `organization_id`, `project_id`, `top_k`.
2. **Processing Steps:**
   - **Fast Global-Phrase Check:** If the query unambiguously requests a full-document summary (e.g., `"Summarize this entire document"`, `"Help me understand everything in this file"`), return `intent="document_summary"`, `decision_source="phrase_match"`, `confidence=0.95` immediately.
   - **Existing Retrieval Probe:** Otherwise, call existing `search_similar_chunks()` (reusing `all-MiniLM-L6-v2`, pgvector + BM25, tenant scoping, and Cross-Encoder reranking).
   - **Confidence Evaluation:** Inspect top rerank/similarity scores and score spread across chunks:
     - High-confidence specific match $\to$ `intent="rag"`, `decision_source="embedding_retrieval"`.
   - **Lightweight Gemini Fallback:** Only when intent remains uncertain (ambiguous broad phrasing vs low-certainty match), call Gemini with a tiny structured prompt returning `{"intent": "rag" | "document_summary", "confidence": float}`.
3. **Return Object (`IntentRoutingResult`):**
   - `intent`, `decision_source`, `confidence`, and `initial_chunks` (retained so Phase 2 never re-embeds or re-searches the same query).

---

### Phase 2 — Retain & Reuse RAG Retrieval Results
**Goal:** Eliminate duplicate embedding + vector search calls.

- Pass `initial_chunks` directly from Stage 1 into Stage 2 and RAG context building (`build_rag_context()`), preserving:
  - `chunk_id`, `chunk_index`, `text`, `document_name`, `page_numbers`
  - `similarity`, `rrf_score`, `rerank_score`, and `metadata`

---

### Phase 3 — Context Sufficiency Evaluator (`app/services/documents/sufficiency_evaluator.py`)
**Goal:** Evaluate whether the retrieved + reranked chunks are enough to answer the user's question accurately.

1. **Inputs:** `question`, `chunks`, retrieval metadata (`top_score`, `chunk_count`).
2. **LLM Structured JSON Evaluation:**
   ```json
   {
     "context_sufficient": false,
     "recommended_action": "broader_retrieval",
     "missing_information": ["Additional approval requirements"],
     "reason": "The retrieved context does not cover all requested requirements."
   }
   ```
3. **Allowed Actions:**
   - `"answer"`: Retrieved chunks are sufficient.
   - `"broader_retrieval"`: Evidence may exist elsewhere in the document; expand search.
   - `"document_summary"`: Question requires document-wide synthesis (e.g., comparing all sections).
   - `"insufficient_evidence"`: Document likely does not contain the requested answer.
4. **Safe Fallback:** If Gemini times out or returns invalid JSON, fail safely to `"answer"` when chunks exist (or `"insufficient_evidence"` if empty) so chat never crashes.

---

### Phase 4 — Controlled Escalation & Question-Aware Synthesis
**Goal:** Connect Stage 2 decisions to bounded retries and question-aware Map-Reduce without infinite loops.

1. **Broader Retrieval Guardrails:**
   - Initial retrieval: `top_k` (default `5`).
   - **Maximum 1 broader retrieval attempt** (e.g., `top_k * 3`, `candidate_limit=40`) + 1 final sufficiency check.
   - If still insufficient $\to$ return `"insufficient_evidence"` grounded response (or escalate to `"document_summary"` only if the evaluator explicitly selects it).
2. **Question-Aware Full-Document Escalation:**
   - When escalated to `"document_summary"`, reuse `summarize_document()` (and its PostgreSQL `document_summaries` cache!).
   - If the user asked a specific analytical question (e.g., *"Compare all domestic and international travel reimbursement rules"*), pass `(question, cached_or_generated_summary)` into a lightweight question-aware answer step so the user gets a focused answer rather than a generic summary.

---

### Phase 5 — Integrate Orchestrator into `app/api/routers/ai.py`
- Create `app/services/ai_orchestrator.py` (or `orchestrate_ai_request()`) encapsulating Stage 1 $\to$ Stage 2 $\to$ Escalation $\to$ Answer/SSE Stream.
- Update `POST /projects/{project_id}/ai/ask` in `app/api/routers/ai.py` to call the orchestrator while preserving:
  - Existing `AIAssistantAskResponse` schema and `[S1]` citation format.
  - Existing SSE streaming (`stream=true`) for RAG answers.
  - Strict tenant isolation (`organization_id`, `project_id`).

---

### Phase 6 — Internal Logging & Observability
- Emit structured Python application logs (`logging.getLogger("app.ai_orchestrator")`) for every stage transition:
  - `intent_detected` (`rag` / `document_summary`, `decision_source`, `confidence`)
  - `embedding_search_completed` (`chunks_found`, `top_score`, `reused_from_stage1`)
  - `context_assessment_completed` (`context_sufficient`, `recommended_action`)
  - `retrieval_expanded` (`broader_top_k`)
  - `summary_escalation` (`cached`, `source_chunks`)
  - `answer_generated` (`intent`, `model`)
- Keep internal reasoning/traces strictly in server logs (never exposed in the frontend response).

---

### Phase 7 — Three-Tier Testing Strategy
1. **Stage 1 Intent-Routing Tests (`test_orchestrator_intent.py`):**
   - Global summary queries $\to$ `document_summary`
   - Specific fact queries $\to$ `rag`
   - Uncertain/broad queries $\to$ Gemini fallback
2. **Stage 2 Sufficiency Tests (`test_sufficiency_evaluator.py`):**
   - Exact answer present $\to$ `answer`
   - Partial answer $\to$ `broader_retrieval`
   - Isolated topics for whole-policy question $\to$ `document_summary`
   - Absent info after expansion $\to$ `insufficient_evidence`
   - Invalid JSON / timeout $\to$ safe fallback
3. **End-to-End Orchestration Tests (`test_ai_orchestrator_e2e.py`):**
   - Verify no duplicate embedding searches when Stage 1 chunks are reused.
   - Verify summary cache reuse and question-aware answer on escalation.
   - Verify tenant isolation, `[S1]` citations, SSE streaming, and max-1-expansion guard.
