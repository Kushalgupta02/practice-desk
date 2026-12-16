"""Tests for long-document retrieval, honest no-answer, role separation, client switch isolation, and cache."""

from tests.conftest import FIXTURES_ROOT, auth_headers, run_worker_drain


def _setup_tenant_with_files(client, env, email, firm_name, ws_name, code, files_list):
    signup = client.post(
        "/auth/signup",
        json={"email": email, "full_name": "Tester", "password": "Password1!", "firm_name": firm_name},
    ).json()
    tok = signup["access_token"]
    firm_id = signup["firms"][0]["firm_id"]
    ws_id = client.post(
        f"/firms/{firm_id}/clients",
        headers=auth_headers(tok),
        json={"name": ws_name, "code": code},
    ).json()["id"]

    upload_files = [("files", (name, path.read_bytes(), "application/pdf")) for name, path in files_list]
    up = client.post(f"/clients/{ws_id}/documents", headers=auth_headers(tok), files=upload_files)
    assert up.status_code == 202
    run_worker_drain(env)
    return tok, firm_id, ws_id, [item["document_id"] for item in up.json()["accepted"]]


def test_long_agreement_retrieval_conflict_and_honest_no_answer(test_env):
    client = test_env["client"]
    tok, _, ws_id, _ = _setup_tenant_with_files(
        client,
        test_env,
        "cedar@firm.test",
        "Cedar CPA",
        "Cedar Fulfilment",
        "CEDAR",
        [
            ("01_cold_chain_service_notice.pdf", FIXTURES_ROOT / "03_Cedar_Fulfilment/01_cold_chain_service_notice.pdf"),
            ("02_vendor_agreement_24_pages.pdf", FIXTURES_ROOT / "03_Cedar_Fulfilment/02_vendor_agreement_24_pages.pdf"),
        ],
    )

    # Buried middle clause (Page 13 Schedule C) + Page 1 Section 01 + Notice deferral
    q = "What is the claim deadline for a delayed temperature-controlled shipment? Does the service notice state a different deadline, or does the agreement supply it?"
    r1 = client.post(f"/clients/{ws_id}/chat", headers=auth_headers(tok), json={"query": q})
    assert r1.status_code == 200
    body1 = r1.json()
    assert body1["no_answer"] is False
    assert body1["cache_status"] == "MISS"
    assert "14 calendar days" in body1["answer"]
    assert "30 calendar days" in body1["answer"]
    assert any(c["page_number"] == 13 and "02_vendor_agreement_24_pages.pdf" in c["document_name"] for c in body1["citations"])

    # Repeated identical query -> CACHE HIT with exact same cache_key
    r2 = client.post(f"/clients/{ws_id}/chat", headers=auth_headers(tok), json={"query": q})
    assert r2.status_code == 200
    body2 = r2.json()
    assert body2["cache_status"] == "HIT"
    assert body2["cache_key"] == body1["cache_key"]

    # Unanswerable query -> honest no-answer
    r_un = client.post(
        f"/clients/{ws_id}/chat",
        headers=auth_headers(tok),
        json={"query": "What is the arbitration venue and late payment interest rate in New York?"},
    )
    assert r_un.status_code == 200
    assert r_un.json()["no_answer"] is True
    assert "Not found in the indexed documents" in r_un.json()["answer"]
    assert r_un.json()["citations"] == []


