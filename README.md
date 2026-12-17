# Practice Desk — Document Intelligence for Accountants

**Practice Desk** is a multi-tenant, self-serve document intelligence SaaS built for accounting practices. Independent firms and solo practitioners can sign up, create client workspaces, assign accountants or client users, upload batches of PDFs/PNGs/JPEGs, process documents asynchronously with OCR and structured extraction, and ask evidence-backed questions with clickable page-and-bounding-box citations.

- **Live Web App**: https://practice-desk-web.onrender.com
- **Live Backend API & OpenAPI Docs**: https://practice-desk-api.onrender.com/docs (`GET /health` at https://practice-desk-api.onrender.com/health)
- **Public Repository**: https://github.com/Kushalgupta02/practice-desk

> Note: The live demo runs on Render's free tier (`0.1` shared vCPU / `512 MB` RAM), so the first request after 15 minutes of inactivity may take ~30–50 seconds for container wake-up, and newly uploaded ad-hoc files use ephemeral local storage unless `STORAGE_BACKEND=s3` is attached (all seeded demo fixtures self-heal automatically on startup).

---

## Live Application Screenshots

Captured from the live Render deployment (`https://practice-desk-web.onrender.com`):

### 1. Practice Dashboard & Workspace Summary
![Practice Dashboard](docs/screenshots/01-practice-dashboard.jpg)

### 2. Multi-Client Workspace Switcher (`Cedar`, `Juniper`, `Meridian`)
![Client Workspaces](docs/screenshots/02-client-workspaces.jpg)

### 3. Asynchronous Document Queue & Processing Status
![Documents Pipeline](docs/screenshots/03-documents-pipeline.jpg)

### 4. Hybrid Search, Middle-Page Retrieval & Source Bounding-Box Evidence Viewer
![Hybrid Search and Evidence Viewer](docs/screenshots/04-hybrid-search-and-evidence-viewer.jpg)

### 5. Practice RBAC Assignments & Live Redis/Pipeline Observability
![Admin RBAC and System Observability](docs/screenshots/05-admin-rbac-and-observability.jpg)

### 6. Self-Serve Isolated Practice Signup
![Create Practice Account](docs/screenshots/06-create-practice-account.jpg)

---

## Feature Highlights

- **Strict Multi-Tenant Isolation (`firm_id` + `client_workspace_id`)**:
  - Self-serve firm signup always creates a brand-new isolated practice tenant (`owner` role).
  - Server-side RBAC (`owner`, `admin`, `accountant`, `client_user`) enforced on every endpoint: files, page images, job statuses, extractions, exports, searches, chats, and citation links.
  - Switching client workspaces resets chat state immediately and isolates retrieval & cache keys.
- **Asynchronous Processing, Deduplication & Failure Recovery**:
  - Immediate `202 Accepted` upload response with stable `document_id` and `job_id`.
  - Granular tracking across external statuses (`QUEUED`, `PROCESSING`, `READY`, `FAILED`) and pipeline stages (`UPLOADED`, `EXTRACTING`, `EXTRACTED`, `INDEXING`, `READY`, `EXTRACTION_FAILED`, `INDEXING_FAILED`).
  - Per-workspace exact-byte SHA-256 deduplication (`uq_workspace_document_sha256`); same filename with different bytes is treated as a distinct document.
  - Bounded exponential-backoff retries (`max_retries=3`, `2s -> 4s -> 8s`), idempotent DB replacement transactions, Redis DLQ, and startup crash recovery.
- **Structure-Preserving Extraction & OCR Pipeline**:
  - Per-page classification (`native_pdf`, `ocr`, `hybrid_pdf_ocr`) supporting mixed digital + scanned PDFs.
  - OpenCV 0°/90°/180°/270° rotation detection (independent of EXIF), fine deskewing, CLAHE contrast enhancement, RapidOCR (PP-OCRv4 ONNX), chroma-isolated handwriting ink recovery, and explicit `ambiguous_region` (`needs_review`) flagging without guessing.
  - Table structure preservation across multi-page invoices and dense registers (173+ rows).
  - Structured invoice & credit-note extraction preserving missing cells as `null` (never `0`), separating supplier/distributor vs manufacturer vs buyer roles, and reporting arithmetic discrepancies (`TOTAL_MISMATCH`) with provenance rather than silently correcting them.
- **Hybrid Retrieval, Query Cache & Grounded Citations**:
  - Structure-aware chunking (section/clause boundaries, header-preserving table batches, handwritten annotations).
  - Hybrid BM25 + PostgreSQL Full-Text (`ts_rank_cd` GIN) + FastEmbed (`BAAI/bge-small-en-v1.5`) vector similarity + coverage reranking strictly over `READY` documents.
  - Tenant-isolated L1 Redis + L2 PostgreSQL query cache keyed by `(firm_id, client_workspace_id, document_scope, normalized_query, index_version, config_version)` — automatically invalidated whenever a workspace document becomes `READY`.
  - Honest no-answer behavior (`"Not found in the indexed documents."`) and conflict/override explanation across clauses and notices.

