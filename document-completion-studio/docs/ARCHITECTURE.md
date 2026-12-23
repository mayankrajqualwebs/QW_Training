# Architecture & Replaced Main-App Dependencies

| Main Project Component | Studio Replacement | Purpose |
|---|---|---|
| `app/main.py` (13+ routers, `RequestLog`) | `backend/app/main.py` | Minimal FastAPI app with auth, org, project, template, completion, and health routers |
| `prisma/schema.prisma` | `database/schema.prisma` | Trimmed schema retaining only identity, workspace, artifact, and completion models (excludes `ApiKey`, `RequestLog`, `DocumentEditPlan`, `Conversation`, `ChatMessage`) |
| `app/core/config.py` | `backend/app/core/config.py` | Independent env config (`DATABASE_URL`, `JWT_SECRET`, `AWS_*`, `GEMINI_*`, `CORS_ORIGINS`) |
| `app/services/storage_service.py` | `backend/app/services/storage/` | Isolated adapter boundary for private S3 storage & presigned URLs |
| `frontend/src/services/api.js` | `frontend/src/services/api.js` | Independent Axios client using `VITE_API_BASE_URL` and `dcs_access_token` |
| `frontend/src/context/AuthProvider.jsx` | `frontend/src/context/AuthProvider.jsx` | Standalone JWT auth lifecycle |
| `frontend/src/context/WorkspaceProvider.jsx` | `frontend/src/context/WorkspaceProvider.jsx` | Standalone org/project selector without API-key/analytics polling |
| `frontend/src/routes/AppRoutes.jsx` | `frontend/src/routes/AppRoutes.jsx` | Minimal studio routes (`/workspace/smart-documents` and `/workspace/smart-documents/sessions/:sessionId`) |
