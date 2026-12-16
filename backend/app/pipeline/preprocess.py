"""Image preprocessing: EXIF fix, 0/90/180/270 orientation correction, deskewing, CLAHE, and ink-region detection."""

from dataclasses import dataclass
import io
import math
import os
import re
import shutil
import subprocess
import tempfile
from typing import List, Tuple

import cv2
import numpy as np
from PIL import Image, ImageOps


@dataclass
class PreprocessedPage:
    upright_bgr: np.ndarray
    enhanced_bgr: np.ndarray
    applied_rotation_deg: int
    deskew_angle_deg: float
    width: int
    height: int


def decode_image_bytes(data: bytes) -> np.ndarray:
    """Decode PNG/JPEG bytes applying EXIF orientation into upright BGR numpy array."""
    try:
        pil_img = Image.open(io.BytesIO(data))
        pil_img = ImageOps.exif_transpose(pil_img)
        rgb = pil_img.convert("RGB")
        arr = np.array(rgb)
        return cv2.cvtColor(arr, cv2.COLOR_RGB2BGR)
    except Exception as exc:
        raise ValueError(f"Unable to decode image bytes: {exc}") from exc


def rotate_image_90(img: np.ndarray, clockwise_deg: int) -> np.ndarray:
    deg = clockwise_deg % 360
    if deg == 90:
        return cv2.rotate(img, cv2.ROTATE_90_CLOCKWISE)
    if deg == 180:
        return cv2.rotate(img, cv2.ROTATE_180)
    if deg == 270:
        return cv2.rotate(img, cv2.ROTATE_90_COUNTERCLOCKWISE)
    return img


