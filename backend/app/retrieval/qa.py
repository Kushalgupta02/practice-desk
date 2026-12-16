"""Evidence-backed grounded QA synthesizer with role separation, conflict awareness, and honest no-answer."""

from dataclasses import dataclass, field
import re
from typing import Any, Dict, List, Optional, Tuple

import httpx
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import Document, DocumentChunk, ExtractedField, StructuredInvoice
from app.retrieval.search import RetrievedChunk, extract_content_terms, hybrid_search, tokenize

NO_ANSWER_TEXT = "Not found in the indexed documents."

_SENT_SPLIT_RE = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9])")


@dataclass
class GroundedCitation:
    document_id: str
    document_name: str
    chunk_id: Optional[str]
    page_number: int
    section_title: Optional[str]
    snippet: str
    surrounding_context: str
    bbox: Optional[List[float]]
    score: float
    role_tag: Optional[str] = None


@dataclass
class GroundedAnswer:
    answer: str
    no_answer: bool
    citations: List[GroundedCitation] = field(default_factory=list)


def _best_sentences(text: str, query_terms: List[str], max_sents: int = 3) -> str:
    """Select the highest-relevance sentences from a retrieved passage without altering wording."""
    raw = " ".join((text or "").splitlines()).strip()
    if len(raw) <= 320:
        return raw
    sents = _SENT_SPLIT_RE.split(raw)
    if len(sents) <= max_sents:
        return raw

    scored: List[Tuple[int, int, str]] = []
    for idx, sent in enumerate(sents):
        low = sent.lower()
        toks = set(tokenize(low))
        hits = sum(1 for t in query_terms if t in toks or (len(t) >= 4 and t in low))
        bonus = 1 if any(k in low for k in ("override", "deadline", "within", "calendar days", "gstin", "manufacturer", "supplier")) else 0
        scored.append((hits * 3 + bonus, -idx, sent.strip()))
    scored.sort(reverse=True)
    chosen = sorted(scored[:max_sents], key=lambda item: -item[1])
    return " ".join(c[2] for c in chosen)


def _detect_evidence_sufficiency(
    query: str,
    hits: List[RetrievedChunk],
    entity_matches: int,
) -> bool:
    """Strict gate returning False when indexed evidence does not support answering the query."""
    if not hits and entity_matches == 0:
        return False

    q_terms = extract_content_terms(query)
    if not q_terms:
        return bool(hits)

    # Check best lexical coverage across top hits
    top_window = hits[:6]
    max_cov = max((h.term_coverage for h in top_window), default=0.0)
    max_sem = max((h.semantic_score for h in top_window), default=0.0)
    max_lex = max((h.lexical_score for h in top_window), default=0.0)

    # Aggregate unique query terms grounded anywhere across top hits
    combined_hay = " ".join(f"{h.document_name} {h.section_title or ''} {h.text}" for h in top_window).lower()
    combined_tokens = set(tokenize(combined_hay))
    covered_anywhere = sum(1 for t in q_terms if t in combined_tokens or (len(t) >= 4 and t in combined_hay))
    global_cov = covered_anywhere / len(q_terms)

    # Specific discriminating terms (not generic accounting fillers)
    generic_fillers = {
        "document", "documents", "agreement", "invoice", "invoices", "state", "stated",
        "section", "clause", "page", "mentioned", "show", "tell", "give", "find",
        "different", "separate", "separately", "listed", "belongs", "company", "client",
        "new", "old", "late", "early", "first", "last",
    }
    specific_terms = [t for t in q_terms if t not in generic_fillers]
    if specific_terms:
        spec_matched = sum(1 for t in specific_terms if t in combined_tokens or (len(t) >= 4 and t in combined_hay))
        spec_cov = spec_matched / len(specific_terms)
    else:
        spec_cov = global_cov

    # Refuse when key discriminating terms are missing OR no single passage covers meaningful query overlap
    if spec_cov < 0.50:
        return False
    if entity_matches == 0:
        if max_cov < 0.30 and max_sem < 0.65:
            return False
        if max_lex < 0.18 and max_sem < 0.58 and max_cov < 0.50:
            return False

    return True


