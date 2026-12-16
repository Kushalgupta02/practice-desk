# Practice Desk — Requirements Checklist & Traceability Matrix

Source of truth: `UBI_SDE_Practice_Desk_Assignment.pdf` and `UBI_SDE_Dense_Demo_Fixtures/README.txt`.
See [FINAL_REQUIREMENTS_AUDIT.md](FINAL_REQUIREMENTS_AUDIT.md) for audited pass/partial statuses.

## 1. Multi-Tenancy, Auth & Workspaces (Weight: 20%)

| ID | Requirement | Implemented Component | Verified By |
|---|---|---|---|
| MT-01 | Accounting practice (`Firm`) is an isolated tenant; solo or multi-user firms supported | `firms`, `firm_memberships` tables (`backend/app/models.py`); `POST /auth/signup` (`backend/app/routers/auth_router.py`) | `test_auth_and_tenancy.py::test_signup_creates_isolated_firm_and_denies_existing_firms` |
| MT-02 | Signing up never grants access to another firm | Signup creates a brand-new `firm_id` and `owner` membership only | `test_auth_and_tenancy.py::test_signup_creates_isolated_firm_and_denies_existing_firms` |
| MT-03 | Roles: Owner/Admin, Accountant, Client User | `firm_memberships.role` (`owner`, `admin`, `accountant`, `client_user`) + `client_assignments` (`backend/app/auth.py`) | `test_auth_and_tenancy.py::test_role_and_workspace_boundaries_across_and_within_firms` |
| MT-04 | Owner/Admin creates client workspaces & assigns accountants/client users | `POST /firms/{id}/clients`, `POST /clients/{id}/assignments` (`clients_router.py`), UI `/clients` & `/admin` | `test_auth_and_tenancy.py::test_role_and_workspace_boundaries_across_and_within_firms` |
| MT-05 | Accountants switch only among assigned clients; Client User restricted to permitted workspace | Server-side dependency `require_workspace_access` (`backend/app/auth.py`) | `test_auth_and_tenancy.py::test_role_and_workspace_boundaries_across_and_within_firms` |
| MT-06 | Server enforces both `firm_id` and `client_workspace_id` on files, downloads, status, extraction, structured data, search, chat, exports, citations | Centralized authorization guards on every API route; direct unauthorized access returns HTTP 403/404 | `test_auth_and_tenancy.py::test_role_and_workspace_boundaries_across_and_within_firms`, `backend/tests/run_evaluation.py` (`EVAL-10`) |
| MT-07 | Seeded multi-firm demo data (Firm A: Juniper Transit, Meridian Venue Works, Cedar Fulfilment; Firm B: independent firm/client) | `backend/app/seed.py` seeds two firms, 4 workspaces, owner/accountant/client users | `backend/tests/run_evaluation.py` + live Render E2E |
| MT-08 | Active firm and client workspace obvious in UI; client switching clears chat & never leaks cache | Persistent context banner in `frontend/src/components/AppShell.tsx`; workspace switch tick resets `chat/page.tsx` state | `test_retrieval_cache_and_qa.py::test_client_switch_isolation_and_distinct_steel_answers` |
| MT-09 | Works on unfamiliar files/clients/vendors without hard-coded answers | Generic parser, OCR, chunker, hybrid search & grounded QA; zero fixture answers in production code | `test_upload_dedup_and_jobs.py::test_cross_tenant_concurrency_firm_b_unaffected_while_firm_a_queued` + live ad-hoc scan upload |

## 2. Upload, Background Processing, Reliability & Scale (Weight: 25%)

