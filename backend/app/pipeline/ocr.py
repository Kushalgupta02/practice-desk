"""OCR engine wrapper, scanned table reconstruction, and handwriting/ambiguity detection."""

from dataclasses import dataclass, field
import re
from typing import Any, Dict, List, Optional, Tuple

import cv2
import numpy as np
from rapidocr_onnxruntime import RapidOCR

from app.config import get_settings
from app.pipeline.preprocess import (
    PreprocessedPage,
    detect_ink_and_ambiguous_regions,
    preprocess_page_image,
)

_ocr_singleton: Optional[RapidOCR] = None


def get_ocr_engine() -> RapidOCR:
    """Lazy-load RapidOCR ONNX engine once per process."""
    global _ocr_singleton
    if _ocr_singleton is None:
        _ocr_singleton = RapidOCR()
    return _ocr_singleton


@dataclass
class OcrBlock:
    block_id: str
    text: str
    bbox: List[float]  # normalized [x0, y0, x1, y1]
    confidence: float
    is_handwritten: bool = False
    needs_review: bool = False
    source: str = "ocr"


@dataclass
class OcrPageResult:
    blocks: List[OcrBlock]
    tables: List[Dict[str, Any]]
    transcription_text: str
    avg_confidence: Optional[float]
    applied_rotation_deg: int
    deskew_angle_deg: float
    width: int
    height: int
    upright_png_bytes: bytes
    handwritten_notes: List[Dict[str, Any]] = field(default_factory=list)
    ambiguous_regions: List[Dict[str, Any]] = field(default_factory=list)


_TABLE_HEADER_HINTS = {
    "description",
    "goods",
    "qty",
    "uom",
    "unit",
    "price",
    "rate",
    "amount",
    "taxable",
    "hsn",
    "sku",
    "gst",
    "decision",
    "remarks",
    "operator",
    "section",
    "counterparty",
    "invoice",
}


def _iou(a: List[float], b: List[float]) -> float:
    ix0, iy0 = max(a[0], b[0]), max(a[1], b[1])
    ix1, iy1 = min(a[2], b[2]), min(a[3], b[3])
    if ix1 <= ix0 or iy1 <= iy0:
        return 0.0
    inter = (ix1 - ix0) * (iy1 - iy0)
    area_a = max(1e-6, (a[2] - a[0]) * (a[3] - a[1]))
    area_b = max(1e-6, (b[2] - b[0]) * (b[3] - b[1]))
    return inter / max(1e-6, area_a + area_b - inter)


def _poly_to_norm_bbox(poly: List[List[float]], w: int, h: int) -> List[float]:
    xs = [p[0] for p in poly]
    ys = [p[1] for p in poly]
    return [
        round(max(0.0, min(1.0, min(xs) / w)), 4),
        round(max(0.0, min(1.0, min(ys) / h)), 4),
        round(max(0.0, min(1.0, max(xs) / w)), 4),
        round(max(0.0, min(1.0, max(ys) / h)), 4),
    ]


def _group_boxes_into_rows(boxes: List[Tuple[List[float], str, float]]) -> List[List[Tuple[List[float], str, float]]]:
    """Group bounding boxes into horizontal visual lines preserving left-to-right order."""
    if not boxes:
        return []
    ordered = sorted(boxes, key=lambda item: ((item[0][1] + item[0][3]) / 2.0, item[0][0]))
    rows: List[List[Tuple[List[float], str, float]]] = []
    for box in ordered:
        yc = (box[0][1] + box[0][3]) / 2.0
        bh = max(0.008, box[0][3] - box[0][1])
        placed = False
        for row in reversed(rows[-4:]):
            row_yc = sum((r[0][1] + r[0][3]) / 2.0 for r in row) / len(row)
            row_h = max(0.008, sum(r[0][3] - r[0][1] for r in row) / len(row))
            if abs(yc - row_yc) <= max(bh, row_h) * 0.58:
                row.append(box)
                placed = True
                break
        if not placed:
            rows.append([box])
    for row in rows:
        row.sort(key=lambda item: item[0][0])
    return rows


