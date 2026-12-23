# Document Completion Module — Technical Guide

A plain-language, code-based guide to the **Document Completion Module** (Smart Documents) in Docu Management. Every file path, model, endpoint, and function name below is taken directly from the repository.

---

## 1. Module Overview

The Document Completion Module lets an organization turn reusable **DOCX** and **PDF** templates into completed documents through a guided workflow:

1. An organization **OWNER** or **ADMIN** uploads a template file (DOCX or PDF).
2. The system automatically inspects the file and discovers fillable fields.
3. The manager reviews, configures, maps, and publishes a template version.
4. Any project member starts a **completion session** pinned to that published version.
5. The user answers questions naturally (extracted by Gemini with strict backend verification) or edits fields directly.
6. The backend validates all answers, renders a **draft** document into private AWS S3, checks for stale edits, and lets the user preview and **finalize** the document.

**Core design principles:**
- **Immutable published versions:** Once a template version is published, it cannot be changed; edits require a new `DRAFT` version.
- **Deterministic rendering:** Gemini only *extracts* answers from chat messages. Validation and document generation are 100% deterministic backend code.
- **Strict privacy & RBAC:** Template management requires organization `OWNER` or `ADMIN`. Completion sessions and generated files are private to the session creator. Platform `ADMIN` does not bypass organization membership checks.
- **No duplicate storage:** Templates and generated documents reuse the existing `ProjectFile`, `FileVersion`, and `StorageService` (S3) infrastructure.

---

## 2. Complete Folder Structure

```text
Docu Management/
├── prisma/
│   ├── schema.prisma                         # All 8 enums and 6 completion/template models
│   └── migrations/
│       ├── 20261215191000_add_document_completion_templates/
│       ├── 20261216175000_add_document_completion_sessions/
│       ├── 20261216185000_add_ai_inferred_source/
│       ├── 20261216190500_add_completion_value_version/
│       ├── 20261216193000_add_generated_documents/
│       └── 20261217121000_add_rendered_value_versions/
├── app/
│   ├── api/routers/
│   │   ├── templates.py                      # /projects/{project_id}/templates/*
│   │   └── completion_sessions.py            # /projects/{project_id}/completion-sessions/*
│   ├── controllers/
│   │   ├── template_controller.py            # HTTP mapping for template endpoints
│   │   └── completion_session_controller.py  # HTTP mapping for completion/render/finalize
│   ├── schemas/
│   │   ├── template.py                       # Template, field, mapping, and discovery schemas
│   │   ├── completion_session.py             # Session, answer submission, validation schemas
│   │   ├── completion_extraction.py          # Chat message & Gemini structured extraction schemas
│   │   └── generated_document.py             # Draft/finalized generated document response schema
│   ├── services/
│   │   ├── template_service.py               # Template CRUD, inspection, versioning, publish
│   │   ├── completion_session_service.py     # Session lifecycle, answers, chat, evidence checks
│   │   ├── completion_validation_service.py  # Deterministic field validation & safe regex
│   │   ├── storage_service.py                # Existing S3 upload/download/presigned URL wrapper
│   │   ├── file_service.py                   # Existing file service (updated with template-ref delete guard)
│   │   ├── ai/gemini_service.py              # Existing Gemini client (generate_structured)
│   │   └── completion/
│   │       ├── docx_field_discovery.py       # DOCX placeholder, table, w:sdt, blank-line discovery
│   │       ├── pdf_field_discovery.py        # PDF AcroForm, text-layout, vector, checkbox discovery
│   │       ├── field_extraction_service.py   # Gemini structured extraction wrapper
│   │       ├── document_renderer.py          # Deterministic DOCX & PDF rendering (text + vector checkmarks)
│   │       └── document_generation_service.py# Render/retrieve/finalize orchestration + S3 lifecycle
│   └── repositories/
│       ├── template_repository.py            # Prisma queries for templates, versions, fields
│       ├── completion_session_repository.py  # Atomic session/value writes with row locking
│       ├── generated_document_repository.py  # Snapshots, versioned saves, finalization txns
│       └── file_repository.py                # Existing ProjectFile / FileVersion persistence
├── frontend/src/
│   ├── pages/
│   │   ├── SmartDocumentsPage.jsx            # Entry page (/workspace/smart-documents)
│   │   └── FilesPage.jsx                     # Existing files page (reuses DocumentPreviewer)
│   ├── components/
│   │   ├── DocumentPreviewer.jsx             # Shared PDF iframe + docx-preview component
│   │   └── DocumentPreviewer.css             # Scoped styles for docx-preview pages/images/tables
│   ├── styles/
│   │   ├── index.css                         # Tailwind v4 + :root design tokens
│   │   └── smartDocuments.css                # Scoped .sd-* styles for Smart Documents
│   ├── services/
│   │   └── smartDocumentService.js           # All template & completion API calls
│   └── features/smartDocuments/
│       ├── TemplateManagementDashboard.jsx   # List, filter, edit metadata, publish, new draft, archive
│       ├── CreateTemplateModal.jsx           # Upload DOCX/PDF, preview detected fields, create template
│       ├── TemplateFieldBuilder.jsx          # Grouped detections, field CRUD, reorder, publish
│       ├── PdfCoordinatePanel.jsx            # PDF.js canvas + interactive bbox overlay & drawing
│       ├── TemplateSelector.jsx              # Published template picker for end users
│       ├── CompletionWorkspace.jsx           # Coordinates chat, field review, preview, finalization
│       ├── CompletionChatPanel.jsx           # Conversational input & extraction feedback
│       ├── FieldReviewPanel.jsx              # Structured field table & inline editing
│       ├── DraftPreviewPanel.jsx             # Render/regenerate/download/finalize + DocumentPreviewer
│       └── FinalizeConfirmModal.jsx          # Explicit confirmation modal before finalization
└── tests/
    ├── test_template_database.py             # DB models, immutability triggers, constraints
    ├── test_template_api.py                  # Template API, RBAC, S3 verification, source-url
    ├── test_docx_field_discovery.py          # DOCX discovery, w:sdt, NBSP, rendering
    ├── test_pdf_field_discovery.py           # PDF AcroForm, text layout, pdf_bbox, checkboxes
    ├── test_completion_sessions.py           # Validation, defaults, concurrency, lifecycle
    ├── test_completion_extraction.py         # Gemini extraction, evidence grounding, versioning
    ├── test_document_rendering.py            # Deterministic DOCX/PDF rendering & concurrency
    └── test_document_finalization.py         # Rendered snapshots, stale-draft rejection, finalization
```