| ID | Requirement | Implemented Component | Verified By |
|---|---|---|---|
| BG-01 | Support PDF, PNG, JPEG; batches; up to 50 PDFs per client workspace; document input limits | `POST /clients/{id}/documents` (`documents_router.py`, `classifier.py`); validates MIME, magic bytes, extension, 25 MB, 50 PDFs/workspace | `test_upload_dedup_and_jobs.py::test_upload_validation_and_limits` |
| BG-02 | Immediate acknowledgement with stable `document_id` and `job_id` without blocking HTTP on OCR/indexing | Persisted to storage + `documents` & `document_jobs` committed + enqueued to Redis (`202 Accepted`) | `test_upload_dedup_and_jobs.py::test_async_ready_only_search_and_corrupt_pdf_isolation` |
| BG-03 | Statuses (`QUEUED`, `PROCESSING`, `READY`, `FAILED`) and granular stages distinguishing extraction vs indexing failure | `status` + `stage` (`UPLOADED`, `EXTRACTING`, `EXTRACTED`, `INDEXING`, `READY`, `EXTRACTION_FAILED`, `INDEXING_FAILED`) | `test_upload_dedup_and_jobs.py::test_async_ready_only_search_and_corrupt_pdf_isolation` |
| BG-04 | Existing `READY` documents remain searchable while another document (same or other firm) is processing | Search/chat filters strictly `documents.status = 'READY'`; new chunks committed atomically upon reaching `READY` | `test_upload_dedup_and_jobs.py::test_async_ready_only_search_and_corrupt_pdf_isolation`, `test_cross_tenant_concurrency_firm_b_unaffected_while_firm_a_queued` |
| BG-05 | Exact-byte SHA-256 deduplication scoped to `(firm_id, client_workspace_id)`; same filename + different bytes treated as distinct | Unique constraint `uq_workspace_document_sha256`; returns `duplicate: true` with existing `document_id` | `test_upload_dedup_and_jobs.py::test_exact_byte_dedup_vs_same_filename_different_bytes` |
| BG-06 | Idempotent worker retries (no duplicate pages, fields, invoices, chunks, embeddings) | `_clear_prior_document_outputs` atomic transaction before committing `READY` (`pipeline_runner.py`) | `test_upload_dedup_and_jobs.py::test_transient_failure_bounded_retry_and_idempotency` |
| BG-07 | Corrupt/broken PDF fails cleanly without blocking queue or becoming searchable | Transitions to `FAILED` (`EXTRACTION_FAILED`), stores error message, zero searchable chunks | `test_upload_dedup_and_jobs.py::test_async_ready_only_search_and_corrupt_pdf_isolation` |
| BG-08 | Bounded retries with exponential backoff for transient failures + safe manual retry (`POST /documents/{id}/retry`) | Max 3 retries with backoff (`2s, 4s, 8s`), simulated failure test hook, Redis DLQ & crash recovery (`worker.py`, `queue.py`) | `test_upload_dedup_and_jobs.py::test_transient_failure_bounded_retry_and_idempotency` |
| BG-09 | HLD scale design for thousands of accountants across independent firms | `HLD/` docs covering assumptions, independent scaling, backlog signals, fair tenant OCR limits, circuit breakers, cost trade-offs | `HLD/scaling-and-reliability.md` |

## 3. Extraction, Tables, Handwriting & Provenance (Weight: 20%)

| ID | Requirement | Implemented Component | Verified By |
|---|---|---|---|
| EX-01 | Page-by-page transcription in reading order (`1`-based `page_number`) | `document_pages` stores ordered blocks + full page transcription + normalized bbox coordinates (`extractor.py`) | `test_extraction_and_ocr.py::test_selectable_invoice_credit_note_and_missing_not_zero` |
| EX-02 | Clean digital PDFs, dense tables, scanned PDFs/images, mixed digital+scanned PDFs, rotated images | `classifier.py`, `preprocess.py` (0/90/180/270 orientation + deskew + CLAHE), `ocr.py` (RapidOCR + low-memory Tesseract/TextRecognizer mode) | `test_extraction_and_ocr.py::test_rotated_jpeg_and_mixed_pdf_and_dense_register` |
| EX-03 | Dense tables preserve column headers, rows, totals, multi-page invoices, 173-row GST register | `pdfplumber` coordinate table extractor + OCR row/column clustering (`extractor.py`, `ocr.py`) | `test_extraction_and_ocr.py::test_rotated_jpeg_and_mixed_pdf_and_dense_register` |
| EX-04 | Handwritten annotations recognized when legible; ambiguous/illegible/struck-out regions flagged (`needs_review`, `ambiguous_region`), never guessed | Ink chroma isolation + confidence gating + `AMBIGUOUS_OR_ILLEGIBLE_REGION` alerts (`preprocess.py`, `ocr.py`) | `test_extraction_and_ocr.py::test_scanned_invoice_mismatch_handwriting_and_ambiguous_region` |
| EX-05 | Structured invoice fields (`vendor`, `invoice_number`, `date`, `currency`, `line_items`, `total`, `gstin`, `manufacturer`, `buyer`, `original_invoice_ref`); missing != 0 | `invoice_parser.py` preserves `None` (`null`) for blank cells across invoices & credit notes | `test_extraction_and_ocr.py::test_selectable_invoice_credit_note_and_missing_not_zero` |
| EX-06 | Arithmetic reconciliation check & warning (do not silently correct mismatches) | Compares line-item sum + tax vs printed total; flags `TOTAL_MISMATCH` warning with provenance | `test_extraction_and_ocr.py::test_scanned_invoice_mismatch_handwriting_and_ambiguous_region` |
| EX-07 | Full provenance (`document_id`, `page_number`, `bbox`, `text_anchor`, `confidence`, `extraction_method`) + JSON API & export | `extracted_fields`, `structured_invoices`, `GET /documents/{id}/extraction`, `GET /documents/{id}/export` | `test_extraction_and_ocr.py::test_selectable_invoice_credit_note_and_missing_not_zero` |