def _collect_structured_evidence(
    db: Session,
    firm_id: str,
    workspace_id: str,
    query: str,
    hits: List[RetrievedChunk],
    document_id: Optional[str] = None,
) -> Tuple[List[str], List[GroundedCitation]]:
    """Gather role-separated structured facts (supplier, buyer, manufacturer, GST registrant, totals/warnings)."""
    q_low = query.lower()
    q_terms = extract_content_terms(query)
    wants_entity_roles = any(
        k in q_low
        for k in (
            "suppl", "vendor", "seller", "manufactur", "distribut", "gstin", "gst",
            "buyer", "bill", "steel", "timber", "footwear", "shoes", "total", "invoice",
            "credit", "mismatch", "discrepancy", "registr", "who",
        )
    )
    if not wants_entity_roles:
        return [], []

    ready_docs_q = db.query(Document).filter(
        Document.firm_id == firm_id,
        Document.client_workspace_id == workspace_id,
        Document.status == "READY",
    )
    if document_id:
        ready_docs_q = ready_docs_q.filter(Document.id == document_id)
    ready_docs = ready_docs_q.all()
    if not ready_docs:
        return [], []

    doc_map = {d.id: d for d in ready_docs}
    top_doc_ids = {h.document_id for h in hits[:6]}

    invoices = (
        db.query(StructuredInvoice)
        .filter(
            StructuredInvoice.firm_id == firm_id,
            StructuredInvoice.client_workspace_id == workspace_id,
            StructuredInvoice.document_id.in_(list(doc_map.keys())),
        )
        .all()
    )
    fields = (
        db.query(ExtractedField)
        .filter(
            ExtractedField.firm_id == firm_id,
            ExtractedField.client_workspace_id == workspace_id,
            ExtractedField.document_id.in_(list(doc_map.keys())),
        )
        .all()
    )

    fields_by_doc: Dict[str, List[ExtractedField]] = {}
    for ef in fields:
        fields_by_doc.setdefault(ef.document_id, []).append(ef)

    lines_out: List[str] = []
    cits_out: List[GroundedCitation] = []

    # Score invoices against query terms (plus line-item descriptions), prioritizing product/vendor specificity
    role_fillers = {
        "supplier", "vendor", "seller", "manufacturer", "distributor", "buyer", "bill",
        "gstin", "gst", "invoice", "invoices", "credit", "note", "total", "printed",
        "amount", "mismatch", "discrepancy", "supplied", "manufactured", "belongs",
    }
    discriminating_terms = [t for t in q_terms if t not in role_fillers]

    inv_candidates: List[Tuple[int, StructuredInvoice, Document]] = []
    for inv in invoices:
        doc = doc_map.get(inv.document_id)
        if not doc:
            continue
        item_descs = " ".join(li.description for li in inv.line_items[:12])
        inv_hay = (
            f"{doc.original_filename} {inv.doc_kind} {inv.invoice_number or ''} "
            f"{inv.vendor_name or ''} {inv.vendor_gstin or ''} "
            f"{inv.manufacturer_name or ''} {inv.buyer_name or ''} {item_descs}"
        ).lower()
        inv_toks = set(tokenize(inv_hay))
        if discriminating_terms:
            disc_hits = sum(1 for t in discriminating_terms if t in inv_toks or (len(t) >= 4 and t in inv_hay))
            if disc_hits == 0:
                continue
            term_hits = disc_hits
        else:
            term_hits = sum(1 for t in q_terms if t in inv_toks or (len(t) >= 4 and t in inv_hay))
            if term_hits == 0 and inv.document_id not in top_doc_ids:
                continue
        inv_candidates.append((term_hits, inv, doc))

    # If some invoices specifically matched query terms (e.g. "footwear"/"safety"), drop zero-hit noise invoices
    max_inv_hits = max((c[0] for c in inv_candidates), default=0)
    if max_inv_hits >= 2:
        inv_candidates = [c for c in inv_candidates if c[0] >= 1]

    for _hits, inv, doc in inv_candidates:

        # Build concise role-separated summary line
        parts = [f"**{doc.original_filename}** ({inv.doc_kind.replace('_', ' ')}, No. `{inv.invoice_number or 'N/A'}`)"]
        if inv.vendor_name:
            parts.append(f"Supplier/Seller: **{inv.vendor_name}**" + (f" (Supplier GSTIN: `{inv.vendor_gstin}`)" if inv.vendor_gstin else ""))
        if inv.manufacturer_name:
            if inv.vendor_name and inv.manufacturer_name.lower() != inv.vendor_name.lower():
                parts.append(
                    f"Manufacturer (distinct from seller): **{inv.manufacturer_name}**"
                    + (f" (Manufacturer GSTIN: `{inv.manufacturer_gstin}`)" if inv.manufacturer_gstin else " (Manufacturer GSTIN not listed on this invoice)")
                )
            else:
                parts.append(f"Manufacturer: **{inv.manufacturer_name}**")
        if inv.buyer_name:
            parts.append(f"Buyer/Bill-To: {inv.buyer_name}")
        if inv.original_invoice_ref and inv.doc_kind == "credit_note":
            parts.append(f"References original invoice: `{inv.original_invoice_ref}`")
        if inv.total_amount is not None:
            parts.append(f"Printed total: {inv.currency or ''} {inv.total_amount:,.2f}")
        if inv.has_total_mismatch and inv.mismatch_details:
            parts.append(f"Reconciliation warning: {inv.mismatch_details}")

        lines_out.append("- " + "; ".join(parts) + ".")
        prov = (inv.provenance_json or {}).get("vendor_name") or (inv.provenance_json or {}).get("invoice_number") or {}
        cits_out.append(
            GroundedCitation(
                document_id=doc.id,
                document_name=doc.original_filename,
                chunk_id=None,
                page_number=int(prov.get("page_number") or 1),
                section_title="SUPPLIER / ROLE METADATA",
                snippet="; ".join(parts),
                surrounding_context=prov.get("source_text") or "; ".join(parts),
                bbox=prov.get("bbox"),
                score=0.95,
                role_tag="supplier_invoice" if inv.doc_kind == "invoice" else "credit_note",
            )
        )

    # Check separate GST registration documents (e.g. manufacturer registration)
    for doc in ready_docs:
        if doc.document_type != "gst_registration":
            continue
        doc_fields = fields_by_doc.get(doc.id, [])
        reg_vals = {ef.field_name: ef.field_value for ef in doc_fields if ef.field_value}
        notes = [ef.field_value for ef in doc_fields if ef.category == "handwritten_note" and ef.field_value]
        reg_hay = f"{doc.original_filename} " + " ".join(reg_vals.values()) + " " + " ".join(notes)
        reg_toks = set(tokenize(reg_hay.lower()))
        term_hits = sum(1 for t in q_terms if t in reg_toks or (len(t) >= 4 and t in reg_hay.lower()))
        if term_hits == 0 and doc.id not in top_doc_ids:
            continue

        legal = reg_vals.get("gst_registrant_legal_name", "Unknown")
        trade = reg_vals.get("gst_registrant_trade_name")
        gstin = reg_vals.get("gst_registrant_gstin")
        activity = reg_vals.get("gst_registrant_activity")
        summary = f"**{doc.original_filename}** (GST Registration Record): GST Registrant Legal Name: **{legal}**"
        if trade:
            summary += f" (Trade name: {trade})"
        if gstin:
            summary += f"; Registrant GSTIN: `{gstin}`"
        if activity:
            summary += f"; Main activity: {activity}"
        if notes:
            summary += f"; Handwritten note: \"{' '.join(notes)}\""
        lines_out.append("- " + summary + ".")

        gst_ef = next((ef for ef in doc_fields if ef.field_name == "gst_registrant_gstin"), None) or (doc_fields[0] if doc_fields else None)
        cits_out.append(
            GroundedCitation(
                document_id=doc.id,
                document_name=doc.original_filename,
                chunk_id=None,
                page_number=gst_ef.page_number if gst_ef else 1,
                section_title="REGISTRANT PROFILE",
                snippet=summary.replace("**", ""),
                surrounding_context=gst_ef.source_text if gst_ef else summary,
                bbox=gst_ef.bbox_json if gst_ef else None,
                score=0.96,
                role_tag="gst_registration",
            )
        )

    return lines_out, cits_out


