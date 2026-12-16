"""Tests for upload validation, exact-byte deduplication, async job transitions, corrupt PDFs, and idempotent retries."""

import fitz

from app.models import DocumentChunk, DocumentJob, InvoiceLineItem, StructuredInvoice
from app.pipeline.pipeline_runner import process_document_job
from tests.conftest import FIXTURES_ROOT, auth_headers, run_worker_drain


def _setup_firm_and_workspace(client, email="ops@firm.test", firm="Ops CPA", ws_name="Ops Client"):
    signup = client.post(
        "/auth/signup",
        json={"email": email, "full_name": "Ops User", "password": "Password1!", "firm_name": firm},
    ).json()
    tok = signup["access_token"]
    firm_id = signup["firms"][0]["firm_id"]
    ws = client.post(
        f"/firms/{firm_id}/clients",
        headers=auth_headers(tok),
        json={"name": ws_name, "code": "OPS"},
    ).json()
    return tok, firm_id, ws["id"]


def _make_pdf(text: str) -> bytes:
    doc = fitz.open()
    pg = doc.new_page()
    pg.insert_text((50, 60), text, fontsize=11)
    out = doc.tobytes()
    doc.close()
    return out


def test_upload_validation_and_limits(test_env):
    client = test_env["client"]
    tok, _, ws_id = _setup_firm_and_workspace(client)

    # Unsupported extension
    r_bad_ext = client.post(
        f"/clients/{ws_id}/documents",
        headers=auth_headers(tok),
        files=[("files", ("malware.exe", b"MZ12345", "application/octet-stream"))],
    )
    assert r_bad_ext.status_code == 415

    # Spoofed PDF magic bytes
    r_spoof = client.post(
        f"/clients/{ws_id}/documents",
        headers=auth_headers(tok),
        files=[("files", ("fake.pdf", b"NOT_A_PDF_HEADER", "application/pdf"))],
    )
    assert r_spoof.status_code == 400

    # Empty file
    r_empty = client.post(
        f"/clients/{ws_id}/documents",
        headers=auth_headers(tok),
        files=[("files", ("empty.pdf", b"", "application/pdf"))],
    )
    assert r_empty.status_code == 400


def test_exact_byte_dedup_vs_same_filename_different_bytes(test_env):
    client = test_env["client"]
    tok, _, ws_id = _setup_firm_and_workspace(client)

    pdf_v1 = (FIXTURES_ROOT / "04_OCR_And_Recovery/01_text_invoice.pdf").read_bytes()
    pdf_v2 = _make_pdf("TAX INVOICE\nINV-999\nSupplier: Revised Timber Co.\nAmount due: INR 999.00")

    # Upload 1
    u1 = client.post(
        f"/clients/{ws_id}/documents",
        headers=auth_headers(tok),
        files=[("files", ("invoice.pdf", pdf_v1, "application/pdf"))],
    )
    assert u1.status_code == 202
    assert u1.json()["accepted"][0]["duplicate"] is False
    doc1_id = u1.json()["accepted"][0]["document_id"]
    run_worker_drain(test_env)

    # Upload 2: EXACT same bytes (even with a different filename) -> deduplicated!
    u2 = client.post(
        f"/clients/{ws_id}/documents",
        headers=auth_headers(tok),
        files=[("files", ("renamed_copy.pdf", pdf_v1, "application/pdf"))],
    )
    assert u2.status_code == 202
    assert u2.json()["accepted"][0]["duplicate"] is True
    assert u2.json()["accepted"][0]["document_id"] == doc1_id

    # Upload 3: SAME filename ("invoice.pdf") but DIFFERENT bytes -> treated as distinct document!
    u3 = client.post(
        f"/clients/{ws_id}/documents",
        headers=auth_headers(tok),
        files=[("files", ("invoice.pdf", pdf_v2, "application/pdf"))],
    )
    assert u3.status_code == 202
    assert u3.json()["accepted"][0]["duplicate"] is False
    assert u3.json()["accepted"][0]["document_id"] != doc1_id
    run_worker_drain(test_env)

    docs = client.get(f"/clients/{ws_id}/documents", headers=auth_headers(tok)).json()
    assert len(docs) == 2


