# Practice Desk — Low-Level Design (LLD)

Detailed module-level specifications, schemas, contracts, and state machines implemented in `backend/app/`.

## Contents

- [Data Model](data-model.md) — Normalized PostgreSQL schema, foreign keys, composite indexes, and uniqueness constraints.
- [API Contracts](api-contracts.md) — Endpoint specifications, auth rules, request/response schemas, and error codes.
- [Access Control](access-control.md) — Server-side firm and client-workspace RBAC verification logic (`backend/app/auth.py`).
- [Document Processing Pipeline](document-processing.md) — Page classification, preprocessing, OCR, table extraction, invoice parsing, and provenance.
- [Retrieval & Citations](retrieval-and-citations.md) — Structure-aware chunking, hybrid search, no-answer gating, and clickable bbox citations.
- [Retry & Deduplication](retry-and-deduplication.md) — Job state machine, SHA-256 deduplication, bounded exponential retries, and worker crash recovery.
- [Cache Design](cache-design.md) — Tenant-isolated L1 Redis + L2 PostgreSQL query cache and automatic `index_version` invalidation.
- [Upload-to-Search Sequence Diagram](diagrams/upload-to-search-sequence.mmd) — Mermaid sequence diagram from upload to searchable citation.
