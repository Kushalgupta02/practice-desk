"""Generic structured invoice, credit-note, and entity-role extractor with provenance and math reconciliation."""

from dataclasses import dataclass, field
import re
from typing import Any, Dict, List, Optional, Tuple

from app.pipeline.extractor import ExtractedDocumentData, ExtractedPageData

_NUM_RE = re.compile(r"[-+]?\d[\d,]*\.?\d*")
_QTY_UOM_RE = re.compile(r"^\s*([-+]?\d[\d,]*\.?\d*)\s*([A-Za-z]+)?\s*$")
_DATE_RE = re.compile(
    r"\b(\d{1,2}\s+(?:JAN|FEB|MAR|APR|MAY|JUN|JUL|AUG|SEP|OCT|NOV|DEC)[A-Za-z]*\s+\d{4}|\d{1,2}[/-]\d{1,2}[/-]\d{2,4}|\d{4}-\d{2}-\d{2})\b",
    re.IGNORECASE,
)
_CURRENCY_RE = re.compile(r"\b(INR|USD|EUR|GBP|SGD|AUD)\b")


def _parse_float(raw: Optional[str]) -> Optional[float]:
    """Parse numeric value preserving None for missing/blank cells (never converting missing to 0)."""
    if raw is None:
        return None
    s = raw.strip()
    if not s or s in ("-", "--", "—", "–", "N/A", "NA", "null", "None"):
        return None
    m = _NUM_RE.search(s.replace(" ", ""))
    if not m:
        return None
    try:
        return float(m.group(0).replace(",", ""))
    except ValueError:
        return None


def _parse_qty_uom(raw: Optional[str]) -> Tuple[Optional[float], Optional[str]]:
    if not raw or not raw.strip():
        return None, None
    m = _QTY_UOM_RE.match(raw.strip())
    if not m:
        return _parse_float(raw), None
    qty = _parse_float(m.group(1))
    uom = m.group(2).upper() if m.group(2) else None
    return qty, uom


