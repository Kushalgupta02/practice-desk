"""Hybrid retrieval engine (BM25 + PostgreSQL FTS + FastEmbed cosine + accounting reranker) scoped to READY docs."""

from dataclasses import dataclass
import math
import re
from typing import Dict, List, Optional, Tuple

import numpy as np
from rank_bm25 import BM25Okapi
from sqlalchemy import text as sql_text
from sqlalchemy.orm import Session

from app.models import Document, DocumentChunk
from app.retrieval.embeddings import embed_query

_STOPWORDS = {
    "a", "an", "and", "are", "as", "at", "be", "belongs", "by", "can", "did", "do", "does",
    "for", "from", "has", "have", "how", "in", "is", "it", "its", "listed", "me", "of",
    "on", "or", "our", "state", "supply", "supplied", "that", "the", "their", "them",
    "there", "these", "this", "to", "us", "was", "we", "were", "what", "when", "where",
    "which", "who", "whose", "will", "with",
}

_TOKEN_RE = re.compile(r"[a-z0-9]+(?:[-_/][a-z0-9]+)*")


def normalize_query(query: str) -> str:
    """Normalize query text for deterministic cache keys."""
    return " ".join((query or "").strip().lower().split())


def tokenize(text: str) -> List[str]:
    """Tokenize preserving compound accounting identifiers (CT-205, 05DEMOX...) and sub-parts."""
    raw_tokens = _TOKEN_RE.findall((text or "").lower())
    out: List[str] = []
    for tok in raw_tokens:
        out.append(tok)
        if "-" in tok or "_" in tok or "/" in tok:
            for part in re.split(r"[-_/]", tok):
                if len(part) >= 2:
                    out.append(part)
    return out


def extract_content_terms(query: str) -> List[str]:
    """Extract non-stopword query terms for coverage and no-answer gating."""
    seen = set()
    terms: List[str] = []
    for tok in _TOKEN_RE.findall((query or "").lower()):
        if tok in _STOPWORDS or len(tok) < 2:
            continue
        if tok not in seen:
            seen.add(tok)
            terms.append(tok)
    return terms


@dataclass
class RetrievedChunk:
    chunk_id: str
    document_id: str
    document_name: str
    document_type: str
    chunk_index: int
    page_number: int
    section_title: Optional[str]
    chunk_type: str
    text: str
    surrounding_context: str
    bbox: Optional[List[float]]
    score: float
    lexical_score: float
    semantic_score: float
    term_coverage: float


