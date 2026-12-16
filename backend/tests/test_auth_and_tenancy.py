"""Tests for signup isolation, RBAC, same-firm unassigned denial, and cross-firm isolation."""

import fitz

from tests.conftest import auth_headers, run_worker_drain


def _make_simple_pdf(text: str) -> bytes:
    doc = fitz.open()
    pg = doc.new_page()
    pg.insert_text((50, 60), text, fontsize=11)
    b = doc.tobytes()
    doc.close()
    return b


def test_signup_creates_isolated_firm_and_denies_existing_firms(test_env):
    client = test_env["client"]

    # User A signs up -> gets isolated Firm A
    r1 = client.post(
        "/auth/signup",
        json={"email": "alpha@firm1.test", "full_name": "Alpha Owner", "password": "Password1!", "firm_name": "Alpha CPA"},
    )
    assert r1.status_code == 201
    tok_a = r1.json()["access_token"]
    firm_a_id = r1.json()["firms"][0]["firm_id"]

    ws_a = client.post(
        f"/firms/{firm_a_id}/clients",
        headers=auth_headers(tok_a),
        json={"name": "Alpha Client", "code": "ALPHA"},
    )
    assert ws_a.status_code == 201
    ws_a_id = ws_a.json()["id"]

    # User B signs up -> gets brand-new Firm B, NEVER sees Firm A or Alpha Client
    r2 = client.post(
        "/auth/signup",
        json={"email": "beta@firm2.test", "full_name": "Beta Owner", "password": "Password2!", "firm_name": "Beta CPA"},
    )
    assert r2.status_code == 201
    tok_b = r2.json()["access_token"]
    assert len(r2.json()["firms"]) == 1
    assert r2.json()["firms"][0]["firm_id"] != firm_a_id

    clients_b = client.get("/clients", headers=auth_headers(tok_b))
    assert clients_b.status_code == 200
    assert clients_b.json() == []

    # Direct access by User B to Firm A's client workspace must be denied (403)
    deny = client.get(f"/clients/{ws_a_id}", headers=auth_headers(tok_b))
    assert deny.status_code == 403


