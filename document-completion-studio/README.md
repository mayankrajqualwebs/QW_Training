# Document Completion Studio

Standalone Document Completion & Template Management studio extracted from the Main Document Management application.

## Structure

- `frontend/` — Independent React + Vite + Tailwind app (default port `5174`)
- `backend/` — Independent FastAPI app (default port `8001`, 32 OpenAPI routes)
- `database/` — Independent Prisma schema and complete PostgreSQL initial migration (`migrations/20261222000000_init_studio/migration.sql`)
- `storage/` — Storage adapter boundary for private S3 storage & presigned URLs
- `docs/` — Extraction architecture and replacement documentation (`ARCHITECTURE.md`)

## Quick Start

### 1. Database (separate PostgreSQL instance required)
```bash
cd backend
cp .env.example .env   # set DATABASE_URL to a dedicated PostgreSQL database
# Then from database/:
prisma generate --schema schema.prisma
prisma migrate deploy --schema schema.prisma
```

### 2. Backend
```bash
cd backend
python -m venv venv
venv\Scripts\activate
pip install -r requirements.txt
uvicorn app.main:app --reload --port 8001
```

### 3. Frontend
```bash
cd frontend
cp .env.example .env   # set VITE_API_BASE_URL=http://127.0.0.1:8001
npm install
npm run dev
```

## Verification Status (Phase 3)
- `prisma validate --schema database/schema.prisma`: **passed**.
- Complete initial SQL migration generated via `prisma migrate diff` into `database/migrations/20261222000000_init_studio/migration.sql`.
- Standalone FastAPI app (`app.main:app`): **imports cleanly**, **32 OpenAPI paths** verified.
- Non-DB backend discovery tests (`tests/test_docx_field_discovery.py`, `tests/test_pdf_field_discovery.py`): **19 passed** (`--noconftest`).
- Standalone frontend (`npm install`, `npm run lint`, `npm run build`): **0 vulnerabilities**, **0 lint errors (5 warnings)**, **Vite build succeeded (2,343 modules)**.

## Remaining Environment Prerequisites for Live Runtime Tests
- Dedicated PostgreSQL database (`DATABASE_URL` / `TEST_DATABASE_URL`) to run `prisma migrate deploy` and DB-backed pytest suites.
- Independent `JWT_SECRET`, `AWS_*` S3 bucket/credentials, and `GEMINI_API_KEY` in `backend/.env` for live uploads, AI extraction, rendering, and finalization.