def _norm_label(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


def _extract_after_colon(text: str) -> Optional[str]:
    if ":" not in text:
        return None
    val = text.split(":", 1)[1].strip()
    return val or None


@dataclass
class ParsedFieldProvenance:
    value: Optional[str]
    page_number: int
    bbox: Optional[List[float]]
    source_text: str
    confidence: Optional[float]
    extraction_method: str


@dataclass
class ParsedLineItem:
    line_index: int
    page_number: int
    sku: Optional[str]
    description: str
    hsn: Optional[str]
    uom: Optional[str]
    quantity: Optional[float]
    unit_price: Optional[float]
    tax_rate: Optional[float]
    amount: Optional[float]
    confidence: Optional[float]
    bbox: Optional[List[float]]
    source_text: str


@dataclass
class ParsedInvoiceBundle:
    doc_kind: str
    vendor_name: Optional[str] = None
    vendor_gstin: Optional[str] = None
    buyer_name: Optional[str] = None
    buyer_gstin: Optional[str] = None
    manufacturer_name: Optional[str] = None
    manufacturer_gstin: Optional[str] = None
    invoice_number: Optional[str] = None
    original_invoice_ref: Optional[str] = None
    invoice_date: Optional[str] = None
    currency: Optional[str] = None
    subtotal_amount: Optional[float] = None
    tax_amount: Optional[float] = None
    total_amount: Optional[float] = None
    computed_line_sum: Optional[float] = None
    has_total_mismatch: bool = False
    mismatch_details: Optional[str] = None
    provenance: Dict[str, Any] = field(default_factory=dict)
    line_items: List[ParsedLineItem] = field(default_factory=list)


@dataclass
class ExtractedEntityOrWarning:
    page_number: int
    category: str  # field | entity | warning | ambiguous_region | handwritten_note
    field_name: str
    field_value: Optional[str]
    severity: str  # info | warning | needs_review
    confidence: Optional[float]
    extraction_method: str
    bbox: Optional[List[float]]
    source_text: str
    metadata: Dict[str, Any] = field(default_factory=dict)


def _assign_block_lines(page: ExtractedPageData) -> List[Tuple[str, List[float], float, str]]:
    """Return ordered (line_text, bbox, confidence, method) entries for a page."""
    out: List[Tuple[str, List[float], float, str]] = []
    for blk in page.blocks:
        txt = (blk.get("text") or "").strip()
        if not txt:
            continue
        bbox = blk.get("bbox") or [0.0, 0.0, 1.0, 1.0]
        conf = blk.get("confidence")
        src = blk.get("source") or page.extraction_method
        # Split multi-line native blocks while preserving block bbox
        for line in txt.splitlines():
            line_clean = line.strip()
            if line_clean:
                out.append((line_clean, bbox, float(conf) if conf is not None else 1.0, src))
    return out


def _map_table_columns(headers: List[str]) -> Dict[str, int]:
    mapping: Dict[str, int] = {}
    for idx, h in enumerate(headers):
        norm = _norm_label(h)
        if not norm:
            continue
        if "sku" in norm or norm in ("code", "itemcode"):
            mapping.setdefault("sku", idx)
        elif any(k in norm for k in ("description", "goods", "particular", "item", "service")):
            mapping.setdefault("description", idx)
        elif "hsn" in norm or "sac" in norm:
            mapping.setdefault("hsn", idx)
        elif "qty" in norm or "quantity" in norm:
            mapping.setdefault("qty", idx)
        elif any(k in norm for k in ("rate", "unitprice", "price")):
            mapping.setdefault("unit_price", idx)
        elif "gst" in norm or "taxrate" in norm:
            mapping.setdefault("tax_rate", idx)
        elif any(k in norm for k in ("taxable", "amount", "total", "gross")):
            mapping["amount"] = idx
    return mapping


def _extract_invoice_data(doc_data: ExtractedDocumentData) -> Tuple[Optional[ParsedInvoiceBundle], List[ExtractedEntityOrWarning]]:
    """Extract structured invoice/credit-note fields, entity roles, warnings, and line items."""
    is_invoice_like = doc_data.document_type in ("invoice", "credit_note")
    doc_kind = "credit_note" if doc_data.document_type == "credit_note" else "invoice"
    bundle = ParsedInvoiceBundle(doc_kind=doc_kind)
    records: List[ExtractedEntityOrWarning] = []
    extra_charges = 0.0

    def set_field(key: str, value: Optional[str], page_no: int, bbox: Optional[List[float]], src: str, conf: Optional[float], method: str) -> None:
        if not value:
            return
        if getattr(bundle, key, None) is None:
            setattr(bundle, key, value.strip())
            bundle.provenance[key] = {
                "value": value.strip(),
                "page_number": page_no,
                "bbox": bbox,
                "source_text": src,
                "confidence": conf,
                "extraction_method": method,
            }

    # First pass: collect handwritten notes, ambiguous regions, and entity/header fields per page
    for pg in doc_data.pages:
        for hw in pg.handwritten_notes:
            records.append(
                ExtractedEntityOrWarning(
                    page_number=pg.page_number,
                    category="handwritten_note",
                    field_name="handwritten_note",
                    field_value=hw.get("text"),
                    severity="info",
                    confidence=hw.get("confidence"),
                    extraction_method=pg.extraction_method,
                    bbox=hw.get("bbox"),
                    source_text=hw.get("text") or "",
                )
            )
        for amb in pg.ambiguous_regions:
            records.append(
                ExtractedEntityOrWarning(
                    page_number=pg.page_number,
                    category="ambiguous_region",
                    field_name="AMBIGUOUS_OR_ILLEGIBLE_REGION",
                    field_value=None,
                    severity="needs_review",
                    confidence=amb.get("confidence"),
                    extraction_method=pg.extraction_method,
                    bbox=amb.get("bbox"),
                    source_text=amb.get("reason") or "Uncertain or illegible region flagged for review.",
                )
            )

        # Track left vs right column section context on the page
        col_section = {"left": "top", "right": "top"}
        lines = _assign_block_lines(pg)
        pending_header_lines: List[Tuple[str, List[float], float, str, str]] = []

        # Also inspect OCR/native rows via blocks directly so two-column cards stay separate
        for idx, (line, bbox, conf, method) in enumerate(lines):
            col = "left" if ((bbox[0] + bbox[2]) / 2.0) < 0.48 else "right"
            low = line.lower()
            norm = _norm_label(line)

            # Detect section banners
            if any(k in norm for k in ("supplierbilledfrom", "billedfrom")) or norm == "supplier":
                col_section[col] = "supplier"
                continue
            if any(k in norm for k in ("buyerbillto", "billto")) or norm == "buyer":
                col_section[col] = "buyer"
                continue
            if any(k in norm for k in ("consigneeshipto", "shipto")):
                col_section[col] = "consignee"
                continue
            if "referencedispatch" in norm:
                col_section[col] = "reference"
                continue
            if "registrantprofile" in norm:
                col_section[col] = "registrant"
                continue
            if "taxandsettlement" in norm:
                col_section[col] = "summary"
                continue

            # Header date / currency / invoice number
            if bundle.invoice_date is None:
                dm = _DATE_RE.search(line)
                if dm and ("date" in low or "|" in line or (pg.page_number == 1 and bbox[1] < 0.25)):
                    set_field("invoice_date", dm.group(1), pg.page_number, bbox, line, conf, method)
            if bundle.currency is None:
                cm = _CURRENCY_RE.search(line)
                if cm:
                    set_field("currency", cm.group(1).upper(), pg.page_number, bbox, line, conf, method)

            if bundle.invoice_number is None:
                if "document no" in low or "documentno" in norm:
                    val = _extract_after_colon(line)
                    if val:
                        set_field("invoice_number", val, pg.page_number, bbox, line, conf, method)
                elif re.match(r"^(?:invoice|credit\s*note)\s*([A-Z]{1,6}-[A-Z0-9-]+)$", line.strip(), re.IGNORECASE):
                    m_inv = re.match(r"^(?:invoice|credit\s*note)\s*([A-Z]{1,6}-[A-Z0-9-]+)$", line.strip(), re.IGNORECASE)
                    if m_inv:
                        set_field("invoice_number", m_inv.group(1), pg.page_number, bbox, line, conf, method)
                elif "|" in line and bbox[1] < 0.16:
                    first_tok = line.split("|", 1)[0].strip()
                    if re.match(r"^[A-Z]{2,6}-[A-Z0-9-]+$", first_tok):
                        set_field("invoice_number", first_tok, pg.page_number, bbox, line, conf, method)

            if bundle.original_invoice_ref is None and ("original invoice" in low or "originalinvoice" in norm):
                val = _extract_after_colon(line)
                if val:
                    set_field("original_invoice_ref", val, pg.page_number, bbox, line, conf, method)

            # Handle GST Registration entity fields (match prefix labels, not prose mentions)
            if doc_data.document_type == "gst_registration":
                if norm.startswith("legalname"):
                    val = _extract_after_colon(line)
                    if val:
                        records.append(
                            ExtractedEntityOrWarning(
                                page_number=pg.page_number,
                                category="entity",
                                field_name="gst_registrant_legal_name",
                                field_value=val,
                                severity="info",
                                confidence=conf,
                                extraction_method=method,
                                bbox=bbox,
                                source_text=line,
                            )
                        )
                elif norm.startswith("tradename"):
                    val = _extract_after_colon(line)
                    if val:
                        records.append(
                            ExtractedEntityOrWarning(
                                page_number=pg.page_number,
                                category="entity",
                                field_name="gst_registrant_trade_name",
                                field_value=val,
                                severity="info",
                                confidence=conf,
                                extraction_method=method,
                                bbox=bbox,
                                source_text=line,
                            )
                        )
                elif norm.startswith("gstin"):
                    val = _extract_after_colon(line)
                    if val:
                        records.append(
                            ExtractedEntityOrWarning(
                                page_number=pg.page_number,
                                category="entity",
                                field_name="gst_registrant_gstin",
                                field_value=val,
                                severity="info",
                                confidence=conf,
                                extraction_method=method,
                                bbox=bbox,
                                source_text=line,
                            )
                        )
                elif norm.startswith("mainactivity"):
                    val = _extract_after_colon(line)
                    if val:
                        records.append(
                            ExtractedEntityOrWarning(
                                page_number=pg.page_number,
                                category="entity",
                                field_name="gst_registrant_activity",
                                field_value=val,
                                severity="info",
                                confidence=conf,
                                extraction_method=method,
                                bbox=bbox,
                                source_text=line,
                            )
                        )

            # Section-scoped role extraction for invoices & credit notes
            sec = col_section[col]
            # Handle merged OCR rows like "SUPPLIER BILL TO" -> separate left/right blocks if needed
            if sec == "supplier":
                if "legal name" in low or "legalname" in norm:
                    set_field("vendor_name", _extract_after_colon(line), pg.page_number, bbox, line, conf, method)
                elif "gstin" in low:
                    set_field("vendor_gstin", _extract_after_colon(line), pg.page_number, bbox, line, conf, method)
                elif ":" not in line and bundle.vendor_name is None and len(line) > 2 and "branch" not in low:
                    # Simple layout where vendor name follows SUPPLIER header directly (e.g. "Quartz Paper Co.")
                    set_field("vendor_name", line, pg.page_number, bbox, line, conf, method)
            elif sec == "buyer":
                if "name" in low and ":" in line:
                    set_field("buyer_name", _extract_after_colon(line), pg.page_number, bbox, line, conf, method)
                elif "gstin" in low:
                    set_field("buyer_gstin", _extract_after_colon(line), pg.page_number, bbox, line, conf, method)
                elif ":" not in line and bundle.buyer_name is None and len(line) > 2:
                    set_field("buyer_name", line, pg.page_number, bbox, line, conf, method)
            elif sec == "consignee":
                if "manufacturer" in low and ":" in line:
                    set_field("manufacturer_name", _extract_after_colon(line), pg.page_number, bbox, line, conf, method)
                elif "gstin" in low:
                    set_field("manufacturer_gstin", _extract_after_colon(line), pg.page_number, bbox, line, conf, method)

            # Fallback manufacturer mention anywhere on invoice
            if "manufacturer:" in low or "manufacturer :" in low:
                set_field("manufacturer_name", _extract_after_colon(line), pg.page_number, bbox, line, conf, method)

            # Handle merged OCR row like "Quartz Paper Co. Pine Studio" or "SUPPLIER BILL TO"
            if is_invoice_like and "supplier" in low and "bill to" in low:
                # Next line(s) in OCR might have left=supplier, right=bill to via separate blocks
                col_section["left"] = "supplier"
                col_section["right"] = "buyer"

        # Extract line items from structured tables on invoice/credit_note pages
        if is_invoice_like:
            for tbl in pg.tables:
                col_map = _map_table_columns(tbl.get("headers") or [])
                if "description" not in col_map and "sku" not in col_map:
                    continue
                for r in tbl.get("rows") or []:
                    desc = r[col_map["description"]].strip() if "description" in col_map and col_map["description"] < len(r) else ""
                    sku = r[col_map["sku"]].strip() if "sku" in col_map and col_map["sku"] < len(r) else None
                    if not desc and not sku:
                        continue
                    hsn = r[col_map["hsn"]].strip() if "hsn" in col_map and col_map["hsn"] < len(r) else None
                    qty_raw = r[col_map["qty"]] if "qty" in col_map and col_map["qty"] < len(r) else None
                    qty, uom = _parse_qty_uom(qty_raw)
                    rate_raw = r[col_map["unit_price"]] if "unit_price" in col_map and col_map["unit_price"] < len(r) else None
                    unit_price = _parse_float(rate_raw)
                    tax_raw = r[col_map["tax_rate"]] if "tax_rate" in col_map and col_map["tax_rate"] < len(r) else None
                    tax_rate = _parse_float(tax_raw)
                    amt_raw = r[col_map["amount"]] if "amount" in col_map and col_map["amount"] < len(r) else None
                    amount = _parse_float(amt_raw)
                    bundle.line_items.append(
                        ParsedLineItem(
                            line_index=len(bundle.line_items) + 1,
                            page_number=pg.page_number,
                            sku=sku or None,
                            description=desc or (sku or ""),
                            hsn=hsn or None,
                            uom=uom,
                            quantity=qty,
                            unit_price=unit_price,
                            tax_rate=tax_rate,
                            amount=amount,
                            confidence=tbl.get("confidence"),
                            bbox=tbl.get("bbox"),
                            source_text=" | ".join(c for c in r if c),
                        )
                    )

        # Parse summary totals on page (handles spaced native lines and unspaced OCR lines)
        if is_invoice_like:
            flat_text_lines = pg.transcription_text.splitlines()
            for idx, ln in enumerate(flat_text_lines):
                ln_norm = _norm_label(ln)
                # Ignore "Page subtotal" on multi-page continuation pages
                if "pagesubtotal" in ln_norm:
                    continue
                next_ln = flat_text_lines[idx + 1].strip() if idx + 1 < len(flat_text_lines) else ""
                candidate_str = ln.split(":", 1)[1].strip() if ":" in ln else ""
                if not _NUM_RE.search(candidate_str) and "|" in ln:
                    candidate_str = ln.rsplit("|", 1)[-1].strip()
                if not _NUM_RE.search(candidate_str):
                    nums_on_line = _NUM_RE.findall(ln)
                    if nums_on_line:
                        candidate_str = nums_on_line[-1]
                if not _NUM_RE.search(candidate_str) and _NUM_RE.fullmatch(next_ln.replace(" ", "").replace(",", "")):
                    candidate_str = next_ln

                if any(k in ln_norm for k in ("nettaxablevalue", "subtotal")):
                    val = _parse_float(candidate_str)
                    if val is not None:
                        bundle.subtotal_amount = val
                        bundle.provenance["subtotal_amount"] = {
                            "value": val,
                            "page_number": pg.page_number,
                            "bbox": _find_line_bbox(pg, ln),
                            "source_text": ln,
                            "confidence": pg.avg_confidence,
                            "extraction_method": pg.extraction_method,
                        }
                elif any(k in ln_norm for k in ("igstontaxable", "cgst", "sgst", "totaltax")):
                    val = _parse_float(candidate_str)
                    if val is not None:
                        bundle.tax_amount = val
                        bundle.provenance["tax_amount"] = {
                            "value": val,
                            "page_number": pg.page_number,
                            "bbox": _find_line_bbox(pg, ln),
                            "source_text": ln,
                            "confidence": pg.avg_confidence,
                            "extraction_method": pg.extraction_method,
                        }
                elif any(k in ln_norm for k in ("handling", "freight", "shipping")) and ":" in ln:
                    val = _parse_float(candidate_str)
                    if val is not None:
                        extra_charges += val
                elif any(k in ln_norm for k in ("amountdueasprinted", "printedtotal", "amountdue", "grandtotal", "invoicetotal")):
                    val = _parse_float(candidate_str)
                    if val is not None:
                        bundle.total_amount = val
                        bundle.provenance["total_amount"] = {
                            "value": val,
                            "page_number": pg.page_number,
                            "bbox": _find_line_bbox(pg, ln),
                            "source_text": ln,
                            "confidence": pg.avg_confidence,
                            "extraction_method": pg.extraction_method,
                        }

    if not is_invoice_like:
        return None, records

    # Compute line sum and perform strict reconciliation check
    item_amounts = [item.amount for item in bundle.line_items if item.amount is not None]
    if item_amounts:
        bundle.computed_line_sum = round(sum(item_amounts), 2)

    # Emit typed entity records for traceability
    for role_field, cat_name in [
        ("vendor_name", "supplier_name"),
        ("vendor_gstin", "supplier_gstin"),
        ("buyer_name", "buyer_name"),
        ("manufacturer_name", "manufacturer_name"),
        ("invoice_number", "invoice_number"),
        ("original_invoice_ref", "original_invoice_ref"),
    ]:
        val = getattr(bundle, role_field, None)
        if val:
            prov = bundle.provenance.get(role_field, {})
            records.append(
                ExtractedEntityOrWarning(
                    page_number=prov.get("page_number", 1),
                    category="entity" if "name" in role_field or "gstin" in role_field else "field",
                    field_name=cat_name,
                    field_value=val,
                    severity="info",
                    confidence=prov.get("confidence"),
                    extraction_method=prov.get("extraction_method", "parser"),
                    bbox=prov.get("bbox"),
                    source_text=prov.get("source_text", val),
                )
            )

    # Check arithmetic reconciliation:
    # 1) Line sum vs subtotal (if subtotal exists)
    # 2) Subtotal (or line sum) + tax + extra_charges vs total_amount
    mismatches: List[str] = []
    if bundle.computed_line_sum is not None and bundle.subtotal_amount is not None:
        if abs(bundle.computed_line_sum - bundle.subtotal_amount) > 0.05:
            mismatches.append(
                f"Extracted line items sum ({bundle.computed_line_sum:,.2f}) differs from printed subtotal ({bundle.subtotal_amount:,.2f})."
            )

    if bundle.total_amount is not None:
        base_sub = bundle.subtotal_amount if bundle.subtotal_amount is not None else bundle.computed_line_sum
        if base_sub is not None:
            expected_total = round(base_sub + (bundle.tax_amount or 0.0) + extra_charges, 2)
            diff = round(bundle.total_amount - expected_total, 2)
            if abs(diff) > 0.05:
                mismatches.append(
                    f"Computed total {expected_total:,.2f} (base {base_sub:,.2f}"
                    + (f" + tax {bundle.tax_amount:,.2f}" if bundle.tax_amount is not None else "")
                    + (f" + charges {extra_charges:,.2f}" if extra_charges else "")
                    + f") does not match printed total {bundle.total_amount:,.2f} (discrepancy: {diff:+,.2f})."
                )

    if mismatches:
        bundle.has_total_mismatch = True
        bundle.mismatch_details = " ".join(mismatches)
        tot_prov = bundle.provenance.get("total_amount", {})
        records.append(
            ExtractedEntityOrWarning(
                page_number=tot_prov.get("page_number", doc_data.page_count),
                category="warning",
                field_name="TOTAL_MISMATCH",
                field_value=str(bundle.total_amount),
                severity="warning",
                confidence=tot_prov.get("confidence"),
                extraction_method=tot_prov.get("extraction_method", "reconciliation"),
                bbox=tot_prov.get("bbox"),
                source_text=bundle.mismatch_details,
                metadata={
                    "computed_line_sum": bundle.computed_line_sum,
                    "subtotal_amount": bundle.subtotal_amount,
                    "tax_amount": bundle.tax_amount,
                    "printed_total": bundle.total_amount,
                },
            )
        )

    return bundle, records


def _find_line_bbox(pg: ExtractedPageData, line_text: str) -> Optional[List[float]]:
    target = _norm_label(line_text)[:24]
    if not target:
        return None
    for blk in pg.blocks:
        if target in _norm_label(blk.get("text") or ""):
            return blk.get("bbox")
    return None


def parse_structured_document(
    doc_data: ExtractedDocumentData,
) -> Tuple[Optional[ParsedInvoiceBundle], List[ExtractedEntityOrWarning]]:
    """Public entrypoint returning optional StructuredInvoice bundle and ExtractedField rows."""
    return _extract_invoice_data(doc_data)
