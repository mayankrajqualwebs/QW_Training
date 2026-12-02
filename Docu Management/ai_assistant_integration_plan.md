# Production AI Assistant API & Frontend Integration Plan

## Phase 1 — Production AI Assistant API (`app/api/routers/ai.py`)
Create authenticated, tenant-scoped endpoints that enforce project/file access via existing dependencies (`get_current_user`, `project_controller` / `file_controller`) rather than trusting raw tenant IDs from the request body:

1. **Schemas (`app/schemas/ai.py`):**
   - `AIAssistantAskRequest`: `question: str`, `document_id: str | None = None`, `top_k: int = 5`, `search_mode: str = "hybrid"`, `rerank: bool = True`, `stream: bool = False`.
   - `AIAssistantAskResponse`: unified response for both `rag` (`answer`, `sources`, `model`, `intent`) and `document_summary` (`summary`, `document_id`, `summary_type`, `cached`, `model`, `source_chunks`, `intent`).
2. **Endpoints (`app/api/routers/ai.py`):**
   - `POST /projects/{project_id}/ai/ask`:
     - Verifies the user has access to `project_id` and resolves `organization_id` from the project record.
     - Calls `route_user_intent(data.question, data.document_id)`:
       - `"document_summary"` $\to$ runs `summarize_document()` in `asyncio.to_thread`.
       - `"rag"` $\to$ runs `search_similar_chunks()` $\to$ `build_rag_context()` $\to$ either `generate_grounded_answer_stream()` (SSE `StreamingResponse` when `data.stream=True`) or `generate_grounded_answer()`.
   - `GET /files/{file_id}/summary`:
     - Verifies file access via `file_controller.get_file(file_id=file_id, user=user)` and returns cached or newly generated `FinalDocumentSummary`.
3. **Register in `app/main.py`:**
   - Include `ai_router` alongside `files_router`.

---

## Phase 2 — Frontend Integration
1. **Document Processing Status UI:**
   - Poll `GET /files/{file_id}/ai-status` while status is not `READY` or `FAILED` and render a progress bar (`progress_pct`).
   - Show a **Retry AI Processing** button (`POST /files/{file_id}/retry-processing`) when status is `FAILED`.
2. **AI Assistant Chat UI:**
   - Wire the chat input to `POST /projects/{project_id}/ai/ask`.
   - Render streaming tokens, clickable `[S1]`/`[S2]` source citations (with page numbers), and a **Cached** badge when `cached: true`.

---

## Phase 3 — Production Hardening
- Gate `/debug/pipeline/*` behind admin auth or `ENVIRONMENT != "production"`.
- Record AI query and summarization usage in analytics/usage tables.