> **Note on Git history:** The workspace's recent `git log` confirms commits for Smart Documents frontend styling (`384cd04`), read-only detected-fields inspection (`0e76cc9`), `TemplateFieldBuilder` (`1a9d3d3`), `TemplateManagementDashboard` (`d3d2c7c`), `DraftPreviewPanel`/finalization (`ff00358`), completion workspace (`e2a3cbc`), evidence-grounded extraction (`5bffa7e`), rendered-value snapshots (`e62db49`), and DOCX preview fix (`d9b8576`). Later additions (`docx_field_discovery.py`, `pdf_field_discovery.py`, `DocumentPreviewer.jsx`, `PdfCoordinatePanel.jsx`, and `pdf_bbox` rendering) were implemented after commit `d9b8576` in the working tree.

---

## 3. File-by-File Explanation

### Backend Routers & Controllers
| File | Responsibility |
|---|---|
| `app/api/routers/templates.py` | Project-scoped routes under `/projects/{project_id}/templates` for uploading source files, template CRUD, archival, versioning, detected fields, source URLs, publishing, and field CRUD/reorder. |
| `app/api/routers/completion_sessions.py` | Project-scoped routes under `/projects/{project_id}/completion-sessions` for starting/getting sessions, submitting answers, checking validation, sending chat messages, rendering drafts, retrieving documents, and finalizing. |
| `app/controllers/template_controller.py` | Calls `template_service` and translates domain exceptions (`NotFoundError`, `ForbiddenError`, `ConflictError`, `ValidationError`, `ServiceUnavailableError`) into HTTP `404`/`403`/`409`/`422`/`503`. |
| `app/controllers/completion_session_controller.py` | Same HTTP translation layer for `completion_session_service` and `document_generation_service`. |

### Backend Schemas (`app/schemas/`)
| File | Responsibility |
|---|---|
| `template.py` | Enums (`TemplateFormat`, `TemplateStatus`, `TemplateVersionStatus`, `TemplateFieldType`), strict mapping validators (`DocxDocumentMapping`, `DocxTableCellMapping`, `DocxBlankLineMapping`, `PdfAcroFormMapping`, `PdfBboxMapping`), `FieldValidationRules`, and request/response models including `detectedFieldDetails`. |
| `completion_session.py` | Request/response schemas for session creation, structured answer submission, session state, and missing/invalid field reports. |
| `completion_extraction.py` | Strict Pydantic schemas for `CompletionMessageRequest` (bounded context), `GeminiFieldExtractionOutput` (requiring `raw_evidence` for candidates), and `CompletionMessageResponse`. |
| `generated_document.py` | `GeneratedDocumentResponse` containing document ID, file metadata, version number, status (`DRAFT`/`FINALIZED`), and presigned download URL. |

