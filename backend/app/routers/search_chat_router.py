"""Search, evidence-backed chat, cache hit/miss reporting, and citation lookup routes."""

import time
from typing import List

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.auth import get_current_user, require_citation_access, require_workspace_access
from app.database import get_db
from app.logging_utils import get_logger, log_event, metrics
from app.models import ChatMessage, ChatSession, Citation, Document
from app.retrieval.cache import build_cache_key, get_cached_response, set_cached_response
from app.retrieval.qa import answer_workspace_question
from app.retrieval.search import hybrid_search, normalize_query
from app.schemas import (
    ChatMessageOut,
    ChatRequest,
    ChatResponse,
    ChatSessionOut,
    CitationOut,
    SearchHitOut,
    SearchRequest,
    SearchResponse,
)

router = APIRouter(tags=["search_and_chat"])
logger = get_logger("practicedesk.retrieval")


def _validate_doc_in_workspace(db: Session, firm_id: str, workspace_id: str, document_id: str) -> None:
    doc = (
        db.query(Document)
        .filter(
            Document.id == document_id,
            Document.firm_id == firm_id,
            Document.client_workspace_id == workspace_id,
        )
        .first()
    )
    if not doc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Document filter does not exist in the selected client workspace",
        )


def _serialize_message(m: ChatMessage) -> ChatMessageOut:
    return ChatMessageOut(
        id=m.id,
        role=m.role,
        content=m.content,
        cache_status=m.cache_status,
        cache_key=m.cache_key,
        latency_ms=m.latency_ms,
        no_answer=m.no_answer,
        created_at=m.created_at,
        citations=[
            CitationOut(
                id=c.id,
                document_id=c.document_id,
                document_name=c.document_name,
                chunk_id=c.chunk_id,
                page_number=c.page_number,
                section_title=c.section_title,
                snippet=c.snippet,
                surrounding_context=c.surrounding_context,
                bbox=c.bbox_json,
                score=c.score,
                role_tag=c.role_tag,
            )
            for c in m.citations
        ],
    )


@router.post("/clients/{workspace_id}/search", response_model=SearchResponse)
def search_workspace(
    workspace_id: str,
    req: SearchRequest,
    user=Depends(get_current_user),
    db: Session = Depends(get_db),
) -> SearchResponse:
    """Execute tenant-isolated hybrid search over READY documents with cache reuse."""
    t0 = time.perf_counter()
    ctx = require_workspace_access(db, user, workspace_id)
    if req.document_id:
        _validate_doc_in_workspace(db, ctx.firm.id, ctx.workspace.id, req.document_id)

    idx_ver = ctx.workspace.index_version or 1
    cache_key, norm_q = build_cache_key(
        ctx.firm.id, ctx.workspace.id, req.document_id, req.query, idx_ver, kind=f"search:{req.top_k}"
    )

    cached = None if req.bypass_cache else get_cached_response(db, ctx.firm.id, ctx.workspace.id, cache_key, idx_ver)
    if cached is not None:
        elapsed = round((time.perf_counter() - t0) * 1000.0, 2)
        metrics.observe_ms("query_latency_ms", elapsed)
        return SearchResponse(
            firm_id=ctx.firm.id,
            client_workspace_id=ctx.workspace.id,
            index_version=idx_ver,
            query=req.query,
            normalized_query=norm_q,
            cache_status="HIT",
            cache_key=cache_key,
            latency_ms=elapsed,
            results=[SearchHitOut(**r) for r in cached["results"]],
        )

    hits = hybrid_search(
        db, ctx.firm.id, ctx.workspace.id, req.query, document_id=req.document_id, top_k=req.top_k
    )
    serialized = [
        SearchHitOut(
            chunk_id=h.chunk_id,
            document_id=h.document_id,
            document_name=h.document_name,
            page_number=h.page_number,
            section_title=h.section_title,
            chunk_type=h.chunk_type,
            snippet=h.text[:400],
            surrounding_context=h.surrounding_context,
            bbox=h.bbox,
            score=h.score,
            lexical_score=h.lexical_score,
            semantic_score=h.semantic_score,
        ).model_dump()
        for h in hits
    ]
    if not req.bypass_cache:
        set_cached_response(
            db,
            ctx.firm.id,
            ctx.workspace.id,
            req.document_id,
            norm_q,
            cache_key,
            idx_ver,
            {"results": serialized},
        )

    elapsed = round((time.perf_counter() - t0) * 1000.0, 2)
    metrics.observe_ms("query_latency_ms", elapsed)
    return SearchResponse(
        firm_id=ctx.firm.id,
        client_workspace_id=ctx.workspace.id,
        index_version=idx_ver,
        query=req.query,
        normalized_query=norm_q,
        cache_status="BYPASS" if req.bypass_cache else "MISS",
        cache_key=cache_key,
        latency_ms=elapsed,
        results=[SearchHitOut(**r) for r in serialized],
    )


