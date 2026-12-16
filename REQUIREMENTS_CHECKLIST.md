# Practice Desk — Requirements Checklist & Traceability Matrix

Source of truth: `UBI_SDE_Practice_Desk_Assignment.pdf` and `UBI_SDE_Dense_Demo_Fixtures/README.txt`.

## 1. Multi-Tenancy, Auth & Workspaces (Weight: 20%)

| ID | Requirement | Planned Implementation | Planned Verification |
|---|---|---|---|
| MT-01 | Accounting practice (`Firm`) is an isolated tenant; solo or multi-user firms supported | `firms`, `firm_memberships` tables; self-serve signup creates new isolated firm by default | `test_auth_and_tenancy.py::test_signup_creates_isolated_firm` |
| MT-02 | Signing up never grants access to another firm | Signup generates a brand-new `firm_id` and `owner` membership only | `test_auth_and_tenancy.py::test_signup_cannot_access_existing_firms` |
| MT-03 | Roles: Owner/Admin, Accountant, Client User | `firm_memberships.role` (`owner`, `admin`, `accountant`, `client_user`) + `client_assignments` | `test_auth_and_tenancy.py::test_role_based_permissions` |
| MT-04 | Owner/Admin creates client workspaces & assigns accountants/client users | `POST /clients`, `POST /clients/{id}/assignments`, UI `/clients` & `/admin` | `test_auth_and_tenancy.py::test_client_creation_and_assignment` |
| MT-05 | Accountants switch only among assigned clients; Client User restricted to permitted workspace | Server-side dependency `require_workspace_access(user, firm_id, client_workspace_id)` | `test_auth_and_tenancy.py::test_unassigned_same_firm_denied` |
| MT-06 | Server enforces both `firm_id` and `client_workspace_id` on files, downloads, status, extraction, structured data, search, chat, exports, citations | Centralized authorization guard on every API route; direct URL manipulation returns 403/404 without leaking existence | `test_auth_and_tenancy.py::test_cross_firm_all_endpoints_denied` |
| MT-07 | Seeded multi-firm demo data (Firm A: Juniper Transit, Meridian Venue Works, Cedar Fulfilment; Firm B: independent firm/client) | `backend/app/seed.py` seeds two firms, 4 workspaces, owner/accountant/client users | `test_eval_suite.py` + live E2E |
| MT-08 | Active firm and client workspace extremely obvious in UI; client switching clears chat & never leaks cache | Persistent context banner in `AppShell.tsx`; client state resets chat session + server scopes chat & cache by `(firm_id, client_workspace_id)` | `test_retrieval_cache_and_qa.py::test_client_switch_isolation` |
| MT-09 | Works on unfamiliar files/clients/vendors without hard-coded answers | Generic parser, OCR, chunker, hybrid search & grounded QA; zero fixture answers in code | Tested with synthetic novel invoice & agreement in automated tests |

## 2. Upload, Background Processing, Reliability & Scale (Weight: 25%)