def test_cache_invalidation_after_new_document_ready(test_env):
    client = test_env["client"]
    tok, _, ws_id, _ = _setup_tenant_with_files(
        client,
        test_env,
        "cache@firm.test",
        "Cache CPA",
        "Cache Client",
        "CACHE",
        [("01_steel_distributor_invoice.pdf", FIXTURES_ROOT / "02_Meridian_Venue_Works/01_steel_distributor_invoice.pdf")],
    )

    q = "What GSTIN belongs to manufacturer Arcbeam Rolling Works?"
    r1 = client.post(f"/clients/{ws_id}/chat", headers=auth_headers(tok), json={"query": q}).json()
    assert r1["cache_status"] == "MISS"
    assert "05DEMOX0105A1ZX" not in r1["answer"]

    # Repeat before new doc -> CACHE HIT
    r2 = client.post(f"/clients/{ws_id}/chat", headers=auth_headers(tok), json={"query": q}).json()
    assert r2["cache_status"] == "HIT"

    # Now upload & index manufacturer registration scan -> bumps workspace index_version!
    reg_bytes = (FIXTURES_ROOT / "02_Meridian_Venue_Works/03_manufacturer_registration_scan.pdf").read_bytes()
    client.post(
        f"/clients/{ws_id}/documents",
        headers=auth_headers(tok),
        files=[("files", ("03_manufacturer_registration_scan.pdf", reg_bytes, "application/pdf"))],
    )
    run_worker_drain(test_env)

    # Same query MUST bypass/invalidate stale cache (new index_version -> CACHE MISS) and return new GSTIN!
    r3 = client.post(f"/clients/{ws_id}/chat", headers=auth_headers(tok), json={"query": q}).json()
    assert r3["cache_status"] == "MISS"
    assert r3["index_version"] > r2["index_version"]
    assert r3["cache_key"] != r2["cache_key"]
    assert "05DEMOX0105A1ZX" in r3["answer"]


def test_client_switch_isolation_and_distinct_steel_answers(test_env):
    client = test_env["client"]
    signup = client.post(
        "/auth/signup",
        json={"email": "switch@firm.test", "full_name": "Switch User", "password": "Password1!", "firm_name": "Switch CPA"},
    ).json()
    tok = signup["access_token"]
    firm_id = signup["firms"][0]["firm_id"]

    ws_juniper = client.post(f"/firms/{firm_id}/clients", headers=auth_headers(tok), json={"name": "Juniper", "code": "JUN"}).json()["id"]
    ws_meridian = client.post(f"/firms/{firm_id}/clients", headers=auth_headers(tok), json={"name": "Meridian", "code": "MER"}).json()["id"]

    client.post(
        f"/clients/{ws_juniper}/documents",
        headers=auth_headers(tok),
        files=[("files", ("01_steel_tax_invoice.pdf", (FIXTURES_ROOT / "01_Juniper_Transit/01_steel_tax_invoice.pdf").read_bytes(), "application/pdf"))],
    )
    client.post(
        f"/clients/{ws_meridian}/documents",
        headers=auth_headers(tok),
        files=[
            ("files", ("01_steel_distributor_invoice.pdf", (FIXTURES_ROOT / "02_Meridian_Venue_Works/01_steel_distributor_invoice.pdf").read_bytes(), "application/pdf")),
            ("files", ("03_manufacturer_registration_scan.pdf", (FIXTURES_ROOT / "02_Meridian_Venue_Works/03_manufacturer_registration_scan.pdf").read_bytes(), "application/pdf")),
        ],
    )
    run_worker_drain(test_env)

    q = "Who supplied our steel?"
    ans_j = client.post(f"/clients/{ws_juniper}/chat", headers=auth_headers(tok), json={"query": q}).json()
    ans_m = client.post(f"/clients/{ws_meridian}/chat", headers=auth_headers(tok), json={"query": q}).json()

    assert "Northforge Steelworks" in ans_j["answer"]
    assert "Rivetlane Metals Distribution" not in ans_j["answer"]
    assert "Rivetlane Metals Distribution" in ans_m["answer"]
    assert "Northforge Steelworks" not in ans_m["answer"]
    assert ans_j["cache_key"] != ans_m["cache_key"]

    # Attempting to continue Juniper's chat session inside Meridian's workspace must be rejected (403)
    cross_sess = client.post(
        f"/clients/{ws_meridian}/chat",
        headers=auth_headers(tok),
        json={"query": "Follow up", "session_id": ans_j["session_id"]},
    )
    assert cross_sess.status_code == 403