## 4. Retrieval, Evidence-Backed Chat, No-Answer & Caching (Weight: 15%)

| ID | Requirement | Implemented Component | Verified By |
|---|---|---|---|
| IR-01 | Hybrid retrieval only over `READY` documents in `(firm_id, client_workspace_id)` (1 doc or all ready docs) | `chunker.py` + `search.py` (PostgreSQL FTS + BM25 + `fastembed` cosine + RRF/reranker) | `test_retrieval_cache_and_qa.py::test_long_agreement_retrieval_conflict_and_honest_no_answer` |
| IR-02 | Finds clause buried in middle of 24-page agreement even when page 1 uses similar terms | Section-aware clause chunking + multi-term coverage & section-override reranking (`chunker.py`, `search.py`) | `test_retrieval_cache_and_qa.py::test_long_agreement_retrieval_conflict_and_honest_no_answer` |
| IR-03 | Honest no-answer behavior (`"Not found in the indexed documents."`) | Discriminating-term & evidence sufficiency gate (`qa.py`) | `test_retrieval_cache_and_qa.py::test_long_agreement_retrieval_conflict_and_honest_no_answer` |
| IR-04 | Separates bill-to, seller/supplier, distributor, manufacturer, GST registrant; shows conflicts/amendments with separate citations | Role-typed entity provenance + multi-citation comparison (`qa.py`) | `test_retrieval_cache_and_qa.py::test_client_switch_isolation_and_distinct_steel_answers` |
| IR-05 | Clickable citations opening original document/page + highlighted evidence region | `Citation` bbox & page coordinates -> `frontend/src/components/EvidenceViewer.tsx` | `test_retrieval_cache_and_qa.py` + live API verification |
| IR-06 | Query reuse / cache scoped to `(firm_id, client_workspace_id, doc_scope, normalized_query, index_version, config_version)` with TTL/size bounds & hit/miss visibility | `cache.py` (L1 Redis + L2 Postgres `query_cache`); bumps `index_version` when any doc reaches `READY` | `test_retrieval_cache_and_qa.py::test_cache_invalidation_after_new_document_ready` |

## 5. UI, Security, Docs, Tests & Deployment (Weight: 20%)

| ID | Requirement | Implemented Component | Verified By |
|---|---|---|---|
| OP-01 | Reviewer-friendly UI: Login/Signup, Dashboard, Clients, Documents, Extraction Inspector, Chat/Search, Evidence Viewer, Admin/Members | Next.js 15 App Router + TypeScript + Tailwind CSS (`frontend/src/app/`) | `npm run lint`, `npm run build`, live HTTP `200` on all 6 routes |
| OP-02 | Security: password hashing, JWT auth, input validation, sanitized filenames, no secrets in repo, `.env.example`, tenant-safe logs, parameterized ORM | PBKDF2-SHA256 / Argon2 hashing, HMAC JWT, UUID storage keys, SQLAlchemy bound params | Secret scan + RBAC test suite |
| OP-03 | Observability: structured logs + queue depth, job counts, OCR/indexing duration, query latency, cache hit/miss, failure counters | `logging_utils.py` + `GET /observability/metrics` + Admin dashboard cards | `GET /health` + Admin dashboard |
| OP-04 | `HLD/`, `LLD/`, `EVALUATION.md`, `README.md`, `FINAL_REQUIREMENTS_AUDIT.md`, `docker-compose.yml` | Complete documentation with Mermaid diagrams & 14 repeatable evaluation checks | Doc & Docker build verification |
| OP-05 | Live working deployed URL & public GitHub repo with exact commit SHA | Render live stack (`practice-desk-web.onrender.com`, `practice-desk-api.onrender.com`) + GitHub repo | Live deployment verification |