### Backend Services
| File | Responsibility |
|---|---|
| `app/services/template_service.py` | Business logic for template upload, source inspection, CRUD, archival, creating draft versions, publishing (with S3-backed mapping verification), and field configuration. Enforces `OWNER`/`ADMIN` access. |
| `app/services/completion_session_service.py` | Starts sessions pinned to `publishedVersionId`, validates creator-only access, processes structured answers and conversational messages, runs deterministic evidence verification on AI candidates, and picks the next question. |
| `app/services/completion_validation_service.py` | Pure deterministic validation for all 7 field types (`TEXT`, `NUMBER`, `DATE`, `BOOLEAN`, `SELECT`, `EMAIL`, `PHONE`), `minLength`/`maxLength`/`pattern`/`minValue`/`maxValue`/`options`, ReDoS-safe regex checks, and session completeness evaluation. |
| `app/services/completion/docx_field_discovery.py` | Deterministic DOCX discovery for `{{placeholder}}` tokens, empty adjacent table cells (including multi-pair rows, nested tables, merged cells, NBSP/Unicode whitespace, and `<w:sdt>` content controls), blank-line paragraphs, and empty paragraphs after colon labels. |
| `app/services/completion/pdf_field_discovery.py` | Deterministic PyMuPDF discovery for AcroForm widgets (with widget classification and read-only/signature warnings) plus `PDF_TEXT_LAYOUT` (underscores, vector underlines, whitespace regions, section-aware non-colon labels, and Wingdings/Unicode checkbox glyphs). |
| `app/services/completion/field_extraction_service.py` | Builds the Gemini prompt (isolating untrusted history from `CURRENT_USER_MESSAGE`) and calls `gemini_service.generate_structured()` to return structured candidates, corrections, and ambiguities. |
| `app/services/completion/document_renderer.py` | Deterministically renders DOCX (placeholders, table cells including `<w:sdt>`, blank lines) and PDF (AcroForm widgets, `pdf_bbox` text with auto font shrink `10pt -> 6pt`, wrapping, alignment, and vector polyline checkmarks). |
| `app/services/completion/document_generation_service.py` | Orchestrates downloading the pinned source version from S3, capturing the `renderedValueVersions` snapshot, invoking the renderer, uploading the result with a UUID-based S3 key, saving versioned records atomically (cleaning up S3 on conflict/failure), and finalizing. |
| `app/services/file_service.py` | Existing file service; includes a pre-delete check preventing deletion of files referenced by `DocumentTemplateVersion`. |

### Backend Repositories (`app/repositories/`)
| File | Responsibility |
|---|---|
| `template_repository.py` | Prisma queries for templates, versions, fields, transactional publishing (single `PUBLISHED` version rule), and field reordering. |
| `completion_session_repository.py` | Creates sessions with initial/default values, loads session state, and runs `upsert_values_and_recalculate_status()` inside a PostgreSQL transaction with `SELECT ... FOR UPDATE` and optimistic `version` checks. |
| `generated_document_repository.py` | Builds `renderedValueVersions` snapshots, saves new `GeneratedDocument` + `FileVersion` rows inside the session lock after verifying no value changed mid-render, and performs atomic finalization. |

### Frontend Files
| File | Responsibility |
|---|---|
| `frontend/src/services/smartDocumentService.js` | Single API client module connecting all template management, field discovery, source URL, completion, rendering, and finalization endpoints. |
| `frontend/src/pages/SmartDocumentsPage.jsx` | Route `/workspace/smart-documents`. Shows `Use Templates` and (only for org `OWNER`/`ADMIN`) `Manage Templates`. Retains upload-time `detectedFields` by exact `version.id` and listens to global `"app:refresh"`. |
| `frontend/src/features/smartDocuments/TemplateManagementDashboard.jsx` | Lists/filters templates (`ALL`/`DRAFT`/`PUBLISHED`/`ARCHIVED`), metadata editing, `Configure Fields`, `Publish`, `New Draft Version`, and `Archive`. |
| `frontend/src/features/smartDocuments/CreateTemplateModal.jsx` | Uploads a DOCX or PDF via `uploadTemplateSource()`, displays `detectedFieldDetails` (or fallback `detectedFields`), and creates the initial `v1 DRAFT` template. |
| `frontend/src/features/smartDocuments/TemplateFieldBuilder.jsx` | Fetches `getVersionDetectedFields()` and (for PDFs) `getVersionSourceUrl()`. Displays grouped discoveries (`Explicit Placeholders`, `Automatically Detected Table Fields`, `Blank-Line Fields`, `Detected PDF AcroForm Fields`, `Detected PDF Text-Layout Fields`, `Ambiguous or Duplicate Fields`). Supports field CRUD, reordering, structural mappings, and publishing. |
| `frontend/src/features/smartDocuments/PdfCoordinatePanel.jsx` | Renders source PDF pages via `pdfjs-dist` (`^6.5.438`) with page navigation, `50%–200%` zoom, candidate/approved bbox overlays, and drag-to-draw manual rectangle creation in PDF points. |
| `frontend/src/features/smartDocuments/TemplateSelector.jsx` | Displays published templates and starts a completion session. |
| `frontend/src/features/smartDocuments/CompletionWorkspace.jsx` | Coordinates `CompletionChatPanel`, `FieldReviewPanel`, `DraftPreviewPanel`, and `FinalizeConfirmModal`. Tracks stale drafts and refreshes authoritative server state after mutations. |
| `frontend/src/features/smartDocuments/CompletionChatPanel.jsx` | Chat UI sending messages + bounded local context and showing `messageSummary`, `appliedUpdates`, `rejectedCandidates`, `ambiguousFields`, and `nextQuestion`. |
| `frontend/src/features/smartDocuments/FieldReviewPanel.jsx` | Shows all session fields, validation errors, provenance, and inline edit controls calling `submitAnswers()`. |
| `frontend/src/features/smartDocuments/DraftPreviewPanel.jsx` | Controls `Generate Draft` / `Regenerate Draft`, `Download`, and `Finalize Document`. Shows `STALE DRAFT` and `FINALIZED` banners and embeds `DocumentPreviewer`. |
| `frontend/src/features/smartDocuments/FinalizeConfirmModal.jsx` | Explicit confirmation dialog before irreversible finalization. |
| `frontend/src/components/DocumentPreviewer.jsx` | Shared previewer supporting PDF (`<iframe>`) and DOCX (`docx-preview` `^0.4.1` rendered into a detached DOM element with `AbortController` and render-sequence guard). |

