# Scaling, Reliability & Capacity Planning

## 1. Production Scale Assumptions (Thousands of Accountants)

| Dimension | Target Assumption | Peak Burst Multiplier |
|---|---|---|
| Active accounting firms (tenants) | 1,000 independent firms | — |
| Active accountants & client users | 5,000 monthly active users (1,200 daily active) | 3x during tax filing week |
| Client workspaces per firm | 25 average (25,000 total workspaces) | Up to 50 PDFs/workspace active |
| Document inflow | 25,000 documents / day | 120 docs / minute during filing peaks |
| Average pages per document | 4 pages (mix: 1–2p invoices, 7p registers, 24p agreements) | ~100,000 pages / day |
| Average raw file size | 350 KB (plus ~150 KB/page rendered PNG for Evidence Viewer) | ~24 GB raw + PNG growth / day |
| Search & chat query traffic | 150 queries / minute steady | 450 queries / minute peak |
| Target upload HTTP latency | < 150 ms p95 (validation + persist + enqueue) | < 300 ms p95 |
| Target search/chat query latency | < 15 ms p95 (cache hit) / < 450 ms p95 (cache miss) | < 900 ms p95 |

## 2. Independent Horizontal Scaling

Each tier scales on a distinct resource bottleneck:

1. **Web / API Tier (Stateless FastAPI + Next.js)**: CPU-light, I/O-bound. Autoscale horizontally behind an HTTPS load balancer on CPU (>60%) or request latency (>300 ms). Zero local disk dependency once `STORAGE_BACKEND=s3`.
2. **Native Extraction & Indexing Workers**: Fast CPU (~50–250 ms/page for PyMuPDF + FastEmbed ONNX). Run as dedicated stateless worker replicas consuming lightweight jobs.
3. **OCR Worker Pool (Dedicated Heavy Pool)**: Scanned/rotated pages require ~1.5–4.0s/page on CPU. Isolate OCR-heavy queues (`ocr_jobs`) onto dedicated higher-vCPU compute nodes (or GPU ONNX execution providers at larger scale) so a batch of 50 scanned PDFs never delays fast native PDFs or API endpoints.
4. **Database Tier (PostgreSQL)**: Read replicas handle search/extraction inspection queries; primary handles transactional writes (`documents`, `document_jobs`, atomic index commits). At >5M chunks, partition `document_chunks` by `firm_id` hash and move dense vector search to `pgvector` HNSW indexes (or Qdrant filtered by `firm_id` + `client_workspace_id`).
5. **Object Storage (S3 / Cloudflare R2)**: Virtually unbounded durability; serves raw PDFs and rendered evidence PNGs via authenticated API proxy or short-lived pre-signed URLs.
6. **Redis Cluster**: Dedicated memory store for queues, retry ZSETs, per-tenant concurrency semaphores, and hot L1 query caches (`maxmemory-policy volatile-lru`).

## 3. Detecting Growing Backlogs & Slower Queries

Observable signals exposed via `/observability/metrics` and production Prometheus/OpenTelemetry collectors:

- **Queue Depth & Lag**: `ready_depth`, `processing_depth`, `retry_scheduled`, and `oldest_queued_job_age_seconds`. Alert when `ready_depth > 500` or `oldest_queued_job_age_seconds > 60s` -> triggers worker autoscaling.
- **Stage Latency Breakdown**: Separate histograms for `extraction_ms`, `ocr_ms`, and `indexing_ms` isolate whether slowness comes from PDF rendering, OCR inference, or DB writes.
- **Dead-Letter & Failure Rates**: Alert on `dlq_depth` increases or spikes in `INDEXING_FAILED` (system bug) vs `EXTRACTION_FAILED` (often malformed user uploads).
- **Query Path Signals**: `query_latency_ms` (p50/p95/p99) and `cache_hits / (cache_hits + cache_misses)` ratio. A sudden drop in cache hit ratio or p95 > 800 ms signals workspace chunk bloat or missing index coverage.

## 4. Preventing Noisy-Neighbor Monopolization

If Firm A uploads 500 scanned pages simultaneously, Firm B's single invoice must still process promptly:

1. **Per-Tenant Concurrency Cap**: Implemented in `queue.py` (`acquire_tenant_slot(firm_id, WORKER_PER_TENANT_CONCURRENCY)`). Each firm can occupy at most `K` (e.g., 2–4) active OCR worker slots concurrently; excess jobs requeue cleanly without blocking other firms.
2. **Weighted Fair Queues (Production Enhancement)**: Maintain per-firm Redis queues (`queue:firm:{firm_id}`) and schedule workers via Deficit Round-Robin (DRR) across active firms instead of a single FIFO list.
3. **Upload Rate Limits & Quotas**: Enforce per-workspace PDF limits (50 PDFs), max upload size (25 MB), and per-firm upload token buckets at the API gateway.

## 5. Dependency Slowness, Outages & Recovery

| Failure Mode | Protection Mechanism | Behavior |
|---|---|---|
| Corrupt / malformed PDF | `CorruptDocumentError` caught immediately | Transitions straight to `FAILED` (`EXTRACTION_FAILED`), zero retries, pushed to DLQ, queue continues |
| Transient OCR / storage / embedding timeout | Bounded retries (`max_retries=3`, exponential backoff `2s, 4s, 8s`) | Job moves to `retry_zset`; survives worker restart; after 3 attempts moves to `FAILED` + DLQ |
| Optional LLM API slow or unavailable | Strict 12s HTTP timeout + circuit breaker | Automatically falls back to deterministic grounded synthesis (`qa.py`) with zero loss of citations |
| Worker crash mid-job | `BRPOPLPUSH` processing list + startup reconciliation (`recover_orphaned_processing`) | Interrupted `PROCESSING` jobs reset to `QUEUED` and re-enqueued idempotently |
| Redis transient unavailability | DB persists all jobs/cache; `/health` reports `degraded` | Worker reconnects; DB L2 `query_cache` continues serving cached results |

## 6. Storage, Indexing & Cost Trade-Offs

- **CPU ONNX (`RapidOCR` + `FastEmbed bge-small-en-v1.5`) vs Cloud Vision/LLM APIs**: Local ONNX inference removes per-page API fees (\$0 variable inference cost at 100k pages/day saves thousands/month vs hosted VLM OCR) and preserves strict tenant data privacy. Trade-off: lower accuracy on heavy cursive handwriting compared to large multimodal models — mitigated by explicit low-confidence flagging (`needs_review`) and optional hybrid VLM escalation strictly for flagged regions.
- **Pre-rendered Evidence PNGs vs On-Demand PDF Rendering**: Storing 150-DPI PNGs per page adds ~150 KB/page to cheap object storage (\$0.023/GB-month on S3 / \$0.015 on R2) in exchange for instant Evidence Viewer loads and exact bbox coordinate alignment even on rotated scans.
- **In-DB Vector Storage vs Dedicated Vector DB**: Storing 384-d unit vectors in Postgres works seamlessly up to ~50k chunks/tenant with zero extra infrastructure. Beyond ~1M chunks globally, `pgvector` HNSW or Qdrant eliminates full-workspace vector scans while maintaining `firm_id` + `client_workspace_id` pre-filtering.
