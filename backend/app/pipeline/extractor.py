"""Page-by-page extraction orchestrator handling native PDFs, scanned PDFs, mixed PDFs, and images."""

from dataclasses import dataclass
import gc
import io
import time
from typing import Any, Dict, List, Optional

import fitz  # PyMuPDF
import numpy as np
import pdfplumber

from app.config import get_settings
from app.pipeline.classifier import CorruptDocumentError, classify_pdf_page, infer_document_type
from app.pipeline.ocr import _extract_tables_from_rows, _group_boxes_into_rows, run_ocr_on_bgr
from app.pipeline.preprocess import decode_image_bytes


@dataclass
class ExtractedPageData:
    page_number: int
    extraction_method: str
    applied_rotation_deg: int
    deskew_angle_deg: float
    avg_confidence: Optional[float]
    page_width: float
    page_height: float
    rendered_png_bytes: bytes
    transcription_text: str
    blocks: List[Dict[str, Any]]
    tables: List[Dict[str, Any]]
    handwritten_notes: List[Dict[str, Any]]
    ambiguous_regions: List[Dict[str, Any]]


@dataclass
class ExtractedDocumentData:
    document_type: str
    page_count: int
    pages: List[ExtractedPageData]
    ocr_ms: float
    extraction_ms: float


def _extract_native_pdf_blocks(page: fitz.Page) -> tuple[List[Dict[str, Any]], str]:
    """Extract ordered text blocks with normalized bounding boxes from a native PDF page."""
    w = max(1.0, float(page.rect.width))
    h = max(1.0, float(page.rect.height))
    raw_blocks = page.get_text("blocks")  # (x0, y0, x1, y1, text, block_no, block_type)
    text_blocks = [b for b in raw_blocks if len(b) >= 7 and b[6] == 0 and (b[4] or "").strip()]
    # Sort top-to-bottom within small row bands, then left-to-right (preserving panel groupings inside each block)
    text_blocks.sort(key=lambda b: (round(b[1] / 12.0), b[0]))

    blocks_out: List[Dict[str, Any]] = []
    transcription_parts: List[str] = []
    for idx, b in enumerate(text_blocks):
        txt = "\n".join(line.strip() for line in b[4].splitlines() if line.strip())
        if not txt:
            continue
        bbox = [
            round(max(0.0, min(1.0, b[0] / w)), 4),
            round(max(0.0, min(1.0, b[1] / h)), 4),
            round(max(0.0, min(1.0, b[2] / w)), 4),
            round(max(0.0, min(1.0, b[3] / h)), 4),
        ]
        blocks_out.append(
            {
                "block_id": f"nat_{idx}",
                "text": txt,
                "bbox": bbox,
                "confidence": 1.0,
                "is_handwritten": False,
                "needs_review": False,
                "source": "native_pdf",
            }
        )
        transcription_parts.append(txt)
    return blocks_out, "\n\n".join(transcription_parts)


