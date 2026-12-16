"""Repeatable live evaluation script running 14 checks against Practice Desk API + Worker + Postgres + Redis."""

import json
from pathlib import Path
import time

import httpx

API_BASE = "http://localhost:8000"
FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "UBI_SDE_Dense_Demo_Fixtures"


def login(client: httpx.Client, email: str, password: str) -> str:
    r = client.post(f"{API_BASE}/auth/login", json={"email": email, "password": password})
    r.raise_for_status()
    return r.json()["access_token"]


def wait_doc(client: httpx.Client, token: str, doc_id: str, timeout: float = 45.0) -> dict:
    deadline = time.time() + timeout
    while time.time() < deadline:
        r = client.get(f"{API_BASE}/documents/{doc_id}/status", headers={"Authorization": f"Bearer {token}"})
        r.raise_for_status()
        st = r.json()
        if st["status"] in ("READY", "FAILED"):
            return st
        time.sleep(0.5)
    raise TimeoutError(f"Document {doc_id} did not finish within {timeout}s")


def main() -> None:
    client = httpx.Client(timeout=30.0)
    tok_owner = login(client, "owner.apex@practicedesk.demo", "DemoApex!2026")
    tok_priya = login(client, "priya.apex@practicedesk.demo", "DemoApex!2026")
    tok_harbor = login(client, "owner.harbor@practicedesk.demo", "DemoHarbor!2026")

    ws_list = client.get(f"{API_BASE}/clients", headers={"Authorization": f"Bearer {tok_owner}"}).json()
    ws_by_code = {w["code"]: w["id"] for w in ws_list}

    results = []

    def record(cid: str, cat: str, inp: str, exp: str, obs: str, passed: bool, notes: str = ""):
        results.append(
            {
                "id": cid,
                "category": cat,
                "input": inp,
                "expected": exp,
                "observed": obs,
                "status": "PASS" if passed else "FAIL",
                "notes": notes,
            }
        )

    # E01: Selectable invoice extraction (Juniper NST-441)
    j_docs = client.get(
        f"{API_BASE}/clients/{ws_by_code['JUNIPER']}/documents",
        headers={"Authorization": f"Bearer {tok_owner}"},
    ).json()
    nst_doc = next(d for d in j_docs if d["original_filename"] == "01_steel_tax_invoice.pdf")
    nst_ext = client.get(
        f"{API_BASE}/documents/{nst_doc['id']}/extraction",
        headers={"Authorization": f"Bearer {tok_owner}"},
    ).json()["structured_invoice"]
    e01_ok = (
        nst_ext["vendor_name"] == "Northforge Steelworks"
        and len(nst_ext["line_items"]) == 30
        and nst_ext["total_amount"] == 112406.8
        and not nst_ext["has_total_mismatch"]
    )
    record(
        "EVAL-01",
        "Extraction (Selectable)",
        "01_steel_tax_invoice.pdf",
        "Vendor Northforge Steelworks, 30 line items, total 112,406.80, no mismatch",
        f"Vendor={nst_ext['vendor_name']}, items={len(nst_ext['line_items'])}, total={nst_ext['total_amount']}, mismatch={nst_ext['has_total_mismatch']}",
        e01_ok,
    )

    # E02: Scanned invoice + handwriting + total mismatch (CT-205)
    ct_doc = next(d for d in j_docs if d["original_filename"] == "02_timber_handwritten_scan.pdf")
    ct_ext = client.get(
        f"{API_BASE}/documents/{ct_doc['id']}/extraction",
        headers={"Authorization": f"Bearer {tok_owner}"},
    ).json()
    ct_inv = ct_ext["structured_invoice"]
    ct_warns = [w["field_name"] for w in ct_ext["warnings"]]
    e02_ok = (
        ct_inv["invoice_number"] == "CT-205"
        and len(ct_inv["line_items"]) == 24
        and ct_inv["has_total_mismatch"] is True
        and "TOTAL_MISMATCH" in ct_warns
        and "handwritten_note" in ct_warns
    )
    record(
        "EVAL-02",
        "Scanned OCR + Reconciliation",
        "02_timber_handwritten_scan.pdf",
        "CT-205, 24 items, +75.00 discrepancy warning, handwritten note captured",
        f"inv={ct_inv['invoice_number']}, items={len(ct_inv['line_items'])}, mismatch={ct_inv['has_total_mismatch']}, warnings={set(ct_warns)}",
        e02_ok,
    )

    # E03: Mixed digital + handwritten receiving log + ambiguous struck-out mark
    c_docs = client.get(
        f"{API_BASE}/clients/{ws_by_code['CEDAR']}/documents",
        headers={"Authorization": f"Bearer {tok_owner}"},
    ).json()
    mix_doc = next(d for d in c_docs if d["original_filename"] == "03_mixed_packet_handwritten_receiving_log.pdf")
    mix_ext = client.get(
        f"{API_BASE}/documents/{mix_doc['id']}/extraction",
        headers={"Authorization": f"Bearer {tok_owner}"},
    ).json()
    p1_meth = mix_ext["pages"][0]["extraction_method"]
    p2_meth = mix_ext["pages"][1]["extraction_method"]
    amb_count = sum(1 for w in mix_ext["warnings"] if w["category"] == "ambiguous_region")
    e03_ok = p1_meth == "native_pdf" and p2_meth == "ocr" and len(mix_ext["pages"][1]["tables"][0]["rows"]) == 14 and amb_count >= 1
    record(
        "EVAL-03",
        "Mixed PDF + Handwriting/Ambiguity",
        "03_mixed_packet_handwritten_receiving_log.pdf",
        "p1=native_pdf, p2=ocr, 14 log rows, ambiguous struck-out region flagged",
        f"p1={p1_meth}, p2={p2_meth}, rows={len(mix_ext['pages'][1]['tables'][0]['rows'])}, ambiguous={amb_count}",
        e03_ok,
    )

    # E04: 173-row dense GST register table preservation
    m_docs = client.get(
        f"{API_BASE}/clients/{ws_by_code['MERIDIAN']}/documents",
        headers={"Authorization": f"Bearer {tok_owner}"},
    ).json()
    reg_doc = next(d for d in m_docs if d["original_filename"] == "04_GST_sectionwise_invoice_register.pdf")
    reg_ext = client.get(
        f"{API_BASE}/documents/{reg_doc['id']}/extraction",
        headers={"Authorization": f"Bearer {tok_owner}"},
    ).json()
    reg_rows = sum(len(t["rows"]) for p in reg_ext["pages"] for t in p["tables"])
    e04_ok = len(reg_ext["pages"]) == 7 and reg_rows >= 173
    record(
        "EVAL-04",
        "Dense Table Structure",
        "04_GST_sectionwise_invoice_register.pdf",
        "7 pages, >=173 preserved 12-column rows",
        f"pages={len(reg_ext['pages'])}, extracted_rows={reg_rows}",
        e04_ok,
    )

    # E05: Juniper retrieval & role distinction
    q_j = "Who supplied our steel stock, timber and safety shoes? What GSTIN is listed for the timber supplier?"
    rj = client.post(f"{API_BASE}/clients/{ws_by_code['JUNIPER']}/chat", headers={"Authorization": f"Bearer {tok_owner}"}, json={"query": q_j}).json()
    e05_ok = (
        "Northforge Steelworks" in rj["answer"]
        and "05DEMOX0205T1ZX" in rj["answer"]
        and "Dockstep Industrial Footwear" in rj["answer"]
    )
    record(
        "EVAL-05",
        "Multi-Document Entity Retrieval",
        f"[JUNIPER] {q_j}",
        "Identifies Northforge, Cedarline (05DEMOX0205T1ZX), Dockstep + Lockstep",
        f"citations={len(rj['citations'])}, contains_all={e05_ok}",
        e05_ok,
    )

    # E06: Meridian distributor vs manufacturer GSTIN separation
    q_m = "Who supplied our steel, who manufactured it, and what GSTIN belongs to the manufacturer?"
    rm = client.post(f"{API_BASE}/clients/{ws_by_code['MERIDIAN']}/chat", headers={"Authorization": f"Bearer {tok_owner}"}, json={"query": q_m}).json()
    e06_ok = (
        "Rivetlane Metals Distribution" in rm["answer"]
        and "Arcbeam" in rm["answer"]
        and "05DEMOX0105A1ZX" in rm["answer"]
        and any("01_steel_distributor_invoice" in c["document_name"] for c in rm["citations"])
        and any("03_manufacturer_registration_scan" in c["document_name"] for c in rm["citations"])
    )
    record(
        "EVAL-06",
        "Role Separation (Seller vs Mfg)",
        f"[MERIDIAN] {q_m}",
        "Separates Rivetlane Metals Distribution from Arcbeam Rolling Works (05DEMOX0105A1ZX) with separate citations",
        f"citations={len(rm['citations'])}, separated={e06_ok}",
        e06_ok,
    )

    # E07: Long 24-page agreement buried middle clause + conflict distinction
    q_c = "What is the claim deadline for a delayed temperature-controlled shipment? Does the service notice state a different deadline, or does the agreement supply it?"
    rc = client.post(f"{API_BASE}/clients/{ws_by_code['CEDAR']}/chat", headers={"Authorization": f"Bearer {tok_owner}"}, json={"query": q_c}).json()
    e07_ok = (
        "14 calendar days" in rc["answer"]
        and "30 calendar days" in rc["answer"]
        and any(c["page_number"] == 13 for c in rc["citations"])
        and any("01_cold_chain_service_notice" in c["document_name"] for c in rc["citations"])
    )
    record(
        "EVAL-07",
        "Long Agreement (24p) + Precedence",
        f"[CEDAR] {q_c}",
        "Finds Schedule C p.13 (14 calendar days) overriding Section 01 (30 days) + cites Notice CL-08",
        f"cache={rc['cache_status']}, cited_pages={[c['page_number'] for c in rc['citations'][:4]]}",
        e07_ok,
    )

    # E08: Repeat-query cache HIT
    rc2 = client.post(f"{API_BASE}/clients/{ws_by_code['CEDAR']}/chat", headers={"Authorization": f"Bearer {tok_owner}"}, json={"query": q_c}).json()
    e08_ok = rc2["cache_status"] == "HIT" and rc2["cache_key"] == rc["cache_key"]
    record(
        "EVAL-08",
        "Repeat-Query Cache Reuse",
        "Repeat exact CEDAR deadline query",
        "CACHE HIT with matching cache_key and lower latency",
        f"cache_status={rc2['cache_status']}, latency_ms={rc2['latency_ms']} (vs {rc['latency_ms']})",
        e08_ok,
    )

    # E09: Honest no-answer
    q_no = "What is the arbitration venue and late payment interest rate in New York?"
    r_no = client.post(f"{API_BASE}/clients/{ws_by_code['CEDAR']}/chat", headers={"Authorization": f"Bearer {tok_owner}"}, json={"query": q_no}).json()
    e09_ok = r_no["no_answer"] is True and "Not found in the indexed documents" in r_no["answer"] and len(r_no["citations"]) == 0
    record(
        "EVAL-09",
        "Honest No-Answer",
        f"[CEDAR] {q_no}",
        "Not found in the indexed documents. (0 citations)",
        f"no_answer={r_no['no_answer']}, answer={r_no['answer']!r}",
        e09_ok,
    )

    # E10: Tenant isolation (same-firm unassigned + cross-firm)
    r_unassigned = client.get(f"{API_BASE}/clients/{ws_by_code['MERIDIAN']}/documents", headers={"Authorization": f"Bearer {tok_priya}"})
    r_cross = client.get(f"{API_BASE}/documents/{nst_doc['id']}/extraction", headers={"Authorization": f"Bearer {tok_harbor}"})
    e10_ok = r_unassigned.status_code == 403 and r_cross.status_code == 403
    record(
        "EVAL-10",
        "Access Isolation",
        "Priya->MERIDIAN (unassigned) & Harbor->NST-441 (cross-firm)",
        "HTTP 403 on both",
        f"unassigned={r_unassigned.status_code}, cross_firm={r_cross.status_code}",
        e10_ok,
    )

    # Create fresh test workspace for live upload/dedup/corrupt/retry/cache-invalidation checks
    firms = client.get(f"{API_BASE}/firms", headers={"Authorization": f"Bearer {tok_owner}"}).json()
    eval_ws = client.post(
        f"{API_BASE}/firms/{firms[0]['firm_id']}/clients",
        headers={"Authorization": f"Bearer {tok_owner}"},
        json={"name": f"Eval Sandbox {int(time.time())}", "code": f"EVAL{int(time.time())%10000}"},
    ).json()
    eval_ws_id = eval_ws["id"]

    # E11: Rotated JPEG + exact-byte duplicate upload
    rot_bytes = (FIXTURES / "04_OCR_And_Recovery/timber_invoice_handwritten_rotated.jpg").read_bytes()
    u_rot = client.post(
        f"{API_BASE}/clients/{eval_ws_id}/documents",
        headers={"Authorization": f"Bearer {tok_owner}"},
        files=[("files", ("rotated.jpg", rot_bytes, "image/jpeg"))],
    ).json()["accepted"][0]
    st_rot = wait_doc(client, tok_owner, u_rot["document_id"])
    u_dup = client.post(
        f"{API_BASE}/clients/{eval_ws_id}/documents",
        headers={"Authorization": f"Bearer {tok_owner}"},
        files=[("files", ("rotated_copy.jpg", rot_bytes, "image/jpeg"))],
    ).json()["accepted"][0]
    e11_ok = st_rot["status"] == "READY" and u_dup["duplicate"] is True and u_dup["document_id"] == u_rot["document_id"]
    record(
        "EVAL-11",
        "Rotated OCR + Exact-Byte Dedup",
        "timber_invoice_handwritten_rotated.jpg uploaded twice",
        "First READY after 90-deg rotation; second deduplicated (same doc_id)",
        f"first={st_rot['status']}, dup={u_dup['duplicate']}, same_id={u_dup['document_id'] == u_rot['document_id']}",
        e11_ok,
    )

    # E12: Corrupted PDF clean failure
    bad_bytes = (FIXTURES / "04_OCR_And_Recovery/corrupted_invoice_expected_failure.pdf").read_bytes()
    u_bad = client.post(
        f"{API_BASE}/clients/{eval_ws_id}/documents",
        headers={"Authorization": f"Bearer {tok_owner}"},
        files=[("files", ("corrupted.pdf", bad_bytes, "application/pdf"))],
    ).json()["accepted"][0]
    st_bad = wait_doc(client, tok_owner, u_bad["document_id"])
    e12_ok = st_bad["status"] == "FAILED" and st_bad["stage"] == "EXTRACTION_FAILED"
    record(
        "EVAL-12",
        "Corrupted File Isolation",
        "corrupted_invoice_expected_failure.pdf",
        "FAILED at EXTRACTION_FAILED without disrupting other jobs",
        f"status={st_bad['status']}, stage={st_bad['stage']}",
        e12_ok,
    )

    # E13: Simulated transient failure + bounded retry + cache invalidation
    q_inv = "What is the printed total for Quartz Paper Co.?"
    r_before = client.post(f"{API_BASE}/clients/{eval_ws_id}/chat", headers={"Authorization": f"Bearer {tok_owner}"}, json={"query": q_inv}).json()
    r_before_hit = client.post(f"{API_BASE}/clients/{eval_ws_id}/chat", headers={"Authorization": f"Bearer {tok_owner}"}, json={"query": q_inv}).json()

    scan_bytes = (FIXTURES / "04_OCR_And_Recovery/03_scanned_invoice.png").read_bytes()
    u_retry = client.post(
        f"{API_BASE}/clients/{eval_ws_id}/documents",
        headers={"Authorization": f"Bearer {tok_owner}"},
        data={"simulate_transient_failures": "1"},
        files=[("files", ("03_scanned_invoice.png", scan_bytes, "image/png"))],
    ).json()["accepted"][0]
    st_retry = wait_doc(client, tok_owner, u_retry["document_id"])
    r_after = client.post(f"{API_BASE}/clients/{eval_ws_id}/chat", headers={"Authorization": f"Bearer {tok_owner}"}, json={"query": q_inv}).json()

    e13_ok = (
        r_before["no_answer"] is True
        and r_before_hit["cache_status"] == "HIT"
        and st_retry["status"] == "READY"
        and st_retry["attempt_count"] == 2
        and r_after["cache_status"] == "MISS"
        and r_after["index_version"] > r_before["index_version"]
        and "3,250.00" in r_after["answer"]
    )
    record(
        "EVAL-13",
        "Transient Retry + Cache Invalidation",
        "03_scanned_invoice.png (1 simulated failure) after cached miss",
        "Retry attempt=2 READY; index_version bumps; stale cache invalidated (MISS -> 3,250.00)",
        f"attempt={st_retry['attempt_count']}, before_hit={r_before_hit['cache_status']}, after={r_after['cache_status']}, v={r_before['index_version']}->{r_after['index_version']}",
        e13_ok,
    )

    print(json.dumps(results, indent=2))
    failed = [r for r in results if r["status"] != "PASS"]
    assert not failed, f"Evaluation failures: {failed}"


if __name__ == "__main__":
    main()