def test_async_ready_only_search_and_corrupt_pdf_isolation(test_env):
    client = test_env["client"]
    tok, _, ws_id = _setup_firm_and_workspace(client)

    doc_ready_bytes = (FIXTURES_ROOT / "04_OCR_And_Recovery/01_text_invoice.pdf").read_bytes()
    doc_corrupt_bytes = (FIXTURES_ROOT / "04_OCR_And_Recovery/corrupted_invoice_expected_failure.pdf").read_bytes()
    doc_new_bytes = _make_pdf("TAX INVOICE\nDOC-NEW-77\nSupplier: Obsidian Logistics\nAmount due: INR 4,200.00")

    # Upload doc1 and process to READY
    u1 = client.post(
        f"/clients/{ws_id}/documents",
        headers=auth_headers(tok),
        files=[("files", ("northbay.pdf", doc_ready_bytes, "application/pdf"))],
    )
    assert u1.status_code == 202
    assert u1.json()["accepted"][0]["status"] == "QUEUED"
    run_worker_drain(test_env)

    # Upload doc2 (new valid) AND doc3 (corrupted) WITHOUT running worker yet
    u2 = client.post(
        f"/clients/{ws_id}/documents",
        headers=auth_headers(tok),
        files=[("files", ("obsidian.pdf", doc_new_bytes, "application/pdf"))],
    )
    u3 = client.post(
        f"/clients/{ws_id}/documents",
        headers=auth_headers(tok),
        files=[("files", ("corrupt.pdf", doc_corrupt_bytes, "application/pdf"))],
    )
    doc2_id = u2.json()["accepted"][0]["document_id"]
    doc3_id = u3.json()["accepted"][0]["document_id"]

    # While doc2 & doc3 are QUEUED: doc1 remains searchable, doc2 and doc3 are NOT searchable!
    s_during = client.post(
        f"/clients/{ws_id}/search",
        headers=auth_headers(tok),
        json={"query": "Northbay Supplies"},
    ).json()
    assert len(s_during["results"]) >= 1
    s_unready = client.post(
        f"/clients/{ws_id}/search",
        headers=auth_headers(tok),
        json={"query": "Obsidian Logistics"},
    ).json()
    assert not any(h["document_id"] in (doc2_id, doc3_id) for h in s_unready["results"])

    # Drain queue: corrupt.pdf fails cleanly at EXTRACTION_FAILED; obsidian.pdf reaches READY!
    run_worker_drain(test_env)

    st2 = client.get(f"/documents/{doc2_id}/status", headers=auth_headers(tok)).json()
    assert st2["status"] == "READY"
    assert st2["stage"] == "READY"

    st3 = client.get(f"/documents/{doc3_id}/status", headers=auth_headers(tok)).json()
    assert st3["status"] == "FAILED"
    assert st3["stage"] == "EXTRACTION_FAILED"
    assert st3["last_error"]

    # Corrupt doc has zero chunks in DB and never appears in search
    db = test_env["Session"]()
    try:
        assert db.query(DocumentChunk).filter(DocumentChunk.document_id == doc3_id).count() == 0
    finally:
        db.close()

    # Now doc2 is READY and searchable
    s_after = client.post(
        f"/clients/{ws_id}/search",
        headers=auth_headers(tok),
        json={"query": "Obsidian Logistics"},
    ).json()
    assert any(hit["document_id"] == doc2_id for hit in s_after["results"])


def test_transient_failure_bounded_retry_and_idempotency(test_env):
    client = test_env["client"]
    tok, _, ws_id = _setup_firm_and_workspace(client)
    pdf_bytes = (FIXTURES_ROOT / "04_OCR_And_Recovery/01_text_invoice.pdf").read_bytes()

    # Upload with 1 simulated transient failure
    u = client.post(
        f"/clients/{ws_id}/documents",
        headers=auth_headers(tok),
        data={"simulate_transient_failures": "1"},
        files=[("files", ("retry_invoice.pdf", pdf_bytes, "application/pdf"))],
    )
    assert u.status_code == 202
    doc_id = u.json()["accepted"][0]["document_id"]

    # Drain queue (attempt 1 fails transiently -> schedules retry -> attempt 2 succeeds!)
    run_worker_drain(test_env, force_promote_retries=True)

    st = client.get(f"/documents/{doc_id}/status", headers=auth_headers(tok)).json()
    assert st["status"] == "READY"
    assert st["stage"] == "READY"
    assert st["attempt_count"] == 2

    db = test_env["Session"]()
    try:
        chunks_before = db.query(DocumentChunk).filter(DocumentChunk.document_id == doc_id).count()
        items_before = db.query(InvoiceLineItem).filter(InvoiceLineItem.document_id == doc_id).count()
        inv_before = db.query(StructuredInvoice).filter(StructuredInvoice.document_id == doc_id).count()
        assert chunks_before > 0 and items_before == 3 and inv_before == 1
    finally:
        db.close()

    # Trigger safe manual retry -> verify zero duplicate chunks/invoices/line items!
    retry_resp = client.post(f"/documents/{doc_id}/retry", headers=auth_headers(tok), json={"simulate_transient_failures": 0})
    assert retry_resp.status_code == 202
    run_worker_drain(test_env)

    db = test_env["Session"]()
    try:
        assert db.query(DocumentChunk).filter(DocumentChunk.document_id == doc_id).count() == chunks_before
        assert db.query(InvoiceLineItem).filter(InvoiceLineItem.document_id == doc_id).count() == items_before
        assert db.query(StructuredInvoice).filter(StructuredInvoice.document_id == doc_id).count() == inv_before
    finally:
        db.close()


def test_cross_tenant_concurrency_firm_b_unaffected_while_firm_a_queued(test_env):
    client = test_env["client"]
    tok_a, _, ws_a = _setup_firm_and_workspace(client, "a@f1.test", "Firm One", "Client A")
    tok_b, _, ws_b = _setup_firm_and_workspace(client, "b@f2.test", "Firm Two", "Client B")

    # Firm B indexes a document to READY
    pdf_b = _make_pdf("TAX INVOICE\nFB-100\nSupplier: Harbor Steel Co.\nAmount due: INR 12,000.00")
    client.post(
        f"/clients/{ws_b}/documents",
        headers=auth_headers(tok_b),
        files=[("files", ("fb.pdf", pdf_b, "application/pdf"))],
    )
    run_worker_drain(test_env)

    # Firm A uploads a document that remains QUEUED/PROCESSING
    pdf_a = _make_pdf("TAX INVOICE\nFA-200\nSupplier: Apex Timber\nAmount due: INR 8,500.00")
    up_a = client.post(
        f"/clients/{ws_a}/documents",
        headers=auth_headers(tok_a),
        files=[("files", ("fa.pdf", pdf_a, "application/pdf"))],
    )
    assert up_a.json()["accepted"][0]["status"] == "QUEUED"

    # While Firm A's job is queued/unprocessed, Firm B queries its READY documents cleanly
    ans_b = client.post(
        f"/clients/{ws_b}/chat",
        headers=auth_headers(tok_b),
        json={"query": "Who is the supplier on invoice FB-100?"},
    )
    assert ans_b.status_code == 200
    assert "Harbor Steel" in ans_b.json()["answer"]
    assert "Apex Timber" not in ans_b.json()["answer"]