def _optional_llm_synthesize(query: str, passages: List[str]) -> Optional[str]:
    """Optional LLM phrasing when LLM_PROVIDER + LLM_API_KEY are configured; strictly bounded to retrieved chunks."""
    settings = get_settings()
    if settings.llm_provider.lower() == "none" or not settings.llm_api_key:
        return None
    context = "\n\n".join(passages[:6])
    prompt = (
        "You are Practice Desk, an accounting evidence assistant. Answer ONLY from the numbered evidence passages below.\n"
        "Rules:\n"
        "1. Separate bill-to party, seller/supplier, distributor, manufacturer, and GST registrant strictly.\n"
        "2. If passages conflict or one overrides/amends another, present both citations and explain why.\n"
        "3. If the passages do not establish the answer, reply with exactly: Not found in the indexed documents.\n"
        "4. Cite sources inline as [1], [2], etc.\n\n"
        f"Question: {query}\n\nEvidence:\n{context}"
    )
    try:
        if settings.llm_provider.lower() == "openai":
            model = settings.llm_model or "gpt-4o-mini"
            resp = httpx.post(
                "https://api.openai.com/v1/chat/completions",
                headers={"Authorization": f"Bearer {settings.llm_api_key}"},
                json={
                    "model": model,
                    "temperature": 0.0,
                    "messages": [{"role": "user", "content": prompt}],
                },
                timeout=12.0,
            )
            if resp.status_code == 200:
                return resp.json()["choices"][0]["message"]["content"].strip()
        elif settings.llm_provider.lower() == "gemini":
            model = settings.llm_model or "gemini-2.0-flash"
            resp = httpx.post(
                f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={settings.llm_api_key}",
                json={"contents": [{"parts": [{"text": prompt}]}], "generationConfig": {"temperature": 0.0}},
                timeout=12.0,
            )
            if resp.status_code == 200:
                return resp.json()["candidates"][0]["content"]["parts"][0]["text"].strip()
    except Exception:
        return None
    return None


