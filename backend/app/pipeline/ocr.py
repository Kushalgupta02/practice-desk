"""OCR engine wrapper, scanned table reconstruction, and handwriting/ambiguity detection."""

from dataclasses import dataclass, field
import gc
import os
import re
import shutil
import subprocess
import tempfile
from typing import Any, Dict, List, Optional, Tuple

import cv2
import numpy as np
from rapidocr_onnxruntime import RapidOCR
from rapidocr_onnxruntime.ch_ppocr_rec import TextRecognizer
from rapidocr_onnxruntime.main import DEFAULT_CFG_PATH, read_yaml, update_model_path

from app.config import get_settings
from app.pipeline.preprocess import (
    PreprocessedPage,
    detect_ink_and_ambiguous_regions,
    preprocess_page_image,
)

_ocr_singleton: Optional[RapidOCR] = None
_rec_only_singleton: Optional[TextRecognizer] = None


def get_ocr_engine() -> RapidOCR:
    """Lazy-load full RapidOCR ONNX engine once per process."""
    global _ocr_singleton
    if _ocr_singleton is None:
        _ocr_singleton = RapidOCR()
    return _ocr_singleton


def get_rec_only_engine() -> TextRecognizer:
    """Lazy-load lightweight RapidOCR TextRecognizer-only (~135 MB RSS) for low-memory environments."""
    global _rec_only_singleton
    if _rec_only_singleton is None:
        cfg = update_model_path(read_yaml(DEFAULT_CFG_PATH))
        cfg["Rec"]["rec_batch_num"] = 1
        cfg["Rec"]["intra_op_num_threads"] = 1
        cfg["Rec"]["inter_op_num_threads"] = 1
        _rec_only_singleton = TextRecognizer(cfg["Rec"])
    return _rec_only_singleton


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


def _run_tesseract_tsv_words(bgr: np.ndarray, psm: int = 3) -> List[Tuple[int, int, int, int, int, int, int, str, float]]:
    """Run Tesseract TSV extraction in a single-threaded subprocess so memory returns immediately."""
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY) if len(bgr.shape) == 3 else bgr
    tess_env = {**os.environ, "OMP_THREAD_LIMIT": "1"}
    with tempfile.NamedTemporaryFile(suffix=".bmp") as tf:
        cv2.imwrite(tf.name, gray)
        proc = subprocess.run(
            ["tesseract", tf.name, "stdout", "--psm", str(psm), "tsv"],
            capture_output=True,
            text=True,
            timeout=120,
            env=tess_env,
        )
    words: List[Tuple[int, int, int, int, int, int, int, str, float]] = []
    for row in (proc.stdout or "").splitlines()[1:]:
        cols = row.split("\t")
        if len(cols) < 12:
            continue
        txt = cols[11].strip()
        try:
            conf = float(cols[10])
        except ValueError:
            continue
        if not txt or conf < 0:
            continue
        words.append(
            (
                int(cols[2]),
                int(cols[3]),
                int(cols[4]),
                int(cols[6]),
                int(cols[7]),
                int(cols[8]),
                int(cols[9]),
                txt,
                conf / 100.0,
            )
        )
    words.sort(key=lambda item: (item[0], item[1], item[2], item[3]))
    return words


def _refine_word_with_rec(
    rec_engine: TextRecognizer, bgr: np.ndarray, x0: int, y0: int, x1: int, y1: int, txt: str, conf: float
) -> Tuple[str, float]:
    """Refine numeric, identifier, or low-confidence single word tokens via white-bordered TextRecognizer crop."""
    if not (re.search(r"[0-9]", txt) or conf < 0.78):
        return txt, conf
    h, w = bgr.shape[:2]
    px0, py0 = max(0, x0 - 1), max(0, y0 - 2)
    px1, py1 = min(w, x1 + 1), min(h, y1 + 2)
    crop = bgr[py0:py1, px0:px1]
    if crop.size == 0:
        return txt, conf
    bordered = cv2.copyMakeBorder(crop, 4, 4, 8, 8, cv2.BORDER_CONSTANT, value=(255, 255, 255))
    res, _ = rec_engine([bordered])
    if res and res[0][0].strip():
        rt, rc = res[0][0].strip(), float(res[0][1])
        if rc >= 0.72 and abs(len(rt) - len(txt)) <= max(3, int(len(txt) * 0.45)):
            return rt, rc
    return txt, conf