---

## 4. Important Functions and Classes

### `app/services/completion/docx_field_discovery.py`

**Function:** `discover_docx_fields(content: bytes)`
- Purpose: Finds explicit placeholders and structural fillable fields in a DOCX file.
- Input: Raw DOCX file bytes.
- Process: Scans body paragraphs, tables (including nested tables and `<w:sdt>` content-control-wrapped cells via `_get_row_tcs()`), headers, and footers. Cleans Unicode/NBSP whitespace via `_clean_cell_text()`. Flags duplicate labels.
- Output: `{ "detectedFields": [...placeholder strings], "suggestions": [...structured dicts] }`.
- Used by: `template_service.upload_template_source()`, `template_service.inspect_version_source()`.

**Function:** `verify_docx_mapping(content: bytes, mapping: dict)`
- Purpose: Confirms a saved DOCX mapping still resolves to a real target in the source file.
- Input: Raw DOCX bytes and normalized `documentMapping`.
- Process: Checks placeholder presence or resolves table cell / paragraph index (including `<w:sdt>` cells via `_resolve_tc_cell()`).
- Output: `bool`.
- Used by: `template_service._verify_mappings_against_source_document()`.

### `app/services/completion/pdf_field_discovery.py`

**Function:** `discover_pdf_acroform_fields(content: bytes)`
- Purpose: Inspects a PDF for both AcroForm widgets and text/layout-based fields.
- Input: Raw PDF bytes.
- Process: Rejects empty/corrupted/encrypted PDFs. Classifies AcroForm widgets (excluding signature, button, and read-only fields from editable `detectedFields`). Runs `PDF_TEXT_LAYOUT` passes for underscore lines, vector underlines (`page.get_drawings()`), colon-label whitespace regions, section-aware non-colon labels, and checkbox glyphs (`\uf0a3`, `\u2610`, etc.), skipping regions covered by AcroForm widgets or earlier detections.
- Output: `{ "detectedFields": [...editable AcroForm names], "suggestions": [...structured dicts] }`.
- Used by: `template_service.upload_template_source()`, `template_service.inspect_version_source()`, `inspect_template_document()`.

### `app/services/completion/field_extraction_service.py`

**Class:** `FieldExtractionService`

**Function:** `extract_fields(...)`
- Purpose: Extracts structured candidate field values, corrections, and ambiguities from natural language.
- Input: Current user message, published template field definitions, existing session values, bounded historical context.
- Process: Builds an instruction-isolated prompt (`_build_prompt()`) separating `UNTRUSTED_CONVERSATION_HISTORY_JSON` from `CURRENT_USER_MESSAGE`, and calls `gemini_service.generate_structured()`.
- Output: `GeminiFieldExtractionOutput`.
- Used by: `CompletionSessionService.process_message()`.

### `app/services/completion_session_service.py`

**Class:** `CompletionSessionService`

**Function:** `start_session(...)`
- Purpose: Starts a completion session pinned to the template's `publishedVersionId`.
- Input: `project_id`, `template_id`, `user_id`.
- Process: Verifies project membership and ensures template is `PUBLISHED` (not `ARCHIVED`/`DRAFT`). Seeds default values with source `DEFAULT`.
- Output: Serialized session dict.
- Used by: `POST /projects/{project_id}/completion-sessions`.

**Function:** `submit_answers(...)`
- Purpose: Validates and saves structured field updates submitted directly by the user.
- Input: `project_id`, `session_id`, `user_id`, list of `{ fieldKey, value, expectedVersion? }`.
- Process: Enforces creator-only access and active lifecycle, validates every value deterministically, and persists atomically via `CompletionSessionRepository.upsert_values_and_recalculate_status()`.
- Output: Updated serialized session dict.
- Used by: `PATCH .../answers`.

**Function:** `process_message(...)`
- Purpose: Processes a conversational chat message into validated field updates.
- Input: `project_id`, `session_id`, `user_id`, `CompletionMessageRequest`.
- Process: Calls `FieldExtractionService.extract_fields()`, verifies every candidate's `raw_evidence` against `CURRENT_USER_MESSAGE` via `_verify_candidate_evidence()`, validates deterministically, persists with `expectedVersion` optimistic concurrency, and selects the next question via `_select_next_question()`.
- Output: `CompletionMessageResponse` (`messageSummary`, `appliedUpdates`, `rejectedCandidates`, `ambiguousFields`, `nextQuestion`, `session`).
- Used by: `POST .../messages`.

### `app/services/completion/document_renderer.py`