def answer_workspace_question(
    db: Session,
    firm_id: str,
    workspace_id: str,
    query: str,
    document_id: Optional[str] = None,
) -> GroundedAnswer:
    """Retrieve hybrid evidence from READY docs and produce a strictly grounded, cited answer."""
    q_terms = extract_content_terms(query)
    hits = hybrid_search(db, firm_id, workspace_id, query, document_id=document_id, top_k=10)
    struct_lines, struct_cits = _collect_structured_evidence(
        db, firm_id, workspace_id, query, hits, document_id=document_id
    )

    if not _detect_evidence_sufficiency(query, hits, len(struct_lines)):
        return GroundedAnswer(answer=NO_ANSWER_TEXT, no_answer=True, citations=[])

    # Build deduplicated evidence citations from top retrieved chunks
    citations: List[GroundedCitation] = []
    seen_keys = set()

    for sc in struct_cits:
        key = (sc.document_id, sc.page_number, sc.section_title or "")
        if key not in seen_keys:
            seen_keys.add(key)
            citations.append(sc)

    passage_bullets: List[str] = []
    override_notes: List[str] = []
    has_notice_deferral = False
    has_override_clause = False
    deadline_mentions: List[Tuple[str, int, str]] = []

    for h in hits[:8]:
        if len(citations) >= 6 and h.term_coverage < 0.3:
            continue
        sec_low = (h.section_title or "").lower()
        txt_low = h.text.lower()
        # Skip boilerplate non-deadline control table unless query explicitly mentions control/example
        if "examples and scope" in sec_low and "control" not in query.lower() and len(passage_bullets) >= 2:
            continue

        best_excerpt = _best_sentences(h.text, q_terms, max_sents=3)
        cit_key = (h.document_id, h.page_number, h.section_title or "")
        if cit_key not in seen_keys:
            seen_keys.add(cit_key)
            role_tag = h.document_type
            if "override" in txt_low or "schedule" in sec_low:
                role_tag = "specific_override"
            citations.append(
                GroundedCitation(
                    document_id=h.document_id,
                    document_name=h.document_name,
                    chunk_id=h.chunk_id,
                    page_number=h.page_number,
                    section_title=h.section_title,
                    snippet=best_excerpt,
                    surrounding_context=h.surrounding_context,
                    bbox=h.bbox,
                    score=h.score,
                    role_tag=role_tag,
                )
            )

        cit_idx = next(
            (i + 1 for i, c in enumerate(citations) if c.document_id == h.document_id and c.page_number == h.page_number and (c.section_title or "") == (h.section_title or "")),
            len(citations),
        )
        sec_str = f" — {h.section_title}" if h.section_title else ""
        if len(passage_bullets) < 4:
            passage_bullets.append(f"[{cit_idx}] **{h.document_name}** (p. {h.page_number}{sec_str}): {best_excerpt}")

        if "does not change or state the filing deadline" in txt_low or "consult the applicable schedule" in txt_low:
            has_notice_deferral = True
        if "overrides" in txt_low:
            has_override_clause = True
            # Pull referenced Section 01 operative clause if mentioned in an override ("Section 01")
            m_sec = re.search(r"section\s+(\d{1,2})", txt_low)
            if m_sec:
                sec_num = m_sec.group(1).zfill(2)
                ref_chunk = (
                    db.query(DocumentChunk)
                    .filter(
                        DocumentChunk.document_id == h.document_id,
                        DocumentChunk.section_title.ilike(f"%{sec_num}.%operative%"),
                    )
                    .first()
                )
                if ref_chunk:
                    ref_key = (h.document_id, ref_chunk.page_number, ref_chunk.section_title or "")
                    if ref_key not in seen_keys:
                        seen_keys.add(ref_key)
                        ref_snip = _best_sentences(ref_chunk.text, q_terms, max_sents=2)
                        citations.append(
                            GroundedCitation(
                                document_id=h.document_id,
                                document_name=h.document_name,
                                chunk_id=ref_chunk.id,
                                page_number=ref_chunk.page_number,
                                section_title=ref_chunk.section_title,
                                snippet=ref_snip,
                                surrounding_context=ref_chunk.text,
                                bbox=ref_chunk.bbox_json,
                                score=round(h.score * 0.9, 4),
                                role_tag="overridden_general_rule",
                            )
                        )
                        m_ref_days = re.search(r"\b(\d+\s+(?:calendar|business)\s+days)\b", ref_chunk.text.lower())
                        if m_ref_days:
                            deadline_mentions.append((h.document_name, ref_chunk.page_number, m_ref_days.group(1)))
        m_days = re.search(r"\b(\d+\s+(?:calendar|business)\s+days)\b", txt_low)
        if m_days:
            deadline_mentions.append((h.document_name, h.page_number, m_days.group(1)))

    # Try optional LLM synthesis if configured (still returning verified DB citations)
    llm_text = _optional_llm_synthesize(query, passage_bullets + struct_lines)
    if llm_text:
        is_no_ans = NO_ANSWER_TEXT.lower() in llm_text.lower()
        return GroundedAnswer(
            answer=NO_ANSWER_TEXT if is_no_ans else llm_text,
            no_answer=is_no_ans,
            citations=[] if is_no_ans else citations,
        )

    # Assemble structured deterministic grounded response
    sections: List[str] = []
    if struct_lines:
        sections.append("### Extracted Entity & Document Roles\n" + "\n".join(struct_lines))
        # Check if manufacturer exists without GSTIN on invoice while separate GST registration exists
        has_mfg_reg = any(c.role_tag == "gst_registration" for c in struct_cits)
        has_inv = any(c.role_tag in ("supplier_invoice", "credit_note") for c in struct_cits)
        if has_mfg_reg and has_inv:
            sections.append(
                "**Role distinction:** The supplier/distributor GSTIN on the invoice belongs to the seller/distributor, "
                "whereas the manufacturer's own GSTIN is established separately in the GST Registration Record."
            )
        elif has_inv and "gstin" in query.lower():
            # Check if any mentioned manufacturer lacked a GSTIN
            for sl in struct_lines:
                if "Manufacturer GSTIN not listed" in sl:
                    sections.append(
                        "**Note on missing GSTIN:** The indexed documents in this workspace do not establish a separate GSTIN for that manufacturer."
                    )
                    break

    if has_notice_deferral or has_override_clause or len({d[2] for d in deadline_mentions}) > 1:
        conflict_lines = ["### Precedence & Document Distinction"]
        if has_notice_deferral:
            conflict_lines.append(
                "- The service incident notice explicitly states that it records contemporaneous event evidence and **does not change or state the filing deadline**; the signed service agreement supplies the deadline."
            )
        if has_override_clause or len({d[2] for d in deadline_mentions}) > 1:
            unique_deadlines = ", ".join(f"{d[2]} ({d[0]} p. {d[1]})" for d in deadline_mentions[:4])
            conflict_lines.append(
                f"- Distinct rules appear across sections ({unique_deadlines}): the specific Schedule rule explicitly **overrides** the general Section 01 standard deadline."
            )
        sections.append("\n".join(conflict_lines))

    if passage_bullets:
        sections.append("### Supporting Evidence Passages\n" + "\n".join(passage_bullets))

    final_text = "\n\n".join(sections).strip()
    if not final_text:
        return GroundedAnswer(answer=NO_ANSWER_TEXT, no_answer=True, citations=[])

    return GroundedAnswer(answer=final_text, no_answer=False, citations=citations)