def _extract_tesseract_cell_boxes(
    bgr: np.ndarray, rec_engine: TextRecognizer, w: int, h: int, refine_words: bool = True, psm: int = 3
) -> List[Tuple[List[float], str, float]]:
    """Convert Tesseract word TSV into spacing-preserving table cell bounding boxes."""
    words = _run_tesseract_tsv_words(bgr, psm=psm)
    spans: List[Dict[str, Any]] = []
    for blk, par, line, x0, y0, bw, bh, txt, conf in words:
        x1, y1 = x0 + bw, y0 + bh
        if refine_words:
            txt, conf = _refine_word_with_rec(rec_engine, bgr, x0, y0, x1, y1, txt, conf)
        key = (blk, par, line)
        if spans and spans[-1]["key"] == key and (x0 - spans[-1]["x1"]) <= max(12, spans[-1]["h"] * 0.95):
            prev = spans[-1]
            prev["txt"] += " " + txt
            prev["x1"] = max(prev["x1"], x1)
            prev["y0"] = min(prev["y0"], y0)
            prev["y1"] = max(prev["y1"], y1)
            prev["h"] = max(prev["h"], bh)
            prev["confs"].append(conf)
        else:
            spans.append({"key": key, "x0": x0, "y0": y0, "x1": x1, "y1": y1, "h": bh, "txt": txt, "confs": [conf]})

    boxes: List[Tuple[List[float], str, float]] = []
    for sp in spans:
        text = sp["txt"].strip()
        if not text:
            continue
        bbox = [
            round(max(0.0, min(1.0, sp["x0"] / w)), 4),
            round(max(0.0, min(1.0, sp["y0"] / h)), 4),
            round(max(0.0, min(1.0, sp["x1"] / w)), 4),
            round(max(0.0, min(1.0, sp["y1"] / h)), 4),
        ]
        avg_c = sum(sp["confs"]) / len(sp["confs"])
        boxes.append((bbox, text, avg_c))
    return boxes


def _segment_ink_rows_for_rec(
    rec_engine: TextRecognizer, ink_only: np.ndarray, ink_chroma: np.ndarray
) -> List[Tuple[str, float, int, int]]:
    """Slice multi-line handwritten ink crop horizontally and recognize lines one at a time."""
    h_crop, w_crop = ink_only.shape[:2]
    row_sum = (ink_chroma > 20).astype(np.uint8).sum(axis=1)
    segs: List[Tuple[int, int]] = []
    in_seg, start = False, 0
    for r_i, val in enumerate(row_sum):
        if val > 2 and not in_seg:
            in_seg, start = True, r_i
        elif val <= 2 and in_seg:
            if r_i - start >= 6:
                segs.append((max(0, start - 3), min(h_crop, r_i + 3)))
            in_seg = False
    if in_seg and h_crop - start >= 6:
        segs.append((max(0, start - 3), h_crop))
    if not segs:
        segs = [(0, h_crop)]

    results: List[Tuple[str, float, int, int]] = []
    for sy0, sy1 in segs:
        sub = cv2.resize(ink_only[sy0:sy1, :w_crop], None, fx=1.5, fy=1.5, interpolation=cv2.INTER_CUBIC)
        res, _ = rec_engine([sub])
        if res and res[0][0].strip():
            results.append((res[0][0].strip(), float(res[0][1]), sy0, sy1))
    return results


def _merge_box(boxes: List[Tuple[List[float], str, float]], norm: List[float], text: str, conf: float) -> None:
    for idx_b, (eb, et, ec) in enumerate(boxes):
        if _iou(norm, eb) > 0.35:
            if conf >= ec or len(text) > len(et):
                boxes[idx_b] = (norm, text, conf)
            return
    boxes.append((norm, text, conf))


