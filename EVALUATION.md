# Practice Desk — Evaluation Report & Repeatable Checks

All checks below were executed against the live Practice Desk stack (FastAPI + Redis Background Worker + PostgreSQL 16 + FastEmbed ONNX + RapidOCR) using `backend/tests/run_evaluation.py` and verified deterministically via `pytest backend/tests/`.

## Repeatable Evaluation Matrix

| ID | Category | Input | Expected | Observed | Status | Notes |
|---|---|---|---|---|---|---|
| EVAL-01 | Extraction (Selectable PDF) | `01_Juniper_Transit/01_steel_tax_invoice.pdf` | Vendor `Northforge Steelworks`, 30 line items, total `112,406.80`, no mismatch | `Vendor=Northforge Steelworks, items=30, total=112406.8, mismatch=False` | PASS | Native PyMuPDF + word-cluster table parsing |
| EVAL-02 | Scanned OCR + Reconciliation | `01_Juniper_Transit/02_timber_handwritten_scan.pdf` | Invoice `CT-205`, 24 line items, `+75.00` discrepancy flagged, handwritten note captured | `inv=CT-205, items=24, mismatch=True, warnings={'TOTAL_MISMATCH', 'handwritten_note'}` | PASS | Computed `232,036.00 + 41,766.48 = 273,802.48` vs printed `273,877.48`; printed total preserved untouched |
| EVAL-03 | Mixed PDF + Handwriting/Ambiguity | `03_Cedar_Fulfilment/03_mixed_packet_handwritten_receiving_log.pdf` | Page 1 `native_pdf`, Page 2 `ocr`, 14 handwritten rows, struck-out mark flagged | `p1=native_pdf, p2=ocr, rows=14, ambiguous=1` | PASS | Struck-out scribble flagged as `AMBIGUOUS_OR_ILLEGIBLE_REGION` (`needs_review`) without guessing |
| EVAL-04 | Dense Table Structure | `02_Meridian_Venue_Works/04_GST_sectionwise_invoice_register.pdf` | 7 pages, `>=173` preserved 12-column rows | `pages=7, extracted_rows=180` | PASS | Captures B2B, CREDIT, AMEND, B2C sections including repeated continuation headers |
| EVAL-05 | Multi-Document Entity Retrieval | `[JUNIPER]` "Who supplied our steel stock, timber and safety shoes? What GSTIN is listed for the timber supplier?" | Identifies `Northforge Steelworks`, `CedarlineTimberCompany` (`05DEMOX0205T1ZX`), `Dockstep Industrial Footwear` + `Lockstep Footwear Works` | `citations=6, contains_all=True` | PASS | Distinguishes footwear seller vs manufacturer without inventing missing manufacturer GSTIN |
| EVAL-06 | Role Separation (Seller vs Manufacturer) | `[MERIDIAN]` "Who supplied our steel, who manufactured it, and what GSTIN belongs to the manufacturer?" | Separates `Rivetlane Metals Distribution` (`05DEMOX0071R1ZX`) from `Arcbeam Rolling Works` (`05DEMOX0105A1ZX`) with separate citations | `citations=10, separated=True` | PASS | Cites `01_steel_distributor_invoice.pdf` and `03_manufacturer_registration_scan.pdf` separately |
| EVAL-07 | Long Agreement (24p) + Precedence | `[CEDAR]` "What is the claim deadline for a delayed temperature-controlled shipment? Does the service notice state a different deadline, or does the agreement supply it?" | Finds Schedule C p.13 (`14 calendar days`) overriding Section 01 (`30 calendar days`) + cites Notice `CL-08` | `cited_pages=[1, 13, ...]` | PASS | Buried middle clause retrieved cleanly without sending entire 24-page agreement |
| EVAL-08 | Repeat-Query Cache Reuse | Repeat identical `[CEDAR]` deadline query | `CACHE HIT` with identical `cache_key` and lower latency | `cache_status=HIT, latency_ms=2.5 (vs 2.64 / 107.78 cold)` | PASS | Reused via Redis L1 / PostgreSQL L2 cache |
| EVAL-09 | Honest No-Answer | `[CEDAR]` "What is the arbitration venue and late payment interest rate in New York?" | `"Not found in the indexed documents."` (`no_answer=True`, 0 citations) | `no_answer=True, answer='Not found in the indexed documents.'` | PASS | Enforced via discriminating-term coverage gate |
| EVAL-10 | Access Isolation | Firm A Accountant Priya -> `MERIDIAN` (unassigned); Firm B Owner -> Firm A doc `NST-441` | HTTP `403` on both | `unassigned=403, cross_firm=403` | PASS | Direct URL & API attempts denied server-side |
| EVAL-11 | Rotated OCR + Exact-Byte Dedup | `04_OCR_And_Recovery/timber_invoice_handwritten_rotated.jpg` uploaded twice | 90-deg orientation corrected -> `READY`; 2nd upload deduplicated (`duplicate=True`) | `first=READY, dup=True, same_id=True` | PASS | Same `document_id` reused; no duplicate chunks |
| EVAL-12 | Corrupted File Isolation | `04_OCR_And_Recovery/corrupted_invoice_expected_failure.pdf` | `FAILED` at `EXTRACTION_FAILED` without disrupting queue or search | `status=FAILED, stage=EXTRACTION_FAILED` | PASS | Zero chunks written; unrelated jobs unaffected |
| EVAL-13 | Transient Retry + Cache Invalidation | `04_OCR_And_Recovery/03_scanned_invoice.png` with 1 simulated transient failure after cached miss | Auto-retry (`attempt=2`) -> `READY`; `index_version` bumps; stale cache invalidated (`MISS` -> `3,250.00`) | `attempt=2, before_hit=HIT, after=MISS, v=2->3` | PASS | Also detects `+10.00` discrepancy (`3,240` vs `3,250`), `'Recheck freight'`, and zig-zag scribble |
| EVAL-14 | Client Switch & Same-Filename New-Bytes | Automated `pytest` (`test_client_switch_isolation_and_distinct_steel_answers`, `test_exact_byte_dedup_vs_same_filename_different_bytes`) | Cross-workspace chat session rejected (`403`); same filename + new bytes creates distinct document | `13/13 pytest cases PASS` | PASS | Verified deterministically in isolated test suite |