def _extract_native_tables(page: fitz.Page, plumber_page) -> List[Dict[str, Any]]:
    """Extract structured tables using pdfplumber lines first, then PyMuPDF word-coordinate column clustering."""
    w = max(1.0, float(plumber_page.width))
    h = max(1.0, float(plumber_page.height))
    found = plumber_page.find_tables(table_settings={"vertical_strategy": "lines", "horizontal_strategy": "lines"})
    tables_out: List[Dict[str, Any]] = []
    for idx, tbl in enumerate(found):
        raw_rows = tbl.extract() or []
        cleaned_rows = [[(cell or "").replace("\n", " ").strip() for cell in row] for row in raw_rows]
        cleaned_rows = [r for r in cleaned_rows if any(c for c in r)]
        if len(cleaned_rows) < 2:
            continue
        col_count = max(len(r) for r in cleaned_rows)
        active_cols = [c for c in range(col_count) if any(c < len(r) and r[c] for r in cleaned_rows)]
        if len(active_cols) < 2:
            continue
        norm_rows = [[r[c] if c < len(r) else "" for c in active_cols] for r in cleaned_rows]
        bbox = [
            round(max(0.0, min(1.0, tbl.bbox[0] / w)), 4),
            round(max(0.0, min(1.0, tbl.bbox[1] / h)), 4),
            round(max(0.0, min(1.0, tbl.bbox[2] / w)), 4),
            round(max(0.0, min(1.0, tbl.bbox[3] / h)), 4),
        ]
        tables_out.append(
            {
                "table_index": idx,
                "headers": norm_rows[0],
                "rows": norm_rows[1:],
                "totals": None,
                "bbox": bbox,
                "confidence": 1.0,
            }
        )
    if tables_out:
        return tables_out

    # Geometric cell clustering from PyMuPDF words handles borderless / zebra-striped tables cleanly
    words = page.get_text("words")  # (x0, y0, x1, y1, word, block_no, line_no, word_no)
    if not words:
        return []
    pw = max(1.0, float(page.rect.width))
    ph = max(1.0, float(page.rect.height))
    # Sort by line y-band then x0, merge words into cell spans when horizontal gap < 9pt
    sorted_words = sorted(words, key=lambda item: (round(item[1] / 3.0), item[0]))
    cell_boxes = []
    cur = None
    for x0, y0, x1, y1, txt, *_ in sorted_words:
        if cur is None:
            cur = [x0, y0, x1, y1, txt]
            continue
        same_line = abs(((y0 + y1) / 2.0) - ((cur[1] + cur[3]) / 2.0)) <= 4.0
        close_x = (x0 - cur[2]) <= 9.0
        if same_line and close_x:
            cur[2] = max(cur[2], x1)
            cur[1] = min(cur[1], y0)
            cur[3] = max(cur[3], y1)
            cur[4] = cur[4] + " " + txt
        else:
            cell_boxes.append(([cur[0] / pw, cur[1] / ph, cur[2] / pw, cur[3] / ph], cur[4], 1.0))
            cur = [x0, y0, x1, y1, txt]
    if cur is not None:
        cell_boxes.append(([cur[0] / pw, cur[1] / ph, cur[2] / pw, cur[3] / ph], cur[4], 1.0))

    rows = _group_boxes_into_rows(cell_boxes)
    return _extract_tables_from_rows(rows)