**Function:** `render_docx_document(*, source_bytes, fields, values_by_field_id)`
- Purpose: Deterministically populates DOCX placeholders, table cells, and blank lines.
- Input: Source DOCX bytes, template fields, validated value records.
- Process: Validates mappings and required values, replaces run-split `{{placeholder}}` tokens, fills `docx_table_cell` (including `<w:sdt>` cells via `_resolve_tc_cell()`), fills `docx_blank_line` underscores or empty paragraphs, and verifies all required placeholders were replaced.
- Output: New DOCX bytes (original source untouched).
- Used by: `DocumentGenerationService.render_session_document()`.

**Function:** `render_pdf_document(*, source_bytes, fields, values_by_field_id)`
- Purpose: Deterministically populates PDF AcroForm widgets and `pdf_bbox` overlays.
- Input: Source PDF bytes, template fields, validated value records.
- Process: Fills AcroForm text/checkbox/radio/combobox/listbox widgets. For `pdf_bbox` fields, validates 1-based page and bounds; renders `BOOLEAN` values as proportional vector polyline checkmarks (strict bool parsing, no truthiness); renders text via `page.insert_textbox()` with auto font reduction (`10pt -> 6pt` step `0.5pt`) and `left`/`center`/`right` alignment, failing cleanly if text cannot fit.
- Output: New PDF bytes (original source untouched).
- Used by: `DocumentGenerationService.render_session_document()`.

### `app/services/completion/document_generation_service.py`

**Class:** `DocumentGenerationService`

**Function:** `render_session_document(...)`
- Purpose: Generates and persists a new draft document version.
- Input: `project_id`, `session_id`, `user_id`.
- Process: Checks creator-only authorization and `READY` status, captures `renderedValueVersions` snapshot via `build_value_version_snapshot()`, downloads pinned `sourceFileVersion.objectKey` from S3, dispatches to `render_docx_document()` or `render_pdf_document()`, uploads bytes to a UUID-based S3 key, then calls `GeneratedDocumentRepository.save_generated_document_version()` inside a `SELECT ... FOR UPDATE` transaction. If values changed during render (`409`), deletes the newly uploaded S3 object.
- Output: Serialized `GeneratedDocumentResponse` with presigned URL.
- Used by: `POST .../render`.

**Function:** `finalize_session_document(...)`
- Purpose: Explicitly marks the fresh draft `FINALIZED` and the session `COMPLETED`.
- Input: `project_id`, `session_id`, `user_id`.
- Process: Verifies creator-only access, checks snapshot freshness inside the transaction lock, transitions both statuses atomically (idempotent if already finalized & completed).
- Output: Serialized `GeneratedDocumentResponse`.
- Used by: `POST .../finalize`.

---

## 5. Complete Workflow

### A. Template Management
1. Org `OWNER`/`ADMIN` opens **Smart Documents → Manage Templates** and clicks **Create Template**.
2. `CreateTemplateModal.jsx` uploads the DOCX/PDF via `POST /projects/{project_id}/templates/upload-source`.
3. Backend stores the immutable source file (`ProjectFile` + `FileVersion v1`) in S3, runs field discovery, and returns `fileVersionId`, `detectedFields`, and `detectedFieldDetails`.
4. Manager submits template name/description to `POST /projects/{project_id}/templates`, creating `DocumentTemplate` + initial `v1 DRAFT`.
5. `TemplateFieldBuilder.jsx` loads detections (and source PDF URL for `FILLABLE_PDF`) so the manager can configure fields, edit mappings/validation rules, reorder, or delete fields.
6. Manager clicks **Publish Version** → `POST .../versions/{version_id}/publish`. Backend downloads the exact S3 source version, verifies every mapping exists in the document, and transactionally marks the version `PUBLISHED` (archiving any prior published version).
7. To edit a published template later, the manager creates a **New Draft Version** (`POST .../versions`), which copies fields without mutating the published version.

### B. Field Discovery
- **DOCX:** `discover_docx_fields()` returns explicit `{{placeholder}}` tokens in `detectedFields` and all discoveries (placeholders + table cells + `<w:sdt>` cells + blank lines + empty paragraphs) in `detectedFieldDetails`.
- **PDF AcroForm:** `discover_pdf_acroform_fields()` puts editable widget names in `detectedFields` and all widgets (with type, page, options, read-only/signature warnings) in `detectedFieldDetails`.
- **PDF Text-Layout:** Same function runs `PDF_TEXT_LAYOUT` passes (underscore lines, vector underlines, whitespace regions, section-aware non-colon labels, checkbox glyphs) into `detectedFieldDetails` using 1-based page numbers and top-left-origin PDF points.
- **Publish validation:** `_verify_mappings_against_source_document()` verifies placeholders, `docx_table_cell`, `docx_blank_line`, AcroForm `pdfFieldName`, and `pdf_bbox` page/bounds against the exact source file before allowing publish.

