# System Architecture

## Architectural Overview

Practice Desk is designed as a decoupled, multi-tenant document intelligence platform separating **stateless request handling**, **durable tenant-scoped persistence**, and **asynchronous CPU-bound document processing**.

```mermaid
flowchart LR
    subgraph ClientTier["Browser / Client Tier"]
        UI["Next.js Web UI<br/>(Firm & Client Context Bar)"]
    end

    subgraph APITier["Stateless Web / API Tier (FastAPI)"]
        AUTH["JWT Auth + RBAC Guard<br/>(firm_id + workspace_id check)"]
        UP["Upload API<br/>(MIME/Magic/Size + SHA-256 Dedup)"]
        RET["Hybrid Search & Grounded QA<br/>(READY-only filter + Citations)"]
        OBS["Health & Metrics API"]
    end

    subgraph TenantState["Tenant-Scoped Persistence & Cache"]
        PG[("PostgreSQL 16<br/>(Normalized Schema, FTS GIN,<br/>Structured Invoices, Chunks, Cache)")]
        OBJ[("Object Storage<br/>(Local FS dev / S3-R2 prod)<br/>firms/{firm_id}/workspaces/{ws_id}/")]
        RD[("Redis 7<br/>Fair Queues + Retry ZSET + DLQ<br/>+ L1 Tenant Query Cache")]
    end

    subgraph WorkerTier["Asynchronous Worker Pool"]
        WRK["Worker Coordinator<br/>(Per-Tenant Concurrency Cap)"]
        CLS["Page Classifier<br/>(Native vs Scanned vs Mixed)"]
        OCR["Preprocess & OCR Engine<br/>(OpenCV Deskew/Orient + RapidOCR)"]
        INV["Structured Parser &<br/>Math Reconciliation"]
        IDX["Structure-Aware Chunker +<br/>FastEmbed BGE-Small-v1.5"]
    end

    UI -->|HTTPS + Bearer JWT| AUTH
    AUTH --> UP
    AUTH --> RET
    AUTH --> OBS

    UP -->|1. Atomic Metadata + Dedup| PG
    UP -->|2. Raw Bytes| OBJ
    UP -->|3. Enqueue job_id| RD

    RD -->|4. Fair Pop| WRK
    WRK -->|Read Raw| OBJ
    WRK --> CLS
    CLS -->|Native PDF| INV
    CLS -->|Scanned / Mixed| OCR
    OCR -->|Upright PNG| OBJ
    OCR --> INV
    INV --> IDX
    IDX -->|Atomic Write + Bump index_version| PG

    RET -->|Check L1 Cache| RD
    RET -->|BM25 + FTS + Vector + Structured| PG
    RET -->|Stream Page PNG / Content| OBJ
```

## Tenant & Workspace Isolation Boundaries

1. **Authentication Boundary**: JWT tokens carry only user identity (`sub`, `email`). Active firm and workspace access are resolved server-side from `firm_memberships` and `client_assignments` on every API request.
2. **Logical Data Isolation**: Every tenant-owned table (`client_workspaces`, `documents`, `document_jobs`, `document_pages`, `extracted_fields`, `structured_invoices`, `invoice_line_items`, `document_chunks`, `chat_sessions`, `chat_messages`, `citations`, `query_cache`) stores both `firm_id` and `client_workspace_id` with composite indexes.
3. **Storage Isolation**: Object keys follow `firms/{firm_id}/workspaces/{workspace_id}/raw/{document_id}.{ext}` and `.../pages/{document_id}_p{page}.png`. Original user filenames never appear in filesystem/object keys, and content streaming passes exclusively through authorized API endpoints.
4. **Search & Cache Isolation**: Retrieval queries strictly filter `firm_id`, `client_workspace_id`, and `status = 'READY'`. Query cache keys hash `(firm_id, client_workspace_id, document_scope, normalized_query, index_version, config_version)` so neither cross-tenant leakage nor stale reads can occur.

## Extraction Strategy Across Document Types

- **Clean Digital PDFs**: Routed to `native_pdf` using PyMuPDF block/word extraction in reading order and geometric table reconstruction (handling both ruled and borderless zebra-striped registers like the 173-row GST export).
- **Scanned PDFs & Images**: Routed to `ocr`. OpenCV detects 0°/90°/180°/270° rotation without relying on EXIF, corrects fine tilt skew (±10°), normalizes illumination via CLAHE, runs RapidOCR (PP-OCRv4 ONNX), and applies chroma-isolated ink passes for overlapping handwritten notes while flagging illegible/low-confidence strokes as `ambiguous_region` (`needs_review`).
- **Mixed PDFs**: Classified **per page** (`native_pdf` on digital cover pages; `ocr` on scanned/handwritten attachments), preserving a unified 1-based page transcription and upright PNG evidence images.
- **Resource-Intensive Steps**: OCR and ONNX embeddings execute **exclusively inside asynchronous background workers**, never on HTTP upload paths. Failures are isolated per document and retried up to `WORKER_MAX_RETRIES` with exponential backoff before moving to the Dead Letter Queue (DLQ).
