"""Structure-aware chunker preserving section headings, clause boundaries, tables, and bounding boxes."""

from dataclasses import dataclass, field
import re
from typing import Any, Dict, List, Optional

from app.pipeline.extractor import ExtractedDocumentData, ExtractedPageData

_SECTION_HEADING_RE = re.compile(
    r"^(?:\d{1,2}\.\s+[A-Z].{2,90}|\d{1,2}\.\d{1,2}\s+[A-Z].{2,80}|"
    r"SUPPLIER.*|BUYER.*|CONSIGNEE.*|REFERENCE.*|REGISTRANT PROFILE|INCIDENT INTAKE|"
    r"PACKET DETAILS|DELIVERY ID AND RECEIPT|TAX AND SETTLEMENT SUMMARY)$"
)


@dataclass
class ChunkCandidate:
    chunk_index: int
    page_number: int
    section_title: Optional[str]
    chunk_type: str  # text | clause | table | header | handwriting_note
    text: str
    context_prefix: str
    bbox: Optional[List[float]]
    metadata: Dict[str, Any] = field(default_factory=dict)


def _merge_bboxes(bboxes: List[Optional[List[float]]]) -> Optional[List[float]]:
    valid = [b for b in bboxes if b and len(b) == 4]
    if not valid:
        return None
    return [
        round(min(b[0] for b in valid), 4),
        round(min(b[1] for b in valid), 4),
        round(max(b[2] for b in valid), 4),
        round(max(b[3] for b in valid), 4),
    ]


def _is_heading(line: str) -> bool:
    s = line.strip()
    if len(s) > 100 or len(s) < 3:
        return False
    if _SECTION_HEADING_RE.match(s):
        return True
    if s.isupper() and 4 <= len(s) <= 60 and any(ch.isalpha() for ch in s):
        return True
    return False