| ID | Requirement | Planned Implementation | Planned Verification |
|---|---|---|---|
| BG-01 | Support PDF, PNG, JPEG; batches; up to 50 PDFs per client workspace; document input limits | `POST /clients/{id}/documents` (single & batch multipart); validates MIME, magic bytes, extension, max 25 MB, max 50 PDFs/workspace | `test_upload_dedup_and_jobs.py::test_upload_validation_and_limits` |
| BG-02 | Immediate acknowledgement with stable `document_id` and `job_id` without blocking HTTP on OCR/indexing | File persisted to storage + `documents` & `document_jobs` committed + pushed to Redis queue (`202 Accepted`) | `test_upload_dedup_and_jobs.py::test_async_upload_returns_immediately` |
| BG-03 | Statuses (`QUEUED`, `PROCESSING`, `READY`, `FAILED`) and granular stages distinguishing extraction vs indexing failure | `status` + `stage` (`UPLOADED`, `EXTRACTING`, `EXTRACTED`, `INDEXING`, `READY`, `EXTRACTION_FAILED`, `INDEXING_FAILED`) | `test_upload_dedup_and_jobs.py::test_job_state_transitions` |
| BG-04 | Existing `READY` documents remain searchable while another document (same or other firm) is processing | Search/chat filters strictly `documents.status = 'READY'`; new chunks/index committed atomically only upon reaching `READY` | `test_upload_dedup_and_jobs.py::test_ready_searchable_during_processing` |
| BG-05 | Exact-byte SHA-256 deduplication scoped to `(firm_id, client_workspace_id)`; same filename + different bytes treated as distinct | Unique constraint `uq_workspace_sha256` on `(client_workspace_id, sha256)`; returns `duplicate: true` with existing `document_id` | `test_upload_dedup_and_jobs.py::test_exact_byte_dedup_vs_same_filename` |
| BG-06 | Idempotent worker retries (no duplicate pages, fields, invoices, chunks, embeddings) | Atomic DB transaction deletes prior partial outputs for `document_id` or upserts before setting `READY` | `test_upload_dedup_and_jobs.py::test_retry_idempotency` |
| BG-07 | Corrupt/broken PDF fails cleanly without blocking queue or becoming searchable | `corrupted_invoice_expected_failure.pdf` transitions to `FAILED` (`EXTRACTION_FAILED`), stores error, zero searchable chunks | `test_upload_dedup_and_jobs.py::test_corrupt_pdf_fails_cleanly` |
| BG-08 | Bounded retries with exponential backoff for transient failures + safe manual retry (`POST /documents/{id}/retry`) | Max 3 retries with backoff (`2s, 4s, 8s`); transient failure simulation hook + dead-letter logging; state persisted in Postgres | `test_upload_dedup_and_jobs.py::test_simulated_transient_failure_and_recovery` |
| BG-09 | HLD scale design for thousands of accountants across independent firms | `HLD/` docs covering assumptions, independent scaling, backlog/latency signals, fair tenant OCR limits, circuit breakers, cost trade-offs | `HLD/` review |

## 3. Extraction, Tables, Handwriting & Provenance (Weight: 20%)

| ID | Requirement | Planned Implementation | Planned Verification |
|---|---|---|---|
| EX-01 | Page-by-page transcription in reading order (`1`-based `page_number`) | `document_pages` stores ordered blocks + full page transcription + normalized bbox coordinates | `test_extraction_and_ocr.py::test_page_transcription_reading_order` |
| EX-02 | Clean digital PDFs, dense tables, scanned PDFs/images, mixed digital+scanned PDFs, rotated images | `classifier.py` routes per-page: native `PyMuPDF`+`pdfplumber` vs `preprocess.py` (0/90/180/270 orientation + deskew + CLAHE) + `RapidOCR` | `test_extraction_and_ocr.py::test_rotated_and_mixed_pdf` |
| EX-03 | Dense tables preserve column headers, rows, totals, multi-page invoices, 173-row GST register | `pdfplumber` grid/coordinate table extractor + OCR row-y/col-x clustering for scanned tables | `test_extraction_and_ocr.py::test_dense_tables_and_gst_register` |
| EX-04 | Handwritten annotations recognized when legible; ambiguous/illegible/struck-out regions flagged (`needs_review`, `ambiguous_region`), never guessed | Handwriting/ink region detector + OCR confidence gating; non-OCR ink clusters emitted as `ambiguous_region` warnings with crop/bbox | `test_extraction_and_ocr.py::test_handwriting_and_illegible_flagging` |
| EX-05 | Structured invoice fields (`vendor`, `invoice_number`, `date`, `currency`, `line_items`, `total`, `gstin`, `manufacturer`, `buyer`, `original_invoice_ref`); missing != 0 | `invoice_parser.py` extracts fields preserving `None` for missing values; handles invoices & credit notes | `test_extraction_and_ocr.py::test_invoice_and_credit_note_extraction` |
| EX-06 | Arithmetic reconciliation check & warning (do not silently correct mismatches) | Computes line-item taxable sum + tax vs printed total; flags discrepancy as `TOTAL_MISMATCH` warning | `test_extraction_and_ocr.py::test_total_mismatch_warning` |
| EX-07 | Full provenance (`document_id`, `page_number`, `bbox`, `text_anchor`, `confidence`, `extraction_method`) + JSON API & export | `extracted_fields` + `invoice_records` + `GET /documents/{id}/extraction` + `GET /documents/{id}/export` | `test_extraction_and_ocr.py::test_provenance_and_json_export` |