def test_role_and_workspace_boundaries_across_and_within_firms(test_env):
    client = test_env["client"]

    # Firm A owner creates two client workspaces + accountant assigned to ONLY ws1 + client user on ws1
    a_resp = client.post(
        "/auth/signup",
        json={"email": "owner@firma.test", "full_name": "Owner A", "password": "Password1!", "firm_name": "Firm A"},
    ).json()
    tok_owner_a = a_resp["access_token"]
    firm_a_id = a_resp["firms"][0]["firm_id"]

    ws1 = client.post(
        f"/firms/{firm_a_id}/clients",
        headers=auth_headers(tok_owner_a),
        json={"name": "Client One", "code": "C1"},
    ).json()
    ws2 = client.post(
        f"/firms/{firm_a_id}/clients",
        headers=auth_headers(tok_owner_a),
        json={"name": "Client Two", "code": "C2"},
    ).json()

    acc_member = client.post(
        f"/firms/{firm_a_id}/members",
        headers=auth_headers(tok_owner_a),
        json={"email": "acc@firma.test", "full_name": "Accountant A", "password": "Password1!", "role": "accountant"},
    ).json()
    client.post(
        f"/clients/{ws1['id']}/assignments",
        headers=auth_headers(tok_owner_a),
        json={"user_id": acc_member["user_id"], "assignment_role": "accountant"},
    )

    client_member = client.post(
        f"/firms/{firm_a_id}/members",
        headers=auth_headers(tok_owner_a),
        json={"email": "client@c1.test", "full_name": "Client User 1", "password": "Password1!", "role": "client_user"},
    ).json()
    client.post(
        f"/clients/{ws1['id']}/assignments",
        headers=auth_headers(tok_owner_a),
        json={"user_id": client_member["user_id"], "assignment_role": "client_user"},
    )

    # Owner A uploads & processes a document in ws2 (which Accountant A is NOT assigned to)
    pdf_bytes = _make_simple_pdf("TAX INVOICE\nSUPPLIER\nSecret Vendor Ltd\nAmount due: INR 5000.00")
    up = client.post(
        f"/clients/{ws2['id']}/documents",
        headers=auth_headers(tok_owner_a),
        files=[("files", ("c2_invoice.pdf", pdf_bytes, "application/pdf"))],
    )
    assert up.status_code == 202
    doc_ws2_id = up.json()["accepted"][0]["document_id"]
    run_worker_drain(test_env)

    # Owner A asks chat in ws2 to mint a citation ID
    chat_ws2 = client.post(
        f"/clients/{ws2['id']}/chat",
        headers=auth_headers(tok_owner_a),
        json={"query": "Who is the supplier Secret Vendor Ltd?"},
    )
    assert chat_ws2.status_code == 200
    cit_id = chat_ws2.json()["citations"][0]["id"]

    # Login as Accountant A -> sees ONLY Client One (ws1), NOT Client Two (ws2)
    tok_acc = client.post("/auth/login", json={"email": "acc@firma.test", "password": "Password1!"}).json()["access_token"]
    acc_clients = client.get("/clients", headers=auth_headers(tok_acc)).json()
    assert [c["id"] for c in acc_clients] == [ws1["id"]]

    # Unassigned same-firm denial across ALL resource endpoints for ws2 & doc_ws2_id & cit_id
    for method, url, kwargs in [
        ("get", f"/clients/{ws2['id']}/documents", {}),
        ("post", f"/clients/{ws2['id']}/search", {"json": {"query": "Secret Vendor"}}),
        ("post", f"/clients/{ws2['id']}/chat", {"json": {"query": "Secret Vendor"}}),
        ("get", f"/documents/{doc_ws2_id}", {}),
        ("get", f"/documents/{doc_ws2_id}/status", {}),
        ("get", f"/documents/{doc_ws2_id}/extraction", {}),
        ("get", f"/documents/{doc_ws2_id}/export", {}),
        ("get", f"/documents/{doc_ws2_id}/content", {}),
        ("get", f"/documents/{doc_ws2_id}/pages/1/image", {}),
        ("get", f"/citations/{cit_id}", {}),
    ]:
        resp = getattr(client, method)(url, headers=auth_headers(tok_acc), **kwargs)
        assert resp.status_code == 403, f"Expected 403 on {method.upper()} {url}, got {resp.status_code}"

    # Permitted Client User can upload & chat inside ws1, but CANNOT create workspaces or access ws2
    tok_cu = client.post("/auth/login", json={"email": "client@c1.test", "password": "Password1!"}).json()["access_token"]
    assert client.get(f"/clients/{ws1['id']}", headers=auth_headers(tok_cu)).status_code == 200
    assert client.get(f"/clients/{ws2['id']}", headers=auth_headers(tok_cu)).status_code == 403
    assert (
        client.post(
            f"/firms/{firm_a_id}/clients",
            headers=auth_headers(tok_cu),
            json={"name": "Unauthorized WS", "code": "BAD"},
        ).status_code
        == 403
    )

    # Cross-firm Firm B Owner must be denied access to Firm A's ws1, ws2, doc_ws2_id, and cit_id
    b_resp = client.post(
        "/auth/signup",
        json={"email": "owner@firmb.test", "full_name": "Owner B", "password": "Password2!", "firm_name": "Firm B"},
    ).json()
    tok_owner_b = b_resp["access_token"]

    for url in [
        f"/clients/{ws1['id']}",
        f"/clients/{ws2['id']}/documents",
        f"/documents/{doc_ws2_id}/extraction",
        f"/documents/{doc_ws2_id}/content",
        f"/citations/{cit_id}",
    ]:
        assert client.get(url, headers=auth_headers(tok_owner_b)).status_code == 403