## Live Application UI Verification Screenshots

Screenshots captured from the live Render deployment demonstrating end-to-end working workflows are committed under [`docs/screenshots/`](docs/screenshots/):

| View | File | Verified Behavior Shown |
|---|---|---|
| Practice Dashboard | [`01-practice-dashboard.jpg`](docs/screenshots/01-practice-dashboard.jpg) | Persistent tenant context banner (`Apex Accounting Partners` -> `Cedar Fulfilment`), index version (`v21`), READY/Processing/Failed counts |
| Client Workspaces | [`02-client-workspaces.jpg`](docs/screenshots/02-client-workspaces.jpg) | Multi-client isolation cards (`Cedar`, `Juniper`, `Meridian`) with independent document counts and index versions |
| Documents Pipeline | [`03-documents-pipeline.jpg`](docs/screenshots/03-documents-pipeline.jpg) | Batch upload controls, SHA-256 deduplication metadata, async pipeline stages, `Inspect` / `Retry` actions |
| Hybrid Search & Evidence Viewer | [`04-hybrid-search-and-evidence-viewer.jpg`](docs/screenshots/04-hybrid-search-and-evidence-viewer.jpg) | Hybrid lexical/semantic scoring, `CACHE MISS · 433.53 ms`, page 13 Schedule C retrieval in the 24-page agreement, and bounding-box highlight over rendered page image |
| Admin, RBAC & Observability | [`05-admin-rbac-and-observability.jpg`](docs/screenshots/05-admin-rbac-and-observability.jpg) | Role/workspace assignments (`owner`, `accountant`, `client_user`) alongside live Redis queue depths and `extraction_ms` / `indexing_ms` p95 metrics |
| Isolated Firm Signup | [`06-create-practice-account.jpg`](docs/screenshots/06-create-practice-account.jpg) | Self-serve isolated practice creation preventing cross-firm overlap |

## Reproducing Locally

```bash
# Unit & integration test suite (isolated temp DB + queue)
cd backend && PYTHONPATH=. .venv/bin/pytest -v tests/

# Live 13-check end-to-end evaluation against running API + Worker + Postgres + Redis
python backend/tests/run_evaluation.py
```

## Known Limitations & Next Improvements

1. **Cursive Handwriting & Merged OCR Tokens**: While RapidOCR PP-OCRv4 accurately reads clean handwriting and blue pen annotations (including overlapping ink recovered via chroma isolation), very tight cursive remarks such as `"3 damp"` on `03_mixed_packet_handwritten_receiving_log.pdf` page 2 can decode with lower confidence (`0.71`) and trigger `needs_review` (`ambiguous_region`), and occasional spaces between adjacent words in OCR lines collapse (`"CedarlineTimberCompany"`).
   - **Next improvement**: Route only low-confidence (`< 0.78`) cropped bounding regions to a dedicated handwriting recognizer (e.g., TrOCR / optional VLM region crop) while preserving deterministic OCR for full pages, and add character-gap spacing heuristics on merged tokens.
2. **In-Memory Dense Vector Scan vs `pgvector`**: Dense similarity currently loads workspace `READY` chunk embeddings (384-d in default mode, 256-d with `minishlab/potion-base-8M` in `LOW_MEMORY_MODE`) for NumPy dot-product scoring. That is sub-millisecond up to ~5,000 chunks/workspace but should migrate to `pgvector` HNSW indexes partitioned by `firm_id` for multi-million-chunk scale.
3. **Deterministic QA vs Conversational Paraphrasing**: Without an external `LLM_API_KEY`, answers use structured deterministic entity synthesis + extractive clause quoting, trading conversational prose fluency for zero hallucination risk and zero API cost. Setting `LLM_PROVIDER=gemini` or `openai` enables natural synthesis over the exact same verified top-K citations.
4. **Render Free-Tier Ephemeral Disk & Constrained Memory (`512 MB` / `0.1 vCPU`)**: The live free-tier Render deployment sets `LOW_MEMORY_MODE=true` (using Tesseract 5 single-threaded TSV + RapidOCR `TextRecognizer`-only crops + `potion-base-8M` embeddings at ~389 MB peak RSS) and stores uploaded binaries in ephemeral container `/app/storage` (`seed.py` auto-restores seeded demo fixture binaries on cold boot). For permanent production persistence of ad-hoc user uploads across container restarts, configure `STORAGE_BACKEND=s3` with AWS S3 or Cloudflare R2.