def _chunk_page_blocks(pg: ExtractedPageData, filename: str, start_idx: int) -> List[ChunkCandidate]:
    chunks: List[ChunkCandidate] = []
    idx = start_idx

    # Determine page-level major section title (e.g. "13. Schedule C: temperature-controlled shipments")
    major_section: Optional[str] = None
    for blk in pg.blocks:
        for line in (blk.get("text") or "").splitlines():
            s = line.strip()
            if re.match(r"^\d{2}\.\s+[A-Z]", s):
                major_section = s
                break
        if major_section:
            break

    cur_sub_section: Optional[str] = major_section
    buf_texts: List[str] = []
    buf_bboxes: List[Optional[List[float]]] = []

    def flush_buffer(chunk_type: str = "clause") -> None:
        nonlocal idx, buf_texts, buf_bboxes
        combined = "\n".join(t for t in buf_texts if t.strip()).strip()
        if not combined or len(combined) < 15:
            buf_texts = []
            buf_bboxes = []
            return
        # If oversized, split cleanly into <= 900 char windows with 120 char overlap
        if len(combined) <= 950:
            sec_label = cur_sub_section or major_section
            prefix = f"Document: {filename} | Page {pg.page_number}" + (f" | Section: {sec_label}" if sec_label else "")
            chunks.append(
                ChunkCandidate(
                    chunk_index=idx,
                    page_number=pg.page_number,
                    section_title=sec_label,
                    chunk_type=chunk_type,
                    text=combined,
                    context_prefix=prefix,
                    bbox=_merge_bboxes(buf_bboxes),
                )
            )
            idx += 1
        else:
            step = 760
            pos = 0
            bbox = _merge_bboxes(buf_bboxes)
            while pos < len(combined):
                part = combined[pos : pos + 900].strip()
                if part:
                    sec_label = cur_sub_section or major_section
                    prefix = f"Document: {filename} | Page {pg.page_number}" + (
                        f" | Section: {sec_label}" if sec_label else ""
                    )
                    chunks.append(
                        ChunkCandidate(
                            chunk_index=idx,
                            page_number=pg.page_number,
                            section_title=sec_label,
                            chunk_type=chunk_type,
                            text=part,
                            context_prefix=prefix,
                            bbox=bbox,
                        )
                    )
                    idx += 1
                if pos + 900 >= len(combined):
                    break
                pos += step
        buf_texts = []
        buf_bboxes = []

    # Check if page has structured tables; avoid duplicating large dense tables as raw line noise if tables captured them
    table_bboxes = [t.get("bbox") for t in pg.tables if t.get("bbox")]

    def _inside_table(b: Optional[List[float]]) -> bool:
        if not b or not table_bboxes:
            return False
        cx = (b[0] + b[2]) / 2.0
        cy = (b[1] + b[3]) / 2.0
        for tb in table_bboxes:
            if tb[0] - 0.02 <= cx <= tb[2] + 0.02 and tb[1] - 0.01 <= cy <= tb[3] + 0.01:
                return True
        return False

    for blk in pg.blocks:
        txt = (blk.get("text") or "").strip()
        bbox = blk.get("bbox")
        if not txt:
            continue
        # Skip boilerplate footer line
        if txt.startswith("FICTIONAL QA SAMPLE") and len(txt) < 90:
            continue
        if len(pg.tables) > 0 and _inside_table(bbox) and sum(len(t.get("rows") or []) for t in pg.tables) >= 3:
            continue

        lines = [ln.strip() for ln in txt.splitlines() if ln.strip()]
        # Split block at internal sub-headings so each clause/panel stays crisp
        for ln in lines:
            if _is_heading(ln):
                if buf_texts:
                    flush_buffer("clause" if major_section else "header")
                if major_section and re.match(r"^\d{1,2}\.\d{1,2}\s+", ln):
                    cur_sub_section = f"{major_section} — {ln}"
                else:
                    cur_sub_section = ln
                buf_texts.append(ln)
                buf_bboxes.append(bbox)
            else:
                buf_texts.append(ln)
                buf_bboxes.append(bbox)
                cur_len = sum(len(x) for x in buf_texts)
                if cur_len >= 750:
                    flush_buffer("clause" if major_section else "text")

    if buf_texts:
        flush_buffer("clause" if major_section else "text")

    # Add header-preserving table chunks (up to 12 rows per chunk)
    for tbl in pg.tables:
        headers = tbl.get("headers") or []
        rows = tbl.get("rows") or []
        if not rows:
            continue
        hdr_line = " | ".join(headers)
        batch_size = 12
        for start in range(0, len(rows), batch_size):
            batch = rows[start : start + batch_size]
            row_lines = [" | ".join(str(c) for c in r) for r in batch]
            table_txt = f"Table ({hdr_line}):\n" + "\n".join(row_lines)
            sec = cur_sub_section or major_section or f"Table {tbl.get('table_index', 0) + 1}"
            chunks.append(
                ChunkCandidate(
                    chunk_index=idx,
                    page_number=pg.page_number,
                    section_title=sec,
                    chunk_type="table",
                    text=table_txt,
                    context_prefix=f"Document: {filename} | Page {pg.page_number} | Section: {sec}",
                    bbox=tbl.get("bbox"),
                    metadata={"row_start": start + 1, "row_end": start + len(batch)},
                )
            )
            idx += 1

    # Add explicit handwritten note chunks
    for hw in pg.handwritten_notes:
        txt = (hw.get("text") or "").strip()
        if txt:
            chunks.append(
                ChunkCandidate(
                    chunk_index=idx,
                    page_number=pg.page_number,
                    section_title="Handwritten Annotation",
                    chunk_type="handwriting_note",
                    text=f"Handwritten annotation on page {pg.page_number}: {txt}",
                    context_prefix=f"Document: {filename} | Page {pg.page_number} | Handwritten Note",
                    bbox=hw.get("bbox"),
                )
            )
            idx += 1

    return chunks


def build_document_chunks(doc_data: ExtractedDocumentData, filename: str) -> List[ChunkCandidate]:
    """Generate ordered, structure-aware retrieval chunks across all pages of a document."""
    all_chunks: List[ChunkCandidate] = []
    next_idx = 0
    for pg in doc_data.pages:
        page_chunks = _chunk_page_blocks(pg, filename, next_idx)
        all_chunks.extend(page_chunks)
        next_idx += len(page_chunks)
    return all_chunks
