# Data Model (`backend/app/models.py`)

Practice Desk uses a normalized relational schema in PostgreSQL 16 (and supports SQLite in isolated unit tests).

## Entity Relationship Diagram

```mermaid
erDiagram
    Firm ||--o{ FirmMembership : has
    User ||--o{ FirmMembership : holds
    Firm ||--o{ ClientWorkspace : owns
    ClientWorkspace ||--o{ ClientAssignment : restricts
    User ||--o{ ClientAssignment : assigned_to
    ClientWorkspace ||--o{ Document : contains
    Document ||--o{ DocumentJob : processed_by
    Document ||--o{ DocumentPage : has_pages
    Document ||--o{ ExtractedField : emits
    Document ||--o| StructuredInvoice : parsed_as
    StructuredInvoice ||--o{ InvoiceLineItem : contains
    Document ||--o{ DocumentChunk : indexed_as
    ClientWorkspace ||--o{ ChatSession : scopes
    ChatSession ||--o{ ChatMessage : holds
    ChatMessage ||--o{ Citation : cites
    ClientWorkspace ||--o{ QueryCache : caches
```

## Key Tables & Constraints

| Table | Purpose | Critical Indexes & Constraints |
|---|---|---|
| `users` | Registered user accounts with Argon2 password hashes | `email` UNIQUE, indexed |
| `firms` | Top-level accounting practice tenant | `slug` UNIQUE |
| `firm_memberships` | Maps user -> firm with role (`owner`, `admin`, `accountant`, `client_user`) | `uq_firm_user_membership(firm_id, user_id)` |
| `client_workspaces` | Client workspace inside a firm; holds monotonic `index_version` | `uq_firm_workspace_name(firm_id, name)` |
| `client_assignments` | Explicit workspace grants for `accountant` and `client_user` roles | `uq_workspace_user_assignment(client_workspace_id, user_id)` |
| `documents` | Uploaded file metadata, SHA-256, `status`, granular `stage`, error info | `uq_workspace_document_sha256(client_workspace_id, sha256)`, `ix_doc_firm_ws_status` |
| `document_jobs` | Background execution state, attempt count, retry schedule, timings | `ix_job_firm_ws_status` |
| `document_pages` | 1-based page transcription, layout blocks, tables, rotation/skew metadata | `uq_doc_page_num(document_id, page_number)` |
| `extracted_fields` | Provenance-linked entities, warnings (`TOTAL_MISMATCH`), `handwritten_note`, `ambiguous_region` | `ix_field_doc_cat(document_id, category)` |
| `structured_invoices` | Typed invoice/credit note header + reconciliation flags (`has_total_mismatch`) | `document_id` UNIQUE |
| `invoice_line_items` | Preserved rows (`quantity`, `unit_price`, `amount` nullable — missing != 0) | `invoice_id` FK CASCADE |
| `document_chunks` | Structure-aware retrieval chunks + normalized 384-d embeddings | `uq_doc_chunk_idx(document_id, chunk_index)`, `ix_document_chunks_fts` (GIN FTS) |
| `chat_sessions`, `chat_messages`, `citations` | Tenant-scoped Q&A history and clickable bbox citations | Scoped by `(firm_id, client_workspace_id)` |
| `query_cache` | L2 cache entries keyed by SHA-256 of tenant + scope + query + `index_version` | `ix_qcache_scope_exp(firm_id, client_workspace_id, expires_at)` |
