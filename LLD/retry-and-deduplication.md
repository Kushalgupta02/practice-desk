# Retry, Idempotency & Deduplication (`backend/app/queue.py`, `worker.py`, `pipeline_runner.py`)

## 1. Job State Machine

```mermaid
stateDiagram-v2
    [*] --> QUEUED_UPLOADED : Valid Upload (202 Accepted)
    QUEUED_UPLOADED --> PROCESSING_EXTRACTING : Worker pops job
    PROCESSING_EXTRACTING --> PROCESSING_EXTRACTED : Native/OCR + Invoice parse OK
    PROCESSING_EXTRACTED --> PROCESSING_INDEXING : Chunks + Embeddings ready
    PROCESSING_INDEXING --> READY_READY : Atomic DB commit + bump index_version
    PROCESSING_EXTRACTING --> QUEUED_UPLOADED : Transient error (attempt < max_retries)
    PROCESSING_EXTRACTING --> FAILED_EXTRACTION_FAILED : CorruptDocumentError / retries exhausted
    PROCESSING_INDEXING --> FAILED_INDEXING_FAILED : DB / Embedding failure
```

- External `status`: `QUEUED`, `PROCESSING`, `READY`, `FAILED`.
- Granular `stage`: `UPLOADED`, `EXTRACTING`, `EXTRACTED`, `INDEXING`, `READY`, `EXTRACTION_FAILED`, `INDEXING_FAILED`.

## 2. Deduplication Rules

- On upload, compute `sha256` of raw uploaded bytes.
- Database enforces `UniqueConstraint("client_workspace_id", "sha256", name="uq_workspace_document_sha256")`.
- **Same bytes, same workspace** (even with different filename): returns `duplicate: true` pointing to existing `document_id`, increments `duplicate_count`, creates zero duplicate chunks or invoices.
- **Same filename, different bytes**: distinct `sha256` creates a new `Document` + `DocumentJob`.
- **Cross-workspace**: identical bytes uploaded to two different client workspaces are isolated per workspace.

## 3. Idempotent Processing & Bounded Retries

- Before committing extracted pages, fields, structured invoice, line items, and chunks, `process_document_job` runs `_clear_prior_document_outputs(db, doc.id)` inside the same SQLAlchemy transaction that transitions `status` to `READY` and increments `client_workspaces.index_version`.
- Re-running any job (`POST /documents/{id}/retry` or crash recovery) never duplicates rows or serves partial indexes.
- Transient failures (`TransientProcessingError`) retry up to `WORKER_MAX_RETRIES = 3` with exponential backoff (`base * 2^(attempt - 1)` = `2s, 4s, 8s`) via `practicedesk:jobs:retry` ZSET.
- Terminal errors (`CorruptDocumentError` or retry exhaustion) fail cleanly to `FAILED`, clear partial chunks, and push to `practicedesk:jobs:dlq` without blocking other jobs.
- **Restart Recovery**: On startup, `recover_unfinished_jobs_on_startup()` drains Redis `processing` list back to `ready` and resets any DB `PROCESSING` jobs to `QUEUED`.
