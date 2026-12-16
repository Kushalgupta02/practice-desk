"""Tests for extraction accuracy, rotated OCR, dense tables, handwriting/ambiguity, total mismatch, and missing != 0."""

import fitz

from app.pipeline.extractor import extract_document_bytes
from app.pipeline.invoice_parser import parse_structured_document
from tests.conftest import FIXTURES_ROOT, auth_headers, run_worker_drain


def test_selectable_invoice_credit_note_and_missing_not_zero(test_env):
    client = test_env["client"]
    signup = client.post(
        "/auth/signup",
        json={"email": "ext@firm.test", "full_name": "Extractor", "password": "Password1!", "firm_name": "Ext CPA"},
    ).json()
    tok = signup["access_token"]
    firm_id = signup["firms"][0]["firm_id"]
    ws_id = client.post(
        f"/firms/{firm_id}/clients",
        headers=auth_headers(tok),
        json={"name": "Meridian Test", "code": "MER"},
    ).json()["id"]

    # Create a novel unseen invoice with an intentionally blank/missing unit_price cell (must remain None, NEVER 0)
    novel_doc = fitz.open()
    pg = novel_doc.new_page()
    y = 50
    for ln in [
        "TAX INVOICE",
        "NV-772 | 10 DEC 2026 | INR",
        "SUPPLIER / BILLED FROM",
        "Legal name: Granite Peak Metals",
        "GSTIN sample: 09DEMOX0772G1ZX",
        "BUYER / BILL TO",
        "Name: Meridian Test",
    ]:
        pg.insert_text((48, y), ln, fontsize=11)
        y += 20
    # Column-aligned table row with missing unit price
    pg.insert_text((48, y), "Description", fontsize=11)
    pg.insert_text((260, y), "Qty", fontsize=11)
    pg.insert_text((320, y), "Unit price", fontsize=11)
    pg.insert_text((420, y), "Amount", fontsize=11)
    y += 20
    pg.insert_text((48, y), "Custom fabrication lot", fontsize=11)
    pg.insert_text((260, y), "1", fontsize=11)
    pg.insert_text((320, y), "—", fontsize=11)
    pg.insert_text((420, y), "4,500.00", fontsize=11)
    y += 25
    pg.insert_text((48, y), "Amount due: INR 4,500.00", fontsize=11)
    novel_bytes = novel_doc.tobytes()
    novel_doc.close()

    cn_bytes = (FIXTURES_ROOT / "02_Meridian_Venue_Works/02_credit_note_with_original_reference.pdf").read_bytes()

    up = client.post(
        f"/clients/{ws_id}/documents",
        headers=auth_headers(tok),
        files=[
            ("files", ("novel_invoice.pdf", novel_bytes, "application/pdf")),
            ("files", ("credit_note.pdf", cn_bytes, "application/pdf")),
        ],
    )
    assert up.status_code == 202
    novel_id = up.json()["accepted"][0]["document_id"]
    cn_id = up.json()["accepted"][1]["document_id"]
    run_worker_drain(test_env)

    ext_novel = client.get(f"/documents/{novel_id}/extraction", headers=auth_headers(tok)).json()
    inv_novel = ext_novel["structured_invoice"]
    assert inv_novel["vendor_name"] == "Granite Peak Metals"
    assert inv_novel["invoice_number"] == "NV-772"
    assert inv_novel["total_amount"] == 4500.0
    assert inv_novel["line_items"][0]["unit_price"] is None  # missing != 0

    ext_cn = client.get(f"/documents/{cn_id}/extraction", headers=auth_headers(tok)).json()
    inv_cn = ext_cn["structured_invoice"]
    assert inv_cn["doc_kind"] == "credit_note"
    assert inv_cn["invoice_number"] == "CN-RM-071"
    assert inv_cn["original_invoice_ref"] == "RM-071"
    assert inv_cn["total_amount"] == -2102.76
    assert inv_cn["has_total_mismatch"] is False

    # JSON export API
    exp = client.get(f"/documents/{cn_id}/export", headers=auth_headers(tok))
    assert exp.status_code == 200
    assert exp.json()["structured_invoice"]["invoice_number"] == "CN-RM-071"