@router.get("/clients/{workspace_id}/chat/sessions", response_model=List[ChatSessionOut])
def list_chat_sessions(
    workspace_id: str,
    user=Depends(get_current_user),
    db: Session = Depends(get_db),
) -> List[ChatSessionOut]:
    """Return chat sessions strictly scoped to current user, firm, and client workspace."""
    ctx = require_workspace_access(db, user, workspace_id)
    sessions = (
        db.query(ChatSession)
        .filter(
            ChatSession.firm_id == ctx.firm.id,
            ChatSession.client_workspace_id == ctx.workspace.id,
            ChatSession.user_id == user.id,
        )
        .order_by(ChatSession.created_at.desc())
        .all()
    )
    return [
        ChatSessionOut(
            id=s.id,
            title=s.title,
            document_scope_id=s.document_scope_id,
            created_at=s.created_at,
            messages=[_serialize_message(m) for m in s.messages],
        )
        for s in sessions
    ]


@router.post("/clients/{workspace_id}/chat", response_model=ChatResponse)
def chat_with_workspace(
    workspace_id: str,
    req: ChatRequest,
    user=Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ChatResponse:
    """
    Answer plain-language accounting questions from READY documents inside the authorized workspace,
    using tenant-scoped and index-versioned query caching and returning clickable evidence citations.
    """
    t0 = time.perf_counter()
    ctx = require_workspace_access(db, user, workspace_id)
    if req.document_id:
        _validate_doc_in_workspace(db, ctx.firm.id, ctx.workspace.id, req.document_id)

    # Resolve or create workspace-scoped chat session
    session = None
    if req.session_id:
        session = (
            db.query(ChatSession)
            .filter(
                ChatSession.id == req.session_id,
                ChatSession.firm_id == ctx.firm.id,
                ChatSession.client_workspace_id == ctx.workspace.id,
                ChatSession.user_id == user.id,
            )
            .first()
        )
        if not session:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Chat session does not belong to this firm/client workspace",
            )
    if session is None:
        session = ChatSession(
            firm_id=ctx.firm.id,
            client_workspace_id=ctx.workspace.id,
            user_id=user.id,
            title=req.query.strip()[:80],
            document_scope_id=req.document_id,
        )
        db.add(session)
        db.flush()

    idx_ver = ctx.workspace.index_version or 1
    cache_key, norm_q = build_cache_key(
        ctx.firm.id, ctx.workspace.id, req.document_id, req.query, idx_ver, kind="chat"
    )
    cached = None if req.bypass_cache else get_cached_response(db, ctx.firm.id, ctx.workspace.id, cache_key, idx_ver)

    if cached is not None:
        answer_text = cached["answer"]
        no_answer = bool(cached["no_answer"])
        cit_dicts = cached["citations"]
        cache_status = "HIT"
    else:
        qa_res = answer_workspace_question(
            db, ctx.firm.id, ctx.workspace.id, req.query, document_id=req.document_id
        )
        answer_text = qa_res.answer
        no_answer = qa_res.no_answer
        cit_dicts = [
            {
                "document_id": c.document_id,
                "document_name": c.document_name,
                "chunk_id": c.chunk_id,
                "page_number": c.page_number,
                "section_title": c.section_title,
                "snippet": c.snippet,
                "surrounding_context": c.surrounding_context,
                "bbox_json": c.bbox,
                "score": c.score,
                "role_tag": c.role_tag,
            }
            for c in qa_res.citations
        ]
        cache_status = "BYPASS" if req.bypass_cache else "MISS"
        if not req.bypass_cache:
            set_cached_response(
                db,
                ctx.firm.id,
                ctx.workspace.id,
                req.document_id,
                norm_q,
                cache_key,
                idx_ver,
                {"answer": answer_text, "no_answer": no_answer, "citations": cit_dicts},
            )

    elapsed = round((time.perf_counter() - t0) * 1000.0, 2)
    metrics.observe_ms("query_latency_ms", elapsed)

    user_msg = ChatMessage(
        session_id=session.id,
        firm_id=ctx.firm.id,
        client_workspace_id=ctx.workspace.id,
        role="user",
        content=req.query.strip(),
    )
    db.add(user_msg)
    db.flush()

    asst_msg = ChatMessage(
        session_id=session.id,
        firm_id=ctx.firm.id,
        client_workspace_id=ctx.workspace.id,
        role="assistant",
        content=answer_text,
        cache_status=cache_status,
        cache_key=cache_key,
        latency_ms=elapsed,
        no_answer=no_answer,
    )
    db.add(asst_msg)
    db.flush()

    created_cits: List[Citation] = []
    for cd in cit_dicts:
        cit = Citation(
            message_id=asst_msg.id,
            firm_id=ctx.firm.id,
            client_workspace_id=ctx.workspace.id,
            document_id=cd["document_id"],
            document_name=cd["document_name"],
            chunk_id=cd.get("chunk_id"),
            page_number=cd["page_number"],
            section_title=cd.get("section_title"),
            snippet=cd["snippet"],
            surrounding_context=cd.get("surrounding_context") or "",
            bbox_json=cd.get("bbox_json"),
            score=cd.get("score") or 0.0,
            role_tag=cd.get("role_tag"),
        )
        db.add(cit)
        created_cits.append(cit)
    db.commit()
    db.refresh(session)

    log_event(
        logger,
        "info",
        "Answered workspace query",
        firm_id=ctx.firm.id,
        workspace_id=ctx.workspace.id,
        cache_status=cache_status,
        index_version=idx_ver,
        latency_ms=elapsed,
        citations=len(created_cits),
        no_answer=no_answer,
    )

    cits_out = [
        CitationOut(
            id=c.id,
            document_id=c.document_id,
            document_name=c.document_name,
            chunk_id=c.chunk_id,
            page_number=c.page_number,
            section_title=c.section_title,
            snippet=c.snippet,
            surrounding_context=c.surrounding_context,
            bbox=c.bbox_json,
            score=c.score,
            role_tag=c.role_tag,
        )
        for c in created_cits
    ]
    return ChatResponse(
        session_id=session.id,
        firm_id=ctx.firm.id,
        client_workspace_id=ctx.workspace.id,
        index_version=idx_ver,
        answer=answer_text,
        no_answer=no_answer,
        cache_status=cache_status,
        cache_key=cache_key,
        latency_ms=elapsed,
        citations=cits_out,
        messages=[_serialize_message(m) for m in session.messages],
    )


@router.get("/citations/{citation_id}", response_model=CitationOut)
def get_citation(
    citation_id: str,
    user=Depends(get_current_user),
    db: Session = Depends(get_db),
) -> CitationOut:
    """Resolve a citation link strictly verifying firm + workspace authorization."""
    cit, _ = require_citation_access(db, user, citation_id)
    return CitationOut(
        id=cit.id,
        document_id=cit.document_id,
        document_name=cit.document_name,
        chunk_id=cit.chunk_id,
        page_number=cit.page_number,
        section_title=cit.section_title,
        snippet=cit.snippet,
        surrounding_context=cit.surrounding_context,
        bbox=cit.bbox_json,
        score=cit.score,
        role_tag=cit.role_tag,
    )