### C. Document Completion
1. Any project member selects a published template in `TemplateSelector.jsx`.
2. `POST /projects/{project_id}/completion-sessions` creates a `DocumentCompletionSession` pinned to `publishedVersionId` and initializes any template defaults (`source: DEFAULT`).
3. User either chats in `CompletionChatPanel.jsx` (`POST .../messages`) or edits directly in `FieldReviewPanel.jsx` (`PATCH .../answers`).
4. For chat messages, Gemini extracts structured candidates + `raw_evidence` + `ambiguous_fields`. The backend verifies `raw_evidence` actually occurs in `CURRENT_USER_MESSAGE` (preventing silent repairs like turning `priya-at-example` into `priya@example.com`), runs deterministic validation (`completion_validation_service.py`), and saves atomically with `expectedVersion` optimistic concurrency.
5. Once all required fields are `VALID`, session status becomes `READY`.

### D. Document Generation & Finalization
1. User clicks **Generate Draft** (`POST .../render`, enabled only when `READY`).
2. Backend snapshots every field's version (`renderedValueVersions`), downloads the pinned template source from S3, renders DOCX or PDF deterministically (no Gemini), uploads the output to a unique UUID-based S3 key, and saves `GeneratedDocument` + `FileVersion` inside a `SELECT ... FOR UPDATE` transaction.
3. If any field changed while rendering was in progress, the save is rejected (`409`), the uploaded S3 object is deleted, and the user is prompted to regenerate.
4. `DraftPreviewPanel.jsx` previews the PDF (`<iframe>`) or DOCX (`docx-preview`) via `DocumentPreviewer.jsx`.
5. If the user edits a field after generating a draft, the draft is flagged **`STALE DRAFT`** and cannot be finalized until regenerated.
6. User clicks **Finalize Document**, confirms in `FinalizeConfirmModal.jsx`, and `POST .../finalize` atomically marks `GeneratedDocument.status = FINALIZED` and `DocumentCompletionSession.status = COMPLETED`.

---

## 6. Key Technical Concepts (Plain Language)

| Concept | Simple Meaning & Example |
|---|---|
| **Template & Template Version** | `DocumentTemplate` is the named container (e.g., `"Student Info Form01"`). Each `DocumentTemplateVersion` (`v1`, `v2`) is bound to one immutable `FileVersion` and becomes read-only once `PUBLISHED`. |
| **Completion Session** | A user's private workspace (`DocumentCompletionSession`) pinned to one specific published template version so later template edits never break in-progress forms. |
| **Completion Value** | One row per field per session (`DocumentCompletionValue`) storing the value, status (`MISSING`/`VALID`/`INVALID`), `source` (`USER`/`DEFAULT`/`AI_EXTRACTED`/`AI_INFERRED`), and optimistic `version` integer. |
| **Document Mapping** | JSON stored in `TemplateField.documentMapping` telling the renderer *where* to write the answer (validated strictly with `extra="forbid"`). |
| **DOCX Placeholder** | Explicit token inside Word text such as `{{employee_name}}`. |
| **PDF AcroForm Field** | A native interactive form widget inside a PDF referenced by `pdfFieldName`. |
| **PDF Bounding Box (`pdf_bbox`)** | A rectangle `{ page, x0, y0, x1, y1, labelText, fontSize?, alignment? }` in 1-based PDF points (top-left origin) where text or a vector checkmark is drawn. |
| **Stale-Draft Protection** | `GeneratedDocument.renderedValueVersions` records the exact `DocumentCompletionValue.version` of every field at render time; if anything changes before save or finalize, the backend rejects with `409`. |
| **S3 Object Key** | The private path inside S3 (e.g., `organizations/{org}/projects/{proj}/files/{fileId}/versions/v1_{uuid}.docx`). Access is always mediated by short-lived presigned URLs after authorization checks. |

---

## 7. Database & S3 Storage

- **8 Prisma enums:** `TemplateFormat`, `TemplateStatus`, `TemplateVersionStatus`, `TemplateFieldType`, `CompletionSessionStatus`, `CompletionValueStatus`, `CompletionValueSource`, `GeneratedDocumentStatus`.
- **6 Prisma models:** `DocumentTemplate`, `DocumentTemplateVersion`, `TemplateField`, `DocumentCompletionSession`, `DocumentCompletionValue`, `GeneratedDocument`.
- **Migrations:** 6 migrations from `20261215191000_add_document_completion_templates` through `20261217121000_add_rendered_value_versions`. Zero extra migrations were needed for DOCX/PDF structural discovery or `pdf_bbox` mappings because `documentMapping` is already a `Json` column.
- **S3 storage:** Templates and generated outputs reuse `ProjectFile` and `FileVersion`. Original template files are never modified; generated drafts upload to a unique UUID-based object key so concurrent renders cannot overwrite each other. `file_service.delete_file()` blocks deletion of any file still referenced by `DocumentTemplateVersion`.

---

## 8. Security and Permissions

- **Organization membership:** Every template and completion endpoint checks membership in the project's organization via `_get_project_and_membership` / `_check_project_membership`.
- **Template management (`OWNER` / `ADMIN` only):** Enforced by `_require_manager()`. `DEVELOPER` and `VIEWER` receive `403`.
- **Platform `ADMIN` non-bypass:** Platform-level `User.platformRole == "ADMIN"` does **not** grant organization template or completion access without actual `Membership`.
- **Creator-only completion privacy:** Only the user who started a `DocumentCompletionSession` can read, update, message, render, download, or finalize it (or access its `GeneratedDocument` file).
- **Private S3 + presigned URLs:** No public buckets or object keys are exposed; downloads use short-lived presigned URLs generated only after authorization checks.
- **Cross-organization isolation:** Requests targeting a project in another organization return `403`.