def test_scanned_invoice_mismatch_handwriting_and_ambiguous_region(test_env):
    client = test_env["client"]
    signup = client.post(
        "/auth/signup",
        json={"email": "ocr@firm.test", "full_name": "OCR User", "password": "Password1!", "firm_name": "OCR CPA"},
    ).json()
    tok = signup["access_token"]
    firm_id = signup["firms"][0]["firm_id"]
    ws_id = client.post(
        f"/firms/{firm_id}/clients",
        headers=auth_headers(tok),
        json={"name": "OCR Client", "code": "OCR"},
    ).json()["id"]

    png_bytes = (FIXTURES_ROOT / "04_OCR_And_Recovery/03_scanned_invoice.png").read_bytes()
    up = client.post(
        f"/clients/{ws_id}/documents",
        headers=auth_headers(tok),
        files=[("files", ("03_scanned_invoice.png", png_bytes, "image/png"))],
    )
    doc_id = up.json()["accepted"][0]["document_id"]
    run_worker_drain(test_env)

    ext = client.get(f"/documents/{doc_id}/extraction", headers=auth_headers(tok)).json()
    inv = ext["structured_invoice"]
    assert inv["invoice_number"] == "QP-2026-031"
    assert inv["vendor_name"] == "Quartz Paper Co."
    assert inv["computed_line_sum"] == 3240.0
    assert inv["total_amount"] == 3250.0
    assert inv["has_total_mismatch"] is True
    assert "3,240.00" in inv["mismatch_details"]

    warn_names = {w["field_name"] for w in ext["warnings"]}
    assert "TOTAL_MISMATCH" in warn_names
    assert "handwritten_note" in warn_names
    assert "AMBIGUOUS_OR_ILLEGIBLE_REGION" in warn_names


def test_rotated_jpeg_and_mixed_pdf_and_dense_register():
    # 1) Rotated JPEG auto-orientation (no EXIF)
    rot_bytes = (FIXTURES_ROOT / "04_OCR_And_Recovery/timber_invoice_handwritten_rotated.jpg").read_bytes()
    rot_doc = extract_document_bytes(rot_bytes, "jpg", "timber_invoice_handwritten_rotated.jpg")
    assert rot_doc.pages[0].applied_rotation_deg == 90
    assert len(rot_doc.pages[0].tables) == 1
    assert len(rot_doc.pages[0].tables[0]["rows"]) == 16

    # 2) Mixed digital + handwritten scan PDF
    mixed_bytes = (FIXTURES_ROOT / "03_Cedar_Fulfilment/03_mixed_packet_handwritten_receiving_log.pdf").read_bytes()
    mixed_doc = extract_document_bytes(mixed_bytes, "pdf", "mixed.pdf")
    assert mixed_doc.pages[0].extraction_method == "native_pdf"
    assert mixed_doc.pages[1].extraction_method == "ocr"
    assert len(mixed_doc.pages[1].tables[0]["rows"]) == 14
    assert len(mixed_doc.pages[1].ambiguous_regions) >= 1

    # 3) 173-row GST sectionwise register preserves all 7 pages & 12-column structure
    reg_bytes = (FIXTURES_ROOT / "02_Meridian_Venue_Works/04_GST_sectionwise_invoice_register.pdf").read_bytes()
    reg_doc = extract_document_bytes(reg_bytes, "pdf", "register.pdf")
    assert reg_doc.page_count == 7
    assert reg_doc.document_type == "register"
    total_table_rows = sum(len(t["rows"]) for p in reg_doc.pages for t in p.tables)
    assert total_table_rows >= 173