def estimate_skew_angle(gray: np.ndarray) -> float:
    """Estimate small scan skew angle in degrees within [-10, +10]."""
    h, w = gray.shape[:2]
    # Downscale for speed
    scale = min(1.0, 1000.0 / max(h, w))
    small = cv2.resize(gray, (int(w * scale), int(h * scale))) if scale < 1.0 else gray
    blur = cv2.GaussianBlur(small, (5, 5), 0)
    edges = cv2.Canny(blur, 50, 150, apertureSize=3)
    lines = cv2.HoughLinesP(edges, 1, np.pi / 180.0, threshold=100, minLineLength=max(40, small.shape[1] // 8), maxLineGap=15)
    if lines is None or len(lines) == 0:
        return 0.0

    angles = []
    for line in lines:
        x1, y1, x2, y2 = line[0]
        dx = x2 - x1
        dy = y2 - y1
        if abs(dx) < 10:
            continue
        ang = math.degrees(math.atan2(dy, dx))
        if -10.0 <= ang <= 10.0:
            angles.append(ang)
    if len(angles) < 3:
        return 0.0
    med = float(np.median(angles))
    return med if abs(med) >= 0.35 else 0.0


def deskew_bgr(img: np.ndarray, angle_deg: float) -> np.ndarray:
    if abs(angle_deg) < 0.35:
        return img
    h, w = img.shape[:2]
    center = (w / 2.0, h / 2.0)
    mat = cv2.getRotationMatrix2D(center, angle_deg, 1.0)
    return cv2.warpAffine(img, mat, (w, h), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)


def enhance_for_ocr(bgr: np.ndarray, low_memory: bool = False) -> np.ndarray:
    """Apply subtle CLAHE contrast enhancement and denoising for low-contrast scans."""
    lab = cv2.cvtColor(bgr, cv2.COLOR_BGR2LAB)
    l_chan, a_chan, b_chan = cv2.split(lab)
    clahe = cv2.createCLAHE(clipLimit=1.8, tileGridSize=(8, 8))
    cl = clahe.apply(l_chan)
    merged = cv2.merge((cl, a_chan, b_chan))
    enhanced = cv2.cvtColor(merged, cv2.COLOR_LAB2BGR)
    if low_memory:
        return cv2.bilateralFilter(enhanced, 5, 30, 30)
    return cv2.fastNlMeansDenoisingColored(enhanced, None, h=3, hColor=3, templateWindowSize=7, searchWindowSize=15)


def _score_ocr_readability(ocr_engine, bgr: np.ndarray) -> Tuple[float, float, int]:
    """Score an orientation candidate by horizontal box ratio, valid-token readability, and confidence."""
    h, w = bgr.shape[:2]
    scale = min(1.0, 800.0 / max(h, w))
    sample = cv2.resize(bgr, (int(w * scale), int(h * scale))) if scale < 1.0 else bgr
    res, _ = ocr_engine(sample)
    if not res:
        return 0.0, 0.0, 0

    horiz_boxes = 0
    vert_boxes = 0
    confs = []
    alnum_chars = 0
    top_weight = 0.0
    sample_h = sample.shape[0]

    for box, text, conf in res:
        xs = [p[0] for p in box]
        ys = [p[1] for p in box]
        bw = max(xs) - min(xs)
        bh = max(ys) - min(ys)
        if bw >= bh * 1.1:
            horiz_boxes += 1
        elif bh > bw * 1.2:
            vert_boxes += 1
        c = float(conf)
        confs.append(c)
        cleaned = "".join(ch for ch in (text or "") if ch.isalnum())
        alnum_chars += len(cleaned)
        # Headers/titles typically sit in the upper half when upright
        y_center = sum(ys) / 4.0
        if y_center < sample_h * 0.45 and len(cleaned) >= 4:
            top_weight += c * min(len(cleaned), 20)

    mean_conf = sum(confs) / len(confs) if confs else 0.0
    horiz_ratio = horiz_boxes / max(1, horiz_boxes + vert_boxes)
    # Composite score favoring horizontal boxes, high confidence, and legible text
    composite = (horiz_ratio * 2.0) + (mean_conf * 2.5) + min(alnum_chars / 200.0, 1.5) + min(top_weight / 150.0, 0.5)
    return composite, horiz_ratio, len(res)


def _quick_tesseract_text_score(bgr: np.ndarray) -> float:
    """Estimate upright readability confidence using Tesseract TSV mean word confidence."""
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY) if len(bgr.shape) == 3 else bgr
    tess_env = {**os.environ, "OMP_THREAD_LIMIT": "1"}
    with tempfile.NamedTemporaryFile(suffix=".bmp") as tf:
        cv2.imwrite(tf.name, gray)
        try:
            proc = subprocess.run(
                ["tesseract", tf.name, "stdout", "--psm", "6", "tsv"],
                capture_output=True,
                text=True,
                timeout=60,
                env=tess_env,
            )
            confs: List[float] = []
            for row in (proc.stdout or "").splitlines()[1:]:
                cols = row.split("\t")
                if len(cols) >= 12 and cols[11].strip():
                    c = float(cols[10])
                    if c > 0 and re.search(r"[A-Za-z0-9]{2,}", cols[11].strip()):
                        confs.append(c)
            return (sum(confs) / len(confs)) if len(confs) >= 3 else 0.0
        except Exception:
            return 0.0


def detect_rotation_with_tesseract(bgr: np.ndarray) -> int:
    """Detect 0/90/180/270 clockwise rotation via Tesseract OSD in low memory."""
    if not shutil.which("tesseract"):
        return 0
    h, w = bgr.shape[:2]
    scale = min(1.0, 2200.0 / max(h, w))
    sample = cv2.resize(bgr, (int(w * scale), int(h * scale))) if scale < 1.0 else bgr
    gray = cv2.cvtColor(sample, cv2.COLOR_BGR2GRAY) if len(sample.shape) == 3 else sample
    tess_env = {**os.environ, "OMP_THREAD_LIMIT": "1"}
    with tempfile.NamedTemporaryFile(suffix=".bmp") as tf:
        cv2.imwrite(tf.name, gray)
        try:
            proc = subprocess.run(
                ["tesseract", tf.name, "stdout", "--psm", "0"],
                capture_output=True,
                text=True,
                timeout=60,
                env=tess_env,
            )
            out = (proc.stdout or "") + "\n" + (proc.stderr or "")
            m = re.search(r"Rotate:\s*(0|90|180|270)", out)
            if m:
                deg = int(m.group(1))
                if deg == 0:
                    return 0
                c_match = re.search(r"Orientation confidence:\s*([0-9.]+)", out)
                osd_conf = float(c_match.group(1)) if c_match else 0.0
                if osd_conf >= 5.0:
                    return deg
                # Verify borderline OSD decisions so upright pages are never inverted
                base_sc = _quick_tesseract_text_score(sample)
                rot_sc = _quick_tesseract_text_score(rotate_image_90(sample, deg))
                return deg if rot_sc > base_sc + 5.0 else 0
        except Exception:
            return 0
    return 0


def detect_and_fix_orientation(ocr_engine, bgr: np.ndarray, use_tesseract_osd: bool = False) -> Tuple[np.ndarray, int]:
    """Detect 0/90/180/270 rotation using Tesseract OSD (low memory) or OCR box geometry scoring."""
    if use_tesseract_osd and shutil.which("tesseract"):
        deg = detect_rotation_with_tesseract(bgr)
        if deg in (90, 180, 270):
            return rotate_image_90(bgr, deg), deg
        return bgr, 0

    base_score, horiz_ratio, box_count = _score_ocr_readability(ocr_engine, bgr)
    h, w = bgr.shape[:2]
    candidates = [0]
    if horiz_ratio < 0.65 or (w > h and box_count > 5 and horiz_ratio < 0.85):
        candidates.extend([90, 270, 180])
    elif base_score < 3.6:
        candidates.extend([180, 90, 270])

    if len(candidates) == 1:
        return bgr, 0

    best_deg = 0
    best_score = base_score
    for deg in candidates[1:]:
        rot = rotate_image_90(bgr, deg)
        sc, hr, _ = _score_ocr_readability(ocr_engine, rot)
        if sc > best_score + 0.15:
            best_score = sc
            best_deg = deg
            if hr >= 0.90 and sc >= 5.2:
                break

    if best_deg != 0:
        return rotate_image_90(bgr, best_deg), best_deg
    return bgr, 0


def preprocess_page_image(
    ocr_engine, bgr: np.ndarray, detect_rotation: bool = True, low_memory: bool = False
) -> PreprocessedPage:
    """Run full preprocessing (orientation -> deskew -> contrast enhancement)."""
    rot_deg = 0
    upright = bgr
    if detect_rotation and (low_memory or ocr_engine is not None):
        upright, rot_deg = detect_and_fix_orientation(ocr_engine, bgr, use_tesseract_osd=low_memory)

    gray = cv2.cvtColor(upright, cv2.COLOR_BGR2GRAY)
    skew = estimate_skew_angle(gray)
    if abs(skew) >= 0.35:
        upright = deskew_bgr(upright, skew)

    enhanced = upright if low_memory else enhance_for_ocr(upright, low_memory=low_memory)
    h, w = upright.shape[:2]
    return PreprocessedPage(
        upright_bgr=upright,
        enhanced_bgr=enhanced,
        applied_rotation_deg=rot_deg,
        deskew_angle_deg=round(skew, 2),
        width=w,
        height=h,
    )


def detect_ink_and_ambiguous_regions(
    bgr: np.ndarray,
    ocr_boxes: List[Tuple[List[float], str, float]],
    conf_threshold: float,
) -> Tuple[List[List[float]], List[List[float]]]:
    """
    Identify:
    1) Colored/handwritten ink regions (e.g., blue pen notes) in normalized [x0, y0, x1, y1].
    2) Unrecognized stroke clusters (scribbles/struck-out marks) not covered by legible OCR boxes.
    """
    h, w = bgr.shape[:2]
    b_ch, g_ch, r_ch = cv2.split(bgr)
    max_rgb = np.maximum(np.maximum(r_ch, g_ch), b_ch).astype(np.int16)
    min_rgb = np.minimum(np.minimum(r_ch, g_ch), b_ch).astype(np.int16)
    chroma = max_rgb - min_rgb
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)

    # Strong pen ink: noticeable chroma (>32) AND dark/medium strokes (gray < 205), excluding dark solid banners
    ink_mask = ((chroma > 32) & (gray < 205) & (gray > 25)).astype(np.uint8) * 255
    ink_mask[: int(h * 0.10), :] = 0
    ink_mask[int(h * 0.95) :, :] = 0

    # Mask out solid dark table header bars (wide horizontal dark bands where mean gray < 95)
    row_means = gray.mean(axis=1)
    dark_rows = row_means < 110
    ink_mask[dark_rows, :] = 0

    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (22, 10))
    dilated = cv2.dilate(ink_mask, kernel, iterations=1)
    contours, _ = cv2.findContours(dilated, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)

    ink_bboxes: List[List[float]] = []
    for cnt in contours:
        x, y, cw, ch = cv2.boundingRect(cnt)
        if cw < 30 or ch < 12 or cw > w * 0.85:
            continue
        area_ratio = cv2.countNonZero(ink_mask[y : y + ch, x : x + cw]) / max(1, cw * ch)
        if area_ratio < 0.015 or area_ratio > 0.72:
            continue
        ink_bboxes.append([round(x / w, 4), round(y / h, 4), round((x + cw) / w, 4), round((y + ch) / h, 4)])

    # Check foreground dark/colored strokes outside ALL OCR boxes for illegible/struck-out scribbles
    _, fg = cv2.threshold(gray, 195, 255, cv2.THRESH_BINARY_INV)
    fg[: int(h * 0.10), :] = 0
    fg[int(h * 0.95) :, :] = 0
    # Exclude dark header bands (and 12px margin around them) from scribble detection
    dark_band_mask = np.zeros_like(fg)
    dark_band_mask[dark_rows, :] = 255
    dark_band_mask = cv2.dilate(dark_band_mask, cv2.getStructuringElement(cv2.MORPH_RECT, (1, 24)))
    fg = cv2.subtract(fg, dark_band_mask)

    # Remove straight horizontal/vertical table rules using morphological opening
    h_kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (max(40, w // 12), 1))
    v_kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (1, max(40, h // 12)))
    h_lines = cv2.morphologyEx(fg, cv2.MORPH_OPEN, h_kernel)
    v_lines = cv2.morphologyEx(fg, cv2.MORPH_OPEN, v_kernel)
    fg_no_lines = cv2.subtract(fg, cv2.bitwise_or(h_lines, v_lines))

    # Mask out every legible OCR box (including valid single digits)
    for bbox, text, conf in ocr_boxes:
        cleaned = "".join(ch for ch in (text or "") if ch.isalnum())
        if conf >= conf_threshold and (len(cleaned) >= 2 or cleaned.isdigit()):
            x0 = max(0, int(bbox[0] * w) - 10)
            y0 = max(0, int(bbox[1] * h) - 8)
            x1 = min(w, int(bbox[2] * w) + 10)
            y1 = min(h, int(bbox[3] * h) + 8)
            fg_no_lines[y0:y1, x0:x1] = 0

    fg_dilated = cv2.dilate(fg_no_lines, cv2.getStructuringElement(cv2.MORPH_RECT, (18, 12)), iterations=1)
    scribble_contours, _ = cv2.findContours(fg_dilated, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)

    ambiguous_bboxes: List[List[float]] = []
    for cnt in scribble_contours:
        x, y, cw, ch = cv2.boundingRect(cnt)
        if cw < 45 or ch < 16 or cw > w * 0.7 or ch > h * 0.35:
            continue
        stroke_px = cv2.countNonZero(fg_no_lines[y : y + ch, x : x + cw])
        density = stroke_px / max(1, cw * ch)
        if stroke_px >= 140 and 0.03 <= density <= 0.65:
            norm = [round(x / w, 4), round(y / h, 4), round((x + cw) / w, 4), round((y + ch) / h, 4)]
            if not any(_iou(norm, existing) > 0.3 for existing in ambiguous_bboxes):
                ambiguous_bboxes.append(norm)

    return ink_bboxes, ambiguous_bboxes


def _iou(a: List[float], b: List[float]) -> float:
    ix0, iy0 = max(a[0], b[0]), max(a[1], b[1])
    ix1, iy1 = min(a[2], b[2]), min(a[3], b[3])
    if ix1 <= ix0 or iy1 <= iy0:
        return 0.0
    inter = (ix1 - ix0) * (iy1 - iy0)
    area_a = max(1e-6, (a[2] - a[0]) * (a[3] - a[1]))
    area_b = max(1e-6, (b[2] - b[0]) * (b[3] - b[1]))
    return inter / max(1e-6, area_a + area_b - inter)