---

## 9. Architecture and Dependencies

```text
React Frontend (SmartDocumentsPage, TemplateFieldBuilder, CompletionWorkspace, DocumentPreviewer)
        │  frontend/src/services/smartDocumentService.js (Axios + JWT)
        ▼
FastAPI Routers (app/api/routers/templates.py, completion_sessions.py)
        │  Pydantic v2 validation (app/schemas/*)
        ▼
Controllers (template_controller.py, completion_session_controller.py)
        │  Domain exceptions -> HTTP 403/404/409/422/503
        ▼
Services
  ├── TemplateService ──────────────► docx_field_discovery.py / pdf_field_discovery.py
  ├── CompletionSessionService ─────► FieldExtractionService (Gemini) + completion_validation_service.py
  └── DocumentGenerationService ────► document_renderer.py (python-docx / PyMuPDF)
        │
        ├── Repositories (template / completion_session / generated_document / file)
        │       ▼
        │   PostgreSQL (via Prisma Client Python, SELECT ... FOR UPDATE + version locks)
        │
        └── StorageService ─────────► AWS S3 (private objects + presigned download URLs)
```

---

## 10. Testing and Verification Status

| Area | Test File(s) | Status |
|---|---|---|
| Template DB & immutability triggers | `tests/test_template_database.py` | Implemented & tested in full suite |
| Template API, RBAC, S3 publish check, `detected-fields`, `source-url` | `tests/test_template_api.py` | **5/5 passed** (latest targeted run) |
| DOCX discovery (`{{}}`, tables, multi-pair rows, NBSP, `<w:sdt>`) & rendering | `tests/test_docx_field_discovery.py` | **7/7 passed** (latest targeted run) |
| PDF discovery (AcroForm, text layout, vector lines, checkboxes), `pdf_bbox` schema, text & checkbox rendering | `tests/test_pdf_field_discovery.py` | **12/12 passed** (latest targeted run) |
| Completion sessions, validation, regex safety, concurrency | `tests/test_completion_sessions.py` | Implemented & tested in full suite (`153 passed, 1 skipped` prior to FD/PDF additions) |
| Gemini extraction, evidence grounding, version concurrency | `tests/test_completion_extraction.py` | Implemented & tested in full suite |
| Deterministic DOCX/PDF rendering & concurrency | `tests/test_document_rendering.py` | Implemented & tested in full suite |
| Rendered snapshots, stale-draft rejection, finalization | `tests/test_document_finalization.py` | Implemented & tested in full suite |
| Frontend lint & production build | `oxlint`, `vite build` | **0 lint errors**, build passes (with `docx-preview` & `pdfjs-dist` worker) |
| Real `"Student Info Form01"` PDF discovery & geometry | Live S3 diagnostic check | **21/21 fields detected, 0 overlaps, unique keys** |
| Real uploaded DOCX (`cmxu4dla9000218unh7kw1fbn`) `<w:sdt>` discovery | Live S3 diagnostic check | **7/7 fields detected** |
| Automated frontend/E2E browser tests | None configured | **Not yet implemented** (manual browser verification required) |

---

## 11. Known Limitations

1. **Duplicate method definition in `document_generation_service.py`:** `finalize_session_document` is declared twice (lines 244 and 280); Python binds the second definition at runtime. Worth cleaning up in a future maintenance task.
2. **No session list/resume endpoint:** `completion_sessions.py` has no `GET /projects/{project_id}/completion-sessions` list route, so refreshing the browser loses the active session view (even though values remain persisted in PostgreSQL).
3. **DOCX unsupported structures:** Textboxes/shapes (`w:txbxContent`) are not scanned by `docx_field_discovery.py`.
4. **PDF Unicode fonts:** `render_pdf_document()` uses built-in Helvetica (`"helv"`), which supports ASCII and Western European accented characters (`José Álvarez`), not non-Latin scripts (e.g., Devanagari, CJK).
5. **Scanned PDFs (OCR):** `pytesseract` is listed in `requirements.txt`, but the Tesseract binary is not installed and no OCR pipeline is implemented yet.
6. **S3 CORS:** Browser-side `docx-preview` and `pdfjs-dist` fetching presigned S3 URLs requires the S3 bucket CORS policy to allow `GET` from the frontend origin.

---

## 12. Simple Explanation for Project Presentation

### Explain My Module in 2 Minutes