---

## Architecture Summary

- **Frontend**: Next.js 15 (App Router), TypeScript, Tailwind CSS (`frontend/`)
- **API**: FastAPI + Pydantic v2 + SQLAlchemy 2 (`backend/app/main.py`, `backend/app/routers/`)
- **Background Worker**: Standalone Python worker (`backend/app/worker.py`) consuming Redis queues (`backend/app/queue.py`) with per-tenant concurrency limits
- **Database**: PostgreSQL 16 (`backend/app/models.py`)
- **Object Storage**: Abstracted `StorageBackend` (`LocalStorageBackend` for dev, `S3StorageBackend` for S3/R2 in production)
- **Extraction & Retrieval**: PyMuPDF (`fitz`), `pdfplumber`, OpenCV, RapidOCR (`rapidocr-onnxruntime`), `rank-bm25`, FastEmbed (`BAAI/bge-small-en-v1.5`)
- **Optional LLM Synthesis**: Core deterministic grounded QA requires **no paid API key or GPU**. Optionally configure `LLM_PROVIDER=gemini|openai` and `LLM_API_KEY` to add LLM prose synthesis over the verified top-K retrieved citations.

See full design documents:
- [High-Level Design (`HLD/`)](HLD/README.md) — [Architecture](HLD/system-architecture.md), [Scaling & Reliability](HLD/scaling-and-reliability.md), [Security & Multi-Tenancy](HLD/security-and-multitenancy.md)
- [Low-Level Design (`LLD/`)](LLD/README.md) — [Data Model](LLD/data-model.md), [API Contracts](LLD/api-contracts.md), [Access Control](LLD/access-control.md), [Document Processing](LLD/document-processing.md), [Retrieval & Citations](LLD/retrieval-and-citations.md), [Retry & Dedup](LLD/retry-and-deduplication.md), [Cache Design](LLD/cache-design.md)
- [Evaluation Report (`EVALUATION.md`)](EVALUATION.md)

---

## Prerequisites

- **Option A (Recommended — One-Command Docker)**: Docker & Docker Compose
- **Option B (Local Native)**: Python 3.11+, Node.js 20+, PostgreSQL 16, Redis 7

---

## Quick Start (Docker Compose)

1. Copy environment config:
   ```bash
   cp .env.example .env
   ```
2. Start PostgreSQL, Redis, API, Worker, and Frontend:
   ```bash
   docker compose up --build -d
   ```
3. Seed demo tenants & process supplied fixtures through the real pipeline:
   ```bash
   docker compose exec api python -m app.seed --import-fixtures
   ```
4. Open `http://localhost:3000` (API docs at `http://localhost:8000/docs`).

---

## Local Setup (Without Docker)

```bash
# 1. Configure environment
cp .env.example .env

# 2. Ensure PostgreSQL 16 & Redis are running and database 'practicedesk' exists
createdb -U postgres practicedesk

# 3. Backend setup & seed
cd backend
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cd ..
PYTHONPATH=backend backend/.venv/bin/python -m app.seed --import-fixtures

# 4. Start API (terminal 1)
PYTHONPATH=backend backend/.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000

# 5. Start Worker (terminal 2)
PYTHONPATH=backend backend/.venv/bin/python -m app.worker

# 6. Start Frontend (terminal 3)
cd frontend && npm install && npm run dev
```

---

## Environment Variables

See [`.env.example`](.env.example) for all configuration options:

| Variable | Default | Purpose |
|---|---|---|
| `DATABASE_URL` | `postgresql+psycopg2://postgres:postgres@localhost:5432/practicedesk` | PostgreSQL connection string |
| `REDIS_URL` | `redis://localhost:6379/0` | Redis queue and L1 query cache |
| `JWT_SECRET_KEY` | *(replace in prod)* | HMAC-SHA256 JWT signing secret |
| `STORAGE_BACKEND` | `local` | `local` or `s3` (AWS S3 / Cloudflare R2 / MinIO) |
| `MAX_UPLOAD_SIZE_MB` | `25` | Max file size per upload |
| `MAX_PDFS_PER_WORKSPACE` | `50` | Max PDFs allowed per client workspace |
| `WORKER_MAX_RETRIES` | `3` | Bounded transient failure retry limit |
| `WORKER_PER_TENANT_CONCURRENCY` | `2` | Max concurrent worker jobs per firm |
| `LOW_MEMORY_MODE` | `false` | `true` enables ~389 MB peak RSS mode (Tesseract TSV + `TextRecognizer`-only + `potion-base-8M`) for 512 MB hosts |
| `OCR_CONFIDENCE_THRESHOLD` | `0.62` | Threshold below which OCR tokens flag `needs_review` |
| `CACHE_TTL_SECONDS` | `300` | Query cache TTL |
| `LLM_PROVIDER` / `LLM_API_KEY` | `none` / `""` | Optional Gemini or OpenAI synthesis (unused by default) |

