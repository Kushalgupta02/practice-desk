"""File validation (extension, MIME, magic bytes, size) and page-level extraction routing."""

from dataclasses import dataclass
from typing import Optional

import fitz  # PyMuPDF

ALLOWED_EXTENSIONS = {"pdf", "png", "jpg", "jpeg"}
ALLOWED_MIMES = {
    "application/pdf",
    "image/png",
    "image/jpeg",
    "image/jpg",
    "application/octet-stream",  # tolerated ONLY when extension + magic bytes match
}


class UploadValidationError(Exception):
    """Raised when an uploaded file fails format, magic-byte, or size validation."""

    def __init__(self, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code


class CorruptDocumentError(Exception):
    """Raised in worker when a PDF or image cannot be decoded."""


@dataclass
class ValidatedUpload:
    extension: str
    mime_type: str
    size_bytes: int


def validate_upload_bytes(
    filename: str,
    content_type: Optional[str],
    data: bytes,
    max_bytes: int,
) -> ValidatedUpload:
    """Validate upload extension, non-empty size, max size, MIME, and magic header bytes."""
    if not filename or "." not in filename:
        raise UploadValidationError("Filename must include a supported extension (.pdf, .png, .jpg, .jpeg)", 400)

    ext = filename.rsplit(".", 1)[-1].lower().strip()
    if ext not in ALLOWED_EXTENSIONS:
        raise UploadValidationError(
            f"Unsupported file extension '.{ext}'. Allowed: PDF, PNG, JPEG.",
            415,
        )

    size_bytes = len(data)
    if size_bytes == 0:
        raise UploadValidationError("Uploaded file is empty (0 bytes).", 400)
    if size_bytes > max_bytes:
        raise UploadValidationError(
            f"File exceeds maximum size limit of {max_bytes // (1024 * 1024)} MB.",
            413,
        )

    mime = (content_type or "").lower().split(";")[0].strip()
    if mime and mime not in ALLOWED_MIMES:
        raise UploadValidationError(f"Unsupported MIME type '{mime}'. Allowed: PDF, PNG, JPEG.", 415)

    # Verify magic bytes match claimed extension
    if ext == "pdf":
        if not data.lstrip()[:8].startswith(b"%PDF-"):
            raise UploadValidationError("File extension is .pdf but content does not start with %PDF- header.", 400)
        resolved_mime = "application/pdf"
    elif ext == "png":
        if not data.startswith(b"\x89PNG\r\n\x1a\n"):
            raise UploadValidationError("File extension is .png but PNG signature is invalid.", 400)
        resolved_mime = "image/png"
    else:
        if not data.startswith(b"\xff\xd8\xff"):
            raise UploadValidationError("File extension is JPEG but JPEG signature is invalid.", 400)
        resolved_mime = "image/jpeg"

    return ValidatedUpload(extension=ext, mime_type=resolved_mime, size_bytes=size_bytes)


def classify_pdf_page(page: fitz.Page) -> str:
    """Route a PDF page to 'native_pdf', 'hybrid_pdf_ocr', or 'ocr'."""
    text = (page.get_text("text") or "").strip()
    images = page.get_images(full=False)
    if len(text) < 40:
        return "ocr"
    if images:
        # Check whether any embedded image covers a significant area (possible scan/handwriting overlay)
        page_area = max(1.0, float(page.rect.width * page.rect.height))
        for img_info in images:
            try:
                rects = page.get_image_rects(img_info[0])
                for r in rects:
                    if (r.width * r.height) / page_area > 0.25:
                        return "hybrid_pdf_ocr"
            except Exception:
                continue
    return "native_pdf"


def infer_document_type(full_text: str, filename: str = "") -> str:
    """Heuristic document type classification using document header/title signals before body prose."""
    low = (full_text or "").lower()
    head = low[:500]
    fname = (filename or "").lower()
    if "credit note" in head or "goods return" in head or "credit_note" in fname:
        return "credit_note"
    if "gst registration" in head or "registrant profile" in head:
        return "gst_registration"
    if "section-wise invoice register" in head or "export basis: tax line" in head or "register" in fname:
        return "register"
    if "receiving desk" in head or "shipment receiving packet" in head or "receiving_log" in fname:
        return "receiving_log"
    if "incident notice" in head or "incident intake" in head or "service_notice" in fname:
        return "notice"
    if "service agreement" in head or ("section 01" in low and "applicability" in low) or "agreement" in fname:
        return "agreement"
    if "tax invoice" in head or "invoice" in head or "bill to" in low or "supplier" in low:
        return "invoice"
    return "general_document"