> "The Document Completion Engine turns ordinary DOCX and PDF forms into guided, AI-assisted document workflows. First, an organization Owner or Admin uploads a blank template. Instead of forcing them to manually add special tags, our deterministic discovery engines automatically find fields — in DOCX, that includes explicit `{{placeholders}}`, table cells, blank lines, and even Word content controls (`w:sdt`); in PDF, it supports both interactive AcroForm widgets and plain text-based layouts with section-aware labels, vector lines, and checkbox glyphs.
>
> The manager reviews the discovered fields in the Template Field Builder, checks the mappings — including a live PDF.js coordinate overlay for PDFs — and publishes the version. Publishing checks the actual S3 source file and locks that version so it can never be mutated.
>
> Once published, any project member can start a private completion session pinned to that version. They can answer in natural language — Gemini extracts candidate values with strict `raw_evidence` from the user's message — or edit fields directly. All validation is deterministic in Python, and every write is protected by PostgreSQL row locking and optimistic version numbers. When every required field is valid, the renderer fills the original template deterministically into a new S3 file, records a snapshot of the exact field versions used so stale drafts can never be finalized, and lets the user preview both PDF and DOCX right in the browser before explicitly finalizing the document."

### Important Questions I Should Be Able to Answer

1. **Why do we separate `DocumentTemplate` from `DocumentTemplateVersion`?**
   To keep published versions immutable and pinned to an exact `FileVersion`. Editing a template creates a new `DRAFT` version without breaking active sessions.
2. **Can a Platform `ADMIN` manage templates in any organization?**
   No. `_require_manager()` checks only `Membership.role in ("OWNER", "ADMIN")` in the target project's organization.
3. **Who can view or edit a completion session?**
   Only the user who created it (creator-private). Other project members receive `403`.
4. **How do we handle ordinary DOCX forms with no `{{placeholder}}` tags?**
   `docx_field_discovery.py` scans table rows (including `<w:sdt>` content controls, nested tables, and NBSP/Unicode whitespace) for empty adjacent cells, blank-line underscores, and empty paragraphs after colon labels.
5. **Why did `<w:sdt>` break normal `python-docx` table reading?**
   `python-docx`'s `row.cells` only visits direct `<w:tc>` children of `<w:tr>`, skipping cells wrapped in `<w:sdt><w:sdtContent>`. Our `_get_row_tcs()` traverses both in document order.
6. **How do we support PDFs without AcroForm widgets?**
   `pdf_field_discovery.py` uses PyMuPDF text spans, vector drawings, section headings, and Wingdings checkbox glyphs to emit `PDF_TEXT_LAYOUT` suggestions with `pdf_bbox` coordinates in 1-based top-left PDF points.
7. **How does the PDF renderer handle checkboxes without relying on fonts?**
   For `fieldType=BOOLEAN` with `pdf_bbox`, `render_pdf_document()` draws a proportional vector polyline checkmark with `page.new_shape()`. It uses strict boolean parsing (never Python truthiness) so `"maybe"` raises `ValidationError`.
8. **What happens if a value is too long for a PDF `pdf_bbox` box?**
   `render_pdf_document()` wraps the text and steps font size down by `0.5pt` from the configured size to a `6.0pt` floor. If it still doesn't fit, it raises `ValidationError` instead of silently clipping.
9. **Does Gemini validate answers or generate the final document?**
   No. Gemini only extracts candidate values from chat messages. Validation (`completion_validation_service.py`) and rendering (`document_renderer.py`) are 100% deterministic.
10. **How do we prevent Gemini from silently fixing bad data like `priya-at-example`?**
    Every extracted candidate must include verbatim `raw_evidence` from `CURRENT_USER_MESSAGE`, which the backend verifies deterministically before validating or saving.
11. **What prevents two simultaneous updates from overwriting each other?**
    `DocumentCompletionValue` has an integer `version` column. Updates run inside a PostgreSQL transaction with `SELECT ... FOR UPDATE` on the session row and reject stale `expectedVersion` candidates.
12. **What is stale-draft protection?**
    `GeneratedDocument.renderedValueVersions` records the exact version of every field at render time. If any field changes before the render saves or before `finalize`, the backend rejects the request with `409` (and deletes the orphaned S3 object if upload already happened).
13. **Are original template files ever modified?**
    No. Both `render_docx_document()` and `render_pdf_document()` read source bytes into memory and write a new document to a unique UUID-based S3 object key.
14. **Did we need new database migrations for `docx_table_cell`, `docx_blank_line`, or `pdf_bbox`?**
    No. `TemplateField.documentMapping` is already a `Json` column validated strictly by Pydantic schemas with `extra="forbid"`.
15. **Why does deleting a template source file from Files return `409`?**
    `file_service.delete_file()` checks `DocumentTemplateVersion.sourceFileVersionId` before touching S3 so restricted foreign-key references can never cause orphaned deletes.
16. **How are DOCX files previewed in the browser?**
    `DocumentPreviewer.jsx` fetches the authorized presigned URL and renders the DOCX client-side with `docx-preview` into a detached DOM element with `AbortController` and render-sequence guards.
17. **How are PDFs visually mapped in the browser?**
    `PdfCoordinatePanel.jsx` renders the authorized source PDF via `pdfjs-dist` (`GET .../source-url`) under an interactive scaled overlay where managers can select candidates or draw new `pdf_bbox` rectangles.
18. **What happens if a user refreshes the page during a completion session?**
    Their field values remain persisted in PostgreSQL, but because there is no list-sessions endpoint yet, the UI currently returns to template selection.