def hybrid_search(
    db: Session,
    firm_id: str,
    workspace_id: str,
    query: str,
    document_id: Optional[str] = None,
    top_k: int = 8,
) -> List[RetrievedChunk]:
    """
    Search strictly across READY documents in (firm_id, workspace_id).
    Combines BM25, Postgres FTS (when on PostgreSQL), dense cosine similarity, and clause reranking.
    """
    q = (
        db.query(DocumentChunk, Document)
        .join(Document, DocumentChunk.document_id == Document.id)
        .filter(
            Document.firm_id == firm_id,
            Document.client_workspace_id == workspace_id,
            DocumentChunk.firm_id == firm_id,
            DocumentChunk.client_workspace_id == workspace_id,
            Document.status == "READY",
        )
    )
    if document_id:
        q = q.filter(Document.id == document_id)

    rows: List[Tuple[DocumentChunk, Document]] = q.order_by(Document.id, DocumentChunk.chunk_index).all()
    if not rows:
        return []

    # Build neighbor context map (doc_id, chunk_index) -> text
    neighbor_map: Dict[Tuple[str, int], str] = {
        (c.document_id, c.chunk_index): c.text for c, _ in rows
    }

    # 1. Lexical BM25 scores
    corpus_tokens = [
        tokenize(f"{d.original_filename} {c.section_title or ''} {c.text}") for c, d in rows
    ]
    bm25 = BM25Okapi(corpus_tokens)
    q_tokens = tokenize(query)
    bm25_raw = bm25.get_scores(q_tokens) if q_tokens else np.zeros(len(rows), dtype=np.float64)
    max_bm25 = float(np.max(bm25_raw)) if len(bm25_raw) > 0 else 0.0
    bm25_norm = (bm25_raw / max_bm25) if max_bm25 > 0 else np.zeros_like(bm25_raw)

    # 2. Optional PostgreSQL FTS rank boost
    fts_scores: Dict[str, float] = {}
    if db.bind is not None and db.bind.dialect.name == "postgresql":
        try:
            fts_sql = sql_text(
                """
                SELECT dc.id,
                       ts_rank_cd(
                           to_tsvector('english', coalesce(dc.section_title, '') || ' ' || dc.text),
                           plainto_tsquery('english', :q)
                       ) AS rnk
                FROM document_chunks dc
                JOIN documents d ON d.id = dc.document_id
                WHERE d.firm_id = :firm_id
                  AND d.client_workspace_id = :ws_id
                  AND d.status = 'READY'
                  AND (:doc_id IS NULL OR d.id = :doc_id)
                  AND to_tsvector('english', coalesce(dc.section_title, '') || ' ' || dc.text)
                      @@ plainto_tsquery('english', :q)
                """
            )
            for r in db.execute(
                fts_sql,
                {"q": query, "firm_id": firm_id, "ws_id": workspace_id, "doc_id": document_id},
            ):
                fts_scores[str(r[0])] = float(r[1])
        except Exception:
            fts_scores = {}

    # 3. Dense semantic cosine similarity
    q_vec = np.asarray(embed_query(query), dtype=np.float32)
    sem_raw = np.zeros(len(rows), dtype=np.float64)
    if q_vec.size > 0:
        for i, (chunk, _) in enumerate(rows):
            if chunk.embedding_json:
                vec = np.asarray(chunk.embedding_json, dtype=np.float32)
                if vec.shape == q_vec.shape:
                    sem_raw[i] = float(np.dot(q_vec, vec))

    # Rank indices for Reciprocal Rank Fusion (RRF)
    bm25_order = np.argsort(-bm25_raw)
    sem_order = np.argsort(-sem_raw)
    bm25_rank = {int(idx): rank for rank, idx in enumerate(bm25_order)}
    sem_rank = {int(idx): rank for rank, idx in enumerate(sem_order)}

    content_terms = extract_content_terms(query)
    # Build contiguous bigrams from content terms for phrase matching
    bigrams = [f"{content_terms[i]} {content_terms[i+1]}" for i in range(len(content_terms) - 1)]

    scored: List[Tuple[float, RetrievedChunk]] = []
    for i, (chunk, doc) in enumerate(rows):
        haystack = f"{doc.original_filename} {chunk.section_title or ''} {chunk.text}".lower()
        hay_tokens = set(tokenize(haystack))
        matched_terms = sum(
            1 for t in content_terms if t in hay_tokens or (len(t) >= 4 and t in haystack)
        )
        coverage = matched_terms / max(1, len(content_terms))
        bigram_hits = sum(1 for bg in bigrams if bg in haystack)

        lex = float(bm25_norm[i]) if max_bm25 > 0 else (coverage * 0.85)
        if chunk.id in fts_scores:
            lex = min(1.0, lex + 0.20 * min(1.0, fts_scores[chunk.id]))
        sem = max(0.0, float(sem_raw[i]))

        rrf = (1.0 / (45.0 + bm25_rank[i])) + (1.0 / (45.0 + sem_rank[i]))
        # Weighted combination prioritizing exact coverage + hybrid RRF + semantic alignment
        final_score = (
            (0.36 * lex)
            + (0.30 * sem)
            + (0.28 * coverage)
            + (0.08 * min(1.0, bigram_hits / max(1, len(bigrams))))
            + (1.2 * rrf)
        )

        # Mildly demote "Examples and scope" non-normative control illustrations when operative clauses compete
        sec_low = (chunk.section_title or "").lower()
        txt_low = chunk.text.lower()
        if ("examples and scope" in sec_low or "not deadline rules" in txt_low) and coverage < 0.7:
            final_score *= 0.72

        # Assemble surrounding context from neighboring chunks in same document
        prev_txt = neighbor_map.get((chunk.document_id, chunk.chunk_index - 1), "")
        next_txt = neighbor_map.get((chunk.document_id, chunk.chunk_index + 1), "")
        ctx_parts = []
        if prev_txt:
            ctx_parts.append(prev_txt[:220])
        ctx_parts.append(chunk.text)
        if next_txt:
            ctx_parts.append(next_txt[:220])
        surrounding = "\n...\n".join(ctx_parts)

        scored.append(
            (
                final_score,
                RetrievedChunk(
                    chunk_id=chunk.id,
                    document_id=doc.id,
                    document_name=doc.original_filename,
                    document_type=doc.document_type,
                    chunk_index=chunk.chunk_index,
                    page_number=chunk.page_number,
                    section_title=chunk.section_title,
                    chunk_type=chunk.chunk_type,
                    text=chunk.text,
                    surrounding_context=surrounding,
                    bbox=chunk.bbox_json,
                    score=round(final_score, 4),
                    lexical_score=round(lex, 4),
                    semantic_score=round(sem, 4),
                    term_coverage=round(coverage, 4),
                ),
            )
        )

    scored.sort(key=lambda item: item[0], reverse=True)
    return [item[1] for item in scored[:top_k]]