def run_ocr_on_bgr(bgr: np.ndarray, detect_rotation: bool = True) -> OcrPageResult:
    """Preprocess a page image, run OCR (low-memory Tesseract+TextRecognizer or full RapidOCR), and reconstruct tables."""
    settings = get_settings()
    conf_thresh = settings.ocr_confidence_threshold
    use_low_mem = settings.low_memory_mode and bool(shutil.which("tesseract"))

    engine = None if use_low_mem else get_ocr_engine()
    rec_engine = get_rec_only_engine() if use_low_mem else None

    prep: PreprocessedPage = preprocess_page_image(engine, bgr, detect_rotation=detect_rotation, low_memory=use_low_mem)
    h, w = prep.height, prep.width

    boxes: List[Tuple[List[float], str, float]] = []
    if use_low_mem and rec_engine is not None:
        boxes = _extract_tesseract_cell_boxes(prep.upright_bgr, rec_engine, w, h, refine_words=True)
    else:
        raw_res, _ = engine(prep.enhanced_bgr)
        for item in raw_res or []:
            poly, text, conf = item[0], (item[1] or "").strip(), float(item[2])
            if not text:
                continue
            boxes.append((_poly_to_norm_bbox(poly, w, h), text, conf))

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

        if use_low_mem and rec_engine is not None:
            ink_up = cv2.resize(ink_only, None, fx=1.5, fy=1.5, interpolation=cv2.INTER_CUBIC)
            cw_up, ch_up = ink_up.shape[1], ink_up.shape[0]
            tess_spans = _extract_tesseract_cell_boxes(ink_up, rec_engine, cw_up, ch_up, refine_words=False, psm=6)
            rec_lines = _segment_ink_rows_for_rec(rec_engine, ink_only, c_chroma)
            best_tess = max((c for _, t, c in tess_spans if _is_meaningful_text(t)), default=0.0)
            best_rec = max((c for t, c, _, _ in rec_lines if _is_meaningful_text(t)), default=0.0)
            if best_tess >= best_rec and tess_spans:
                for tb, text, conf in tess_spans:
                    if not _is_meaningful_text(text):
                        continue
                    norm = [
                        round(max(0.0, min(1.0, (tb[0] * (x1 - x0) + x0) / w)), 4),
                        round(max(0.0, min(1.0, (tb[1] * (y1 - y0) + y0) / h)), 4),
                        round(max(0.0, min(1.0, (tb[2] * (x1 - x0) + x0) / w)), 4),
                        round(max(0.0, min(1.0, (tb[3] * (y1 - y0) + y0) / h)), 4),
                    ]
                    _merge_box(boxes, norm, text, conf)
            else:
                for text, conf, sy0, sy1 in rec_lines:
                    if not _is_meaningful_text(text):
                        continue
                    norm = [
                        round(max(0.0, min(1.0, x0 / w)), 4),
                        round(max(0.0, min(1.0, (y0 + sy0) / h)), 4),
                        round(max(0.0, min(1.0, x1 / w)), 4),
                        round(max(0.0, min(1.0, (y0 + sy1) / h)), 4),
                    ]
                    _merge_box(boxes, norm, text, conf)
        else:
            ink_up = cv2.resize(ink_only, None, fx=1.5, fy=1.5, interpolation=cv2.INTER_CUBIC)
            crop_res, _ = engine(ink_up)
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
                _merge_box(boxes, norm, text, conf)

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
            if use_low_mem and rec_engine is not None:
                res, _ = rec_engine([up])
                for t_raw, c_raw in res or []:
                    t = (t_raw or "").strip()
                    c = float(c_raw)
                    if c > best_crop_conf and _is_meaningful_text(t):
                        best_crop_conf = c
                        best_crop_text = t
            else:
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
    applied_rot = prep.applied_rotation_deg
    deskew_ang = prep.deskew_angle_deg
    del prep
    gc.collect()

    return OcrPageResult(
        blocks=ocr_blocks,
        tables=tables,
        transcription_text="\n".join(lines_out),
        avg_confidence=avg_conf,
        applied_rotation_deg=applied_rot,
        deskew_angle_deg=deskew_ang,
        width=w,
        height=h,
        upright_png_bytes=upright_png,
        handwritten_notes=handwritten_notes,
        ambiguous_regions=confirmed_ambiguous,
    )
