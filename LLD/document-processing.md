# Document Processing & Provenance (`backend/app/pipeline/`)

## 1. Per-Page Routing (`classifier.py`)

- PDF pages with `>= 40` native text characters and no large overlaid scan (`>25%` page area) run `native_pdf` (`PyMuPDF` + `pdfplumber`).
- PDF pages with `< 40` native characters (or PNG/JPEG images) run `ocr`.
- Digital PDF pages containing large embedded images run `hybrid_pdf_ocr`, keeping native text and augmenting with OCR handwritten annotations/warnings.

## 2. Image Preprocessing & OCR (`preprocess.py`, `ocr.py`)

1. **Orientation Detection (`0°/90°/180°/270°`)**: Scores OCR bounding box aspect ratios (`width > height` vs vertical boxes), confidence, and upper-page header density across rotations; stores `applied_rotation_deg` and renders upright PNGs so Evidence Viewer bounding boxes match 1:1.
2. **Deskew & Enhancement**: Computes median Hough line angle in `[-10°, +10°]` (`estimate_skew_angle`), applies affine deskew if `|angle| >= 0.35°`, then applies subtle LAB CLAHE contrast normalization and bilateral denoising.
3. **Chroma-Isolated Handwriting Pass & Ambiguity Detection**:
   - Colored pen strokes (`chroma > 32`, excluding dark banner strips) trigger a focused crop OCR pass where low-chroma printed text is masked to white, recovering overlapping handwritten notes cleanly (e.g., `"Recheck freight - hold for review"`).
   - Unrecognized foreground stroke clusters not covered by legible OCR boxes (`>= 140` non-gridline stroke pixels) or OCR boxes below `OCR_CONFIDENCE_THRESHOLD` (`0.62`, or `0.78` for handwriting) emit explicit `AMBIGUOUS_OR_ILLEGIBLE_REGION` records (`severity="needs_review"`, `field_value=None`) — never fabricated guesses.

## 3. Structured Table & Invoice Parsing (`extractor.py`, `invoice_parser.py`)

- **Table Preservation**: Digital PDFs try `pdfplumber` line-based extraction first, then fall back to PyMuPDF word-coordinate row/column clustering (capturing borderless multi-page invoices and the 173-row 12-column GST register). Scanned tables reconstruct column intervals from header X-ranges.
- **Role-Separated Extraction**: Tracks left/right panel headers (`SUPPLIER / BILLED FROM` vs `REFERENCE / DISPATCH`, `BUYER / BILL TO` vs `CONSIGNEE / SHIP TO`, `REGISTRANT PROFILE`) independently so supplier GSTIN, buyer GSTIN, and manufacturer identity stay strictly separated.
- **Null Preservation**: Blank or dash cells (`""`, `"-"`, `"—"`) parse as `None` (never coerced to `0`).
- **Arithmetic Reconciliation**: Compares `sum(line_items.amount)` against `subtotal_amount` and `(subtotal_amount or computed_line_sum) + tax_amount + extra_charges` against `total_amount`. Discrepancies `> 0.05` emit a `TOTAL_MISMATCH` warning with provenance and preserve the printed total untouched.

## 4. Traceable Provenance

Every `StructuredInvoice` field (`provenance_json`), `InvoiceLineItem`, and `ExtractedField` stores:
- `document_id`
- `page_number` (1-based)
- `bbox` (normalized `[x0, y0, x1, y1]` in `[0, 1]`)
- `source_text`
- `confidence`
- `extraction_method` (`native_pdf`, `ocr`, `hybrid_pdf_ocr`)
