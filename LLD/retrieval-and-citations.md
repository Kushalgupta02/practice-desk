# Retrieval, Grounded QA & Citations (`backend/app/pipeline/chunker.py`, `backend/app/retrieval/`)

## 1. Structure-Aware Chunking (`chunker.py`)

- **Section & Clause Grouping**: Detects numbered sections (`01. Scope...`, `13. Schedule C...`), subsections (`13.2 Operative requirement`), and document cards (`SUPPLIER`, `REGISTRANT PROFILE`, `INCIDENT INTAKE`), keeping each clause intact (`<= 950` chars) with its full parent section label and normalized bounding box.
- **Table Row-Group Chunking**: Groups table rows into batches of up to 12 rows while prepending the full table header row to every chunk so multi-page registers (173 rows across 7 pages) preserve column semantics on every hit.
- **Context Prefix & Neighboring Window**: Each chunk stores `context_prefix` (`Document | Page | Section`), and retrieval assembles `surrounding_context` from `[chunk_index - 1, chunk_index, chunk_index + 1]` without ever sending an entire 24-page agreement as prompt context.

## 2. Hybrid Retrieval & Reranking (`search.py`)

1. Strictly filters `Document.firm_id == firm_id`, `Document.client_workspace_id == workspace_id`, `Document.status == 'READY'` (plus optional `document_id`).
2. Computes **BM25Okapi** lexical scores preserving compound accounting tokens (`CT-205`, `REV-MVW-0563`, `05DEMOX0105A1ZX`) + **PostgreSQL `ts_rank_cd`** (`to_tsvector` GIN index) + **384-d cosine similarity** from `FastEmbed` (`BAAI/bge-small-en-v1.5`).
3. Combines via Reciprocal Rank Fusion (RRF) + explicit content-term coverage + bigram phrase overlap, mildly demoting non-normative `"Examples and scope"` boilerplate when substantive clauses match.

## 3. Grounded Synthesis, Conflict Awareness & No-Answer Gate (`qa.py`)

- **Evidence Sufficiency Gate (`_detect_evidence_sufficiency`)**: Refuses to guess if discriminating content terms have `< 50%` coverage across top hits or if both lexical and semantic signals fall below threshold -> returns `"Not found in the indexed documents."` (`no_answer=True`, `citations=[]`).
- **Role & Conflict Synthesis**: Combines typed `StructuredInvoice` / `ExtractedField` provenance with top retrieved passages. Automatically pulls cross-referenced rules (e.g., `"overrides Section 01"`) and highlights when a notice defers to an agreement or when a distributor GSTIN differs from a manufacturer registration.
- **Citation Verification**: Citations map directly to stored `DocumentChunk` / `ExtractedField` rows with `(document_id, document_name, page_number, section_title, snippet, surrounding_context, bbox)`.