def _looks_like_table_header(row: List[Tuple[List[float], str, float]]) -> bool:
    if len(row) < 3:
        return False
    joined = " ".join(item[1].lower() for item in row)
    hits = sum(1 for hint in _TABLE_HEADER_HINTS if hint in joined)
    return hits >= 2


def _extract_tables_from_rows(rows: List[List[Tuple[List[float], str, float]]]) -> List[Dict[str, Any]]:
    """Reconstruct table headers and aligned row cells from OCR visual rows."""
    tables: List[Dict[str, Any]] = []
    i = 0
    while i < len(rows):
        row = rows[i]
        if not _looks_like_table_header(row):
            i += 1
            continue

        headers = [item[1].strip() for item in row]
        col_centers = [((item[0][0] + item[0][2]) / 2.0) for item in row]
        col_ranges = [(item[0][0], item[0][2]) for item in row]
        table_rows: List[List[str]] = []
        confs: List[float] = [item[2] for item in row]
        min_x = min(item[0][0] for item in row)
        min_y = min(item[0][1] for item in row)
        max_x = max(item[0][2] for item in row)
        max_y = max(item[0][3] for item in row)

        j = i + 1
        while j < len(rows):
            cand = rows[j]
            cand_text = " ".join(c[1] for c in cand).strip()
            low = cand_text.lower()
            norm = re.sub(r"[^a-z0-9]", "", low)
            # Stop at summary sections, notes, or next major section header
            if any(
                stop in norm
                for stop in (
                    "pagesubtotal",
                    "taxandsettlement",
                    "nettaxablevalue",
                    "igstontaxable",
                    "amountdue",
                    "printedtotal",
                    "subtotal",
                    "handling",
                    "settlementmemo",
                    "dispatchnotes",
                    "crosscheck",
                    "references",
                    "fictionalqasample",
                )
            ):
                break
            # Single wide prose line spanning left margin likely ends the table
            if len(cand) == 1 and (cand[0][0][2] - cand[0][0][0]) > 0.55:
                break
            # Stop if another header starts
            if _looks_like_table_header(cand):
                break

            cells = [""] * len(headers)
            for bbox, text, conf in cand:
                cx = (bbox[0] + bbox[2]) / 2.0
                # Prefer direct X-overlap with header column range, else nearest column center
                best_idx = None
                best_overlap = 0.0
                for idx, (hx0, hx1) in enumerate(col_ranges):
                    ov = max(0.0, min(bbox[2], hx1 + 0.03) - max(bbox[0], hx0 - 0.03))
                    if ov > best_overlap:
                        best_overlap = ov
                        best_idx = idx
                if best_idx is None:
                    best_idx = min(range(len(col_centers)), key=lambda idx: abs(cx - col_centers[idx]))
                cells[best_idx] = (cells[best_idx] + " " + text.strip()).strip()
                confs.append(conf)
                min_x = min(min_x, bbox[0])
                min_y = min(min_y, bbox[1])
                max_x = max(max_x, bbox[2])
                max_y = max(max_y, bbox[3])

            if any(cells):
                table_rows.append(cells)
            j += 1

        if table_rows:
            tables.append(
                {
                    "table_index": len(tables),
                    "headers": headers,
                    "rows": table_rows,
                    "totals": None,
                    "bbox": [round(min_x, 4), round(min_y, 4), round(max_x, 4), round(max_y, 4)],
                    "confidence": round(sum(confs) / max(1, len(confs)), 4),
                }
            )
        i = j
    return tables


def _is_meaningful_text(text: str) -> bool:
    cleaned = re.sub(r"[^A-Za-z0-9]", "", text or "")
    return len(cleaned) >= 2 or cleaned.isdigit()