---

## Automated Tests & Evaluation Commands

```bash
# Deterministic unit & integration test suite (13 tests covering tenancy, dedup, OCR, RAG, cache)
cd backend && PYTHONPATH=. .venv/bin/pytest -v tests/

# Live 13-check end-to-end evaluation against running API + Worker + Postgres + Redis
backend/.venv/bin/python backend/tests/run_evaluation.py
```

---

## Demo Accounts (Seeded by `app.seed`)

| Account | Email | Password | Access Scope |
|---|---|---|---|
| Firm A Owner (`Apex Accounting Partners`) | `owner.apex@practicedesk.demo` | `DemoApex!2026` | All 3 Firm A workspaces (`Juniper Transit`, `Meridian Venue Works`, `Cedar Fulfilment`) |
| Firm A Accountant (Priya) | `priya.apex@practicedesk.demo` | `DemoApex!2026` | Assigned ONLY to `Juniper Transit` and `Cedar Fulfilment` (`Meridian` denied) |
| Firm A Client User (Juniper) | `client.juniper@practicedesk.demo` | `DemoApex!2026` | Assigned ONLY to `Juniper Transit` |
| Firm B Owner (`Harborstone CPA Group`) | `owner.harbor@practicedesk.demo` | `DemoHarbor!2026` | Isolated Firm B workspace (`Harborstone Logistics`); zero access to Firm A |

---

## Reviewer Demo Walkthrough

1. **Extraction & Reconciliation**: Sign in as Firm A Owner -> select `Juniper Transit` -> open `Documents` -> click `02_timber_handwritten_scan.pdf` -> inspect `Structured Data` (24 items, `+75.00` `TOTAL_MISMATCH` warning), `Warnings & Notes` (`Recheck freight - hold for review`), and Evidence Viewer highlights. Upload `04_OCR_And_Recovery/03_scanned_invoice.png` to observe scanned OCR, `+10.00` discrepancy (`3,240` vs `3,250`), `'Recheck freight'`, and flagged illegible zig-zag stroke.
2. **Long Agreement & Honest No-Answer**: Switch workspace to `Cedar Fulfilment` -> open `Chat & Search` -> ask `"What is the claim deadline for a delayed temperature-controlled shipment? Does the service notice state a different deadline, or does the agreement supply it?"` -> observe Page 13 (`14 calendar days` Schedule C override) + Page 1 (`30 calendar days` Section 01) + Service Notice `CL-08` citations; click citation to view Page 13. Repeat the query to observe `CACHE HIT`. Ask `"What is the arbitration venue in New York?"` to observe `"Not found in the indexed documents."`.
3. **Async Processing, Deduplication & Broken PDF**: Create/open a test workspace -> upload `04_OCR_And_Recovery/corrupted_invoice_expected_failure.pdf` -> verify `FAILED` (`EXTRACTION_FAILED`) while existing `READY` documents remain searchable. Upload the same valid PNG/PDF twice -> verify `duplicate: true` with no duplicate search results.
4. **Tenant Isolation**: Sign in as `priya.apex@practicedesk.demo` -> verify `Meridian Venue Works` is hidden and direct access returns `403`. Sign in as `owner.harbor@practicedesk.demo` (Firm B) -> verify Firm A workspaces/documents/citations are completely isolated (`403`).

---

## Tools & Libraries Disclosed

- **FastAPI / Uvicorn / Pydantic / SQLAlchemy / Alembic-style schema init**: API & ORM layer
- **PyMuPDF (`fitz`) & `pdfplumber`**: Digital PDF text, bounding boxes, page rendering, and table extraction
- **OpenCV (`opencv-python-headless`) & `RapidOCR` (`rapidocr-onnxruntime`)**: CPU-only orientation detection, deskewing, CLAHE, and PaddleOCR PP-OCRv4 ONNX recognition
- **FastEmbed (`BAAI/bge-small-en-v1.5`) & `rank-bm25`**: Hybrid semantic + lexical retrieval
- **PostgreSQL 16 & Redis 7**: Multi-tenant persistence, FTS GIN index, fair job queue, DLQ, and L1/L2 cache
- **Next.js 15 / React 19 / TypeScript / Tailwind CSS / Lucide React**: Web UI