def extract_document_bytes(data: bytes, extension: str, filename: str) -> ExtractedDocumentData:
    """Extract page-by-page transcription, layout blocks, tables, and rendered images."""
    t0 = time.perf_counter()
    ocr_ms_total = 0.0
    pages: List[ExtractedPageData] = []
    ext = extension.lower().lstrip(".")

    if ext in ("png", "jpg", "jpeg"):
        try:
            bgr = decode_image_bytes(data)
        except Exception as exc:
            raise CorruptDocumentError(f"Corrupt or unreadable image file: {exc}") from exc

        t_ocr = time.perf_counter()
        ocr_res = run_ocr_on_bgr(bgr, detect_rotation=True)
        ocr_ms_total += (time.perf_counter() - t_ocr) * 1000.0
        pages.append(
            ExtractedPageData(
                page_number=1,
                extraction_method="ocr",
                applied_rotation_deg=ocr_res.applied_rotation_deg,
                deskew_angle_deg=ocr_res.deskew_angle_deg,
                avg_confidence=ocr_res.avg_confidence,
                page_width=float(ocr_res.width),
                page_height=float(ocr_res.height),
                rendered_png_bytes=ocr_res.upright_png_bytes,
                transcription_text=ocr_res.transcription_text,
                blocks=[b.__dict__ for b in ocr_res.blocks],
                tables=ocr_res.tables,
                handwritten_notes=ocr_res.handwritten_notes,
                ambiguous_regions=ocr_res.ambiguous_regions,
            )
        )
    elif ext == "pdf":
        try:
            fitz_doc = fitz.open(stream=data, filetype="pdf")
            if fitz_doc.page_count == 0:
                raise CorruptDocumentError("PDF contains 0 pages.")
        except CorruptDocumentError:
            raise
        except Exception as exc:
            raise CorruptDocumentError(f"Corrupt or unreadable PDF file: {exc}") from exc

        plumber_doc = None
        try:
            for p_idx in range(fitz_doc.page_count):
                fpage = fitz_doc[p_idx]
                route = classify_pdf_page(fpage)
                dpi = 150 if (route == "native_pdf" or get_settings().low_memory_mode) else 200
                pix = fpage.get_pixmap(dpi=dpi)
                rgb = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n)
                if pix.n == 4:
                    bgr = rgb[:, :, [2, 1, 0]].copy()
                elif pix.n == 3:
                    bgr = rgb[:, :, ::-1].copy()
                else:
                    bgr = np.repeat(rgb, 3, axis=2)

                if route in ("native_pdf", "hybrid_pdf_ocr") and plumber_doc is None:
                    try:
                        plumber_doc = pdfplumber.open(io.BytesIO(data))
                    except Exception as exc:
                        raise CorruptDocumentError(f"PDF structure validation failed: {exc}") from exc

                if route == "native_pdf":
                    ppage = plumber_doc.pages[p_idx]
                    blocks, trans = _extract_native_pdf_blocks(fpage)
                    tables = _extract_native_tables(fpage, ppage)
                    png_bytes = pix.tobytes("png")
                    pages.append(
                        ExtractedPageData(
                            page_number=p_idx + 1,
                            extraction_method="native_pdf",
                            applied_rotation_deg=0,
                            deskew_angle_deg=0.0,
                            avg_confidence=1.0,
                            page_width=float(fpage.rect.width),
                            page_height=float(fpage.rect.height),
                            rendered_png_bytes=png_bytes,
                            transcription_text=trans,
                            blocks=blocks,
                            tables=tables,
                            handwritten_notes=[],
                            ambiguous_regions=[],
                        )
                    )
                else:
                    t_ocr = time.perf_counter()
                    ocr_res = run_ocr_on_bgr(bgr, detect_rotation=True)
                    ocr_ms_total += (time.perf_counter() - t_ocr) * 1000.0
                    # If hybrid_pdf_ocr had native text AND OCR overlay, prefer native text + OCR handwritten notes
                    if route == "hybrid_pdf_ocr":
                        ppage = plumber_doc.pages[p_idx]
                        nat_blocks, nat_trans = _extract_native_pdf_blocks(fpage)
                        nat_tables = _extract_native_tables(fpage, ppage)
                        extra_notes = [n for n in ocr_res.handwritten_notes]
                        pages.append(
                            ExtractedPageData(
                                page_number=p_idx + 1,
                                extraction_method="hybrid_pdf_ocr",
                                applied_rotation_deg=ocr_res.applied_rotation_deg,
                                deskew_angle_deg=ocr_res.deskew_angle_deg,
                                avg_confidence=ocr_res.avg_confidence,
                                page_width=float(fpage.rect.width),
                                page_height=float(fpage.rect.height),
                                rendered_png_bytes=pix.tobytes("png"),
                                transcription_text=nat_trans,
                                blocks=nat_blocks,
                                tables=nat_tables,
                                handwritten_notes=extra_notes,
                                ambiguous_regions=ocr_res.ambiguous_regions,
                            )
                        )
                    else:
                        pages.append(
                            ExtractedPageData(
                                page_number=p_idx + 1,
                                extraction_method="ocr",
                                applied_rotation_deg=ocr_res.applied_rotation_deg,
                                deskew_angle_deg=ocr_res.deskew_angle_deg,
                                avg_confidence=ocr_res.avg_confidence,
                                page_width=float(ocr_res.width),
                                page_height=float(ocr_res.height),
                                rendered_png_bytes=ocr_res.upright_png_bytes,
                                transcription_text=ocr_res.transcription_text,
                                blocks=[b.__dict__ for b in ocr_res.blocks],
                                tables=ocr_res.tables,
                                handwritten_notes=ocr_res.handwritten_notes,
                                ambiguous_regions=ocr_res.ambiguous_regions,
                            )
                        )
                del bgr, rgb, pix
                if route != "native_pdf":
                    gc.collect()
        finally:
            fitz_doc.close()
            if plumber_doc is not None:
                plumber_doc.close()
    else:
        raise CorruptDocumentError(f"Unsupported extension '{ext}'.")

    full_text = "\n".join(p.transcription_text for p in pages)
    doc_type = infer_document_type(full_text, filename)
    extraction_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    return ExtractedDocumentData(
        document_type=doc_type,
        page_count=len(pages),
        pages=pages,
        ocr_ms=round(ocr_ms_total, 2),
        extraction_ms=extraction_ms,
    )