## 4. Retrieval, Evidence-Backed Chat, No-Answer & Caching (Weight: 15%)

| ID | Requirement | Planned Implementation | Planned Verification |
|---|---|---|---|
| IR-01 | Hybrid retrieval only over `READY` documents in `(firm_id, client_workspace_id)` (1 doc or all ready docs) | Structure/clause/table chunker + Postgres FTS + BM25 + `fastembed` (`bge-small-en-v1.5`) vector cosine + RRF/reranker | `test_retrieval_cache_and_qa.py::test_hybrid_search_ready_only` |
| IR-02 | Finds clause buried in middle of 24-page agreement even when page 1 uses similar terms | Section-aware clause chunking + multi-term query coverage + exact phrase & section-override reranking; never sends full agreement | `test_retrieval_cache_and_qa.py::test_long_agreement_middle_clause` |
| IR-03 | Honest no-answer behavior (`"Not found in the indexed documents."`) | Strict evidence sufficiency & entity/term coverage gate; refuses unsupported answers | `test_retrieval_cache_and_qa.py::test_honest_no_answer` |
| IR-04 | Separates bill-to, seller/supplier, distributor, manufacturer, GST registrant; shows conflicts/amendments with separate citations | Role-typed entity provenance + multi-citation comparison showing conflicts/overrides (e.g. Schedule C vs Section 01; Distributor vs Manufacturer) | `test_retrieval_cache_and_qa.py::test_role_separation_and_conflicts` |
| IR-05 | Clickable citations opening original document/page + highlighted evidence region | `Citation` records include `document_id`, `page_number`, `bbox`, `snippet`, `section`; UI opens `EvidenceViewer` with bbox highlight | Browser E2E + API test |
| IR-06 | Query reuse / cache scoped to `(firm_id, client_workspace_id, doc_scope, normalized_query, index_version, config_version)` with TTL/size bounds & hit/miss visibility | `cache.py` (Redis + DB `query_cache` table); bumps `client_workspaces.index_version` when any doc reaches `READY` | `test_retrieval_cache_and_qa.py::test_cache_hit_and_invalidation` |

## 5. UI, Security, Docs, Tests & Deployment (Weight: 20%)

| ID | Requirement | Planned Implementation | Planned Verification |
|---|---|---|---|
| OP-01 | Reviewer-friendly UI: Login/Signup, Dashboard, Clients, Documents, Extraction Inspector, Chat/Search, Evidence Viewer, Admin/Members | Next.js App Router + TypeScript + Tailwind CSS | Browser E2E test |
| OP-02 | Security: password hashing, JWT auth, input validation, sanitized filenames, no secrets in repo, `.env.example`, tenant-safe logs, parameterized ORM | Argon2/PBKDF2 hashing, HMAC JWT, UUID storage keys, SQLAlchemy bound params | Security audit + tests |
| OP-03 | Observability: structured logs + queue depth, job counts, OCR/indexing duration, query latency, cache hit/miss, failure counters | `logging_utils.py` + `GET /observability/metrics` + Admin dashboard cards | `test_observability` + UI |
| OP-04 | `HLD/`, `LLD/`, `EVALUATION.md`, `README.md`, `FINAL_REQUIREMENTS_AUDIT.md`, `docker-compose.yml` | Complete documentation with Mermaid diagrams & >=14 repeatable checks | Doc & Docker validation |
| OP-05 | Live working deployed URL & public GitHub repo with exact commit SHA | Deploy live stack + verify live endpoints/UI + commit & tag cleanly | Live URL verification |