def run_ocr_on_bgr(bgr: np.ndarray, detect_rotation: bool = True) -> OcrPageResult:
    """Preprocess a page image, run RapidOCR, reconstruct tables, and detect handwriting/ambiguity."""
    settings = get_settings()
    conf_thresh = settings.ocr_confidence_threshold
    engine = get_ocr_engine()

    prep: PreprocessedPage = preprocess_page_image(engine, bgr, detect_rotation=detect_rotation)
    h, w = prep.height, prep.width

    raw_res, _ = engine(prep.enhanced_bgr)
    boxes: List[Tuple[List[float], str, float]] = []
    for item in raw_res or []:
        poly, text, conf = item[0], (item[1] or "").strip(), float(item[2])
        if not text:
            continue
        bbox = _poly_to_norm_bbox(poly, w, h)
        boxes.append((bbox, text, conf))

    # Detect ink regions (colored handwriting) and unrecognized scribble/ambiguous stroke clusters
    ink_bboxes, ambiguous_bboxes = detect_ink_and_ambiguous_regions(prep.upright_bgr, boxes, conf_thresh)

    # Focused OCR retry on ink regions that overlap printed text or weren't picked up cleanly
    for ink_box in ink_bboxes:
        x0 = max(0, int((ink_box[0] - 0.015) * w))
        y0 = max(0, int((ink_box[1] - 0.015) * h))
        x1 = min(w, int((ink_box[2] + 0.015) * w))
        y1 = min(h, int((ink_box[3] + 0.015) * h))
        crop = prep.upright_bgr[y0:y1, x0:x1]
        if crop.size == 0:
            continue

        # Isolate colored pen ink onto white background so overlapping black printed text doesn't garble handwriting
        cb, cg, cr = cv2.split(crop)
        c_max = np.maximum(np.maximum(cr, cg), cb).astype(np.int16)
        c_min = np.minimum(np.minimum(cr, cg), cb).astype(np.int16)
        c_chroma = c_max - c_min
        ink_only = crop.copy()
        ink_only[c_chroma <= 24] = [255, 255, 255]
        ink_only = cv2.resize(ink_only, None, fx=1.5, fy=1.5, interpolation=cv2.INTER_CUBIC)

        crop_res, _ = engine(ink_only)
        for item in crop_res or []:
            poly, text, conf = item[0], (item[1] or "").strip(), float(item[2])
            if not text or not _is_meaningful_text(text):
                continue
            cxs = [(p[0] / 1.5) + x0 for p in poly]
            cys = [(p[1] / 1.5) + y0 for p in poly]
            norm = [
                round(max(0.0, min(1.0, min(cxs) / w)), 4),
                round(max(0.0, min(1.0, min(cys) / h)), 4),
                round(max(0.0, min(1.0, max(cxs) / w)), 4),
                round(max(0.0, min(1.0, max(cys) / h)), 4),
            ]
            # Replace overlapping garbled box if isolated ink crop gives cleaner/higher-conf text
            replaced = False
            for idx_b, (eb, et, ec) in enumerate(boxes):
                if _iou(norm, eb) > 0.35:
                    if conf >= ec or len(text) > len(et):
                        boxes[idx_b] = (norm, text, conf)
                    replaced = True
                    break
            if not replaced:
                boxes.append((norm, text, conf))

    # Check if any ambiguous region yields legible text under magnified crop; if not, keep flagged!
    confirmed_ambiguous: List[Dict[str, Any]] = []
    for amb in ambiguous_bboxes:
        covered = any(_iou(amb, b[0]) > 0.35 and b[2] >= conf_thresh and _is_meaningful_text(b[1]) for b in boxes)
        if covered:
            continue
        x0 = max(0, int((amb[0] - 0.01) * w))
        y0 = max(0, int((amb[1] - 0.01) * h))
        x1 = min(w, int((amb[2] + 0.01) * w))
        y1 = min(h, int((amb[3] + 0.01) * h))
        crop = prep.upright_bgr[y0:y1, x0:x1]
        best_crop_conf = 0.0
        best_crop_text = ""
        if crop.size > 0:
            up = cv2.resize(crop, None, fx=1.5, fy=1.5, interpolation=cv2.INTER_CUBIC)
            crop_res, _ = engine(up)
            for item in crop_res or []:
                t = (item[1] or "").strip()
                c = float(item[2])
                if c > best_crop_conf and _is_meaningful_text(t):
                    best_crop_conf = c
                    best_crop_text = t
        if best_crop_conf >= 0.72 and len(best_crop_text) >= 4:
            if not any(_iou(amb, eb) > 0.45 for eb, _, _ in boxes):
                boxes.append((amb, best_crop_text, best_crop_conf))
        else:
            confirmed_ambiguous.append(
                {
                    "bbox": amb,
                    "confidence": round(best_crop_conf, 3),
                    "reason": "Illegible, struck-out, or low-confidence stroke region flagged for manual review (not guessed).",
                }
            )

    # Deduplicate overlapping boxes before row grouping
    dedup_boxes: List[Tuple[List[float], str, float]] = []
    for b in boxes:
        dup_idx = next((i for i, eb in enumerate(dedup_boxes) if _iou(b[0], eb[0]) > 0.50), None)
        if dup_idx is None:
            dedup_boxes.append(b)
        elif b[2] > dedup_boxes[dup_idx][2]:
            dedup_boxes[dup_idx] = b
    boxes = dedup_boxes

    rows = _group_boxes_into_rows(boxes)
    tables = _extract_tables_from_rows(rows)

    ocr_blocks: List[OcrBlock] = []
    handwritten_notes: List[Dict[str, Any]] = []
    lines_out: List[str] = []
    confs: List[float] = []

    for r_idx, row in enumerate(rows):
        row_texts = []
        for c_idx, (bbox, text, conf) in enumerate(row):
            is_hw = any(_iou(bbox, ink) > 0.20 for ink in ink_bboxes)
            # Handwritten text below 0.78 confidence should also be flagged for human review
            eff_thresh = max(conf_thresh, 0.78) if is_hw else conf_thresh
            low_conf = conf < eff_thresh or not _is_meaningful_text(text)
            if low_conf and not any(_iou(bbox, a["bbox"]) > 0.3 for a in confirmed_ambiguous):
                confirmed_ambiguous.append(
                    {
                        "bbox": bbox,
                        "confidence": round(conf, 3),
                        "reason": f"Low OCR confidence ({conf:.2f}) on '{text}' — flagged for review rather than relying on uncertain text.",
                    }
                )
            block_id = f"ocr_{r_idx}_{c_idx}"
            ocr_blocks.append(
                OcrBlock(
                    block_id=block_id,
                    text=text,
                    bbox=bbox,
                    confidence=round(conf, 4),
                    is_handwritten=is_hw,
                    needs_review=low_conf,
                    source="ocr",
                )
            )
            if is_hw and _is_meaningful_text(text):
                handwritten_notes.append(
                    {
                        "text": text,
                        "bbox": bbox,
                        "confidence": round(conf, 4),
                    }
                )
            confs.append(conf)
            row_texts.append(text)
        if row_texts:
            lines_out.append(" | ".join(row_texts) if len(row_texts) > 2 else " ".join(row_texts))

    ok, png_buf = cv2.imencode(".png", prep.upright_bgr)
    upright_png = png_buf.tobytes() if ok else b""
    avg_conf = round(sum(confs) / len(confs), 4) if confs else None

    return OcrPageResult(
        blocks=ocr_blocks,
        tables=tables,
        transcription_text="\n".join(lines_out),
        avg_confidence=avg_conf,
        applied_rotation_deg=prep.applied_rotation_deg,
        deskew_angle_deg=prep.deskew_angle_deg,
        width=w,
        height=h,
        upright_png_bytes=upright_png,
        handwritten_notes=handwritten_notes,
        ambiguous_regions=confirmed_ambiguous,
    )
