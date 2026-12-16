"""Idempotent demo seed script creating Firm A, Firm B, users, client assignments, and optionally running real fixture indexing."""

import argparse
import hashlib
from pathlib import Path
from typing import Optional

import fitz
from sqlalchemy.orm import Session

from app.auth import hash_password
from app.config import get_settings
from app.database import init_db, session_scope
from app.logging_utils import get_logger, log_event
from app.models import (
    ClientAssignment,
    ClientWorkspace,
    Document,
    DocumentChunk,
    DocumentJob,
    DocumentPage,
    Firm,
    FirmMembership,
    User,
)
from app.pipeline.pipeline_runner import process_document_job
from app.retrieval.embeddings import embed_query
from app.storage import build_raw_document_key, get_storage


def _get_or_create_user(db: Session, email: str, full_name: str, password: str) -> User:
    u = db.query(User).filter(User.email == email.lower()).first()
    if u:
        return u
    u = User(email=email.lower(), full_name=full_name, password_hash=hash_password(password))
    db.add(u)
    db.flush()
    return u


def _get_or_create_firm(db: Session, name: str, slug: str, owner: User) -> Firm:
    f = db.query(Firm).filter(Firm.slug == slug).first()
    if f:
        return f
    f = Firm(name=name, slug=slug, created_by_user_id=owner.id)
    db.add(f)
    db.flush()
    return f


def _ensure_membership(db: Session, firm: Firm, user: User, role: str) -> None:
    m = (
        db.query(FirmMembership)
        .filter(FirmMembership.firm_id == firm.id, FirmMembership.user_id == user.id)
        .first()
    )
    if not m:
        db.add(FirmMembership(firm_id=firm.id, user_id=user.id, role=role))


def _get_or_create_workspace(
    db: Session, firm: Firm, name: str, code: str, description: str
) -> ClientWorkspace:
    ws = (
        db.query(ClientWorkspace)
        .filter(ClientWorkspace.firm_id == firm.id, ClientWorkspace.name == name)
        .first()
    )
    if ws:
        return ws
    ws = ClientWorkspace(firm_id=firm.id, name=name, code=code, description=description)
    db.add(ws)
    db.flush()
    return ws


def _ensure_assignment(db: Session, firm: Firm, ws: ClientWorkspace, user: User, role: str) -> None:
    a = (
        db.query(ClientAssignment)
        .filter(ClientAssignment.client_workspace_id == ws.id, ClientAssignment.user_id == user.id)
        .first()
    )
    if not a:
        db.add(
            ClientAssignment(
                firm_id=firm.id,
                client_workspace_id=ws.id,
                user_id=user.id,
                assignment_role=role,
            )
        )


def _generate_synthetic_firm_b_invoice_pdf() -> bytes:
    """Create a clean synthetic digital invoice PDF for Firm B (no fixture overlap)."""
    doc = fitz.open()
    page = doc.new_page()
    lines = [
        "TAX INVOICE",
        "HB-2026-881 | 05 DEC 2026 | INR | synthetic sample",
        "",
        "SUPPLIER / BILLED FROM",
        "Legal name: Crestline Cold Storage Equipment",
        "GSTIN sample: 07DEMOX0881H1ZX",
        "",
        "BUYER / BILL TO",
        "Name: Harborstone Logistics Client",
        "GSTIN sample: DEMO-BUYER-HB-881",
        "",
        "CONSIGNEE / SHIP TO",
        "Manufacturer: Crestline Cold Storage Equipment",
        "",
        "Description   Qty   Unit price   Amount",
        "Insulated dock curtain   4   4,500.00   18,000.00",
        "Pallet thermal probe   6   1,250.00   7,500.00",
        "",
        "Subtotal: INR 25,500.00",
        "IGST on taxable rows: INR 4,590.00",
        "Amount due as printed: INR 30,090.00",
    ]
    y = 50
    for ln in lines:
        page.insert_text((48, y), ln, fontsize=11)
        y += 20
    pdf_bytes = doc.tobytes()
    doc.close()
    return pdf_bytes


def _ingest_bytes_through_real_pipeline(
    db: Session,
    firm_id: str,
    workspace_id: str,
    user_id: str,
    filename: str,
    raw_bytes: bytes,
) -> Optional[str]:
    """Persist bytes and execute the exact real extraction + indexing pipeline (no hard-coded data)."""
    sha = hashlib.sha256(raw_bytes).hexdigest()
    storage = get_storage()
    existing = (
        db.query(Document)
        .filter(Document.client_workspace_id == workspace_id, Document.sha256 == sha)
        .first()
    )
    if existing:
        pages = db.query(DocumentPage).filter(DocumentPage.document_id == existing.id).all()
        missing_files = (not storage.exists(existing.storage_key)) or (not pages) or any(
            bool(p.rendered_image_key) and not storage.exists(p.rendered_image_key) for p in pages
        )
        sample_chunk = (
            db.query(DocumentChunk)
            .filter(DocumentChunk.document_id == existing.id)
            .first()
        )
        expected_dim = len(embed_query("dimension check"))
        dim_mismatch = (
            sample_chunk is not None
            and sample_chunk.embedding_json is not None
            and len(sample_chunk.embedding_json) != expected_dim
        )
        if existing.status == "READY" and not missing_files and not dim_mismatch:
            return existing.id

        # Restore ephemeral raw file if needed and re-run idempotent pipeline to recover READY + embeddings
        if not storage.exists(existing.storage_key):
            ext = filename.rsplit(".", 1)[-1].lower()
            mime = "application/pdf" if ext == "pdf" else ("image/png" if ext == "png" else "image/jpeg")
            if existing.storage_key == "pending":
                existing.storage_key = build_raw_document_key(firm_id, workspace_id, existing.id, ext)
            storage.put_bytes(existing.storage_key, raw_bytes, content_type=mime)

        job = (
            db.query(DocumentJob)
            .filter(DocumentJob.document_id == existing.id)
            .order_by(DocumentJob.created_at.desc())
            .first()
        )
        if job is None:
            job = DocumentJob(
                firm_id=firm_id,
                client_workspace_id=workspace_id,
                document_id=existing.id,
                status="QUEUED",
                stage="UPLOADED",
                max_retries=get_settings().worker_max_retries,
            )
            db.add(job)
        job.status = "QUEUED"
        job.stage = "UPLOADED"
        job.last_error = None
        existing.status = "QUEUED"
        existing.stage = "UPLOADED"
        db.commit()
        process_document_job(db, job.id)
        return existing.id

    ext = filename.rsplit(".", 1)[-1].lower()
    mime = "application/pdf" if ext == "pdf" else ("image/png" if ext == "png" else "image/jpeg")
    doc = Document(
        firm_id=firm_id,
        client_workspace_id=workspace_id,
        uploaded_by_user_id=user_id,
        original_filename=filename,
        mime_type=mime,
        file_extension=ext,
        size_bytes=len(raw_bytes),
        sha256=sha,
        storage_key="pending",
        status="QUEUED",
        stage="UPLOADED",
    )
    db.add(doc)
    db.flush()
    doc.storage_key = build_raw_document_key(firm_id, workspace_id, doc.id, ext)
    get_storage().put_bytes(doc.storage_key, raw_bytes, content_type=mime)

    job = DocumentJob(
        firm_id=firm_id,
        client_workspace_id=workspace_id,
        document_id=doc.id,
        status="QUEUED",
        stage="UPLOADED",
        max_retries=get_settings().worker_max_retries,
    )
    db.add(job)
    db.commit()

    process_document_job(db, job.id)
    return doc.id


def seed_demo_data(import_fixtures: bool = False, fixtures_root: Optional[Path] = None) -> dict:
    """Seed Firm A, Firm B, demo roles/users, client workspaces, and optionally real pipeline fixtures."""
    init_db()
    with session_scope() as db:
        # Firm A: Apex Accounting Partners
        apex_owner = _get_or_create_user(db, "owner.apex@practicedesk.demo", "Aarav Mehta (Firm A Owner)", "DemoApex!2026")
        apex_acc = _get_or_create_user(
            db, "priya.apex@practicedesk.demo", "Priya Nair (Firm A Accountant)", "DemoApex!2026"
        )
        juniper_client = _get_or_create_user(
            db, "client.juniper@practicedesk.demo", "Rohan Kapoor (Juniper Client User)", "DemoApex!2026"
        )

        firm_a = _get_or_create_firm(db, "Apex Accounting Partners", "apex-accounting", apex_owner)
        _ensure_membership(db, firm_a, apex_owner, "owner")
        _ensure_membership(db, firm_a, apex_acc, "accountant")
        _ensure_membership(db, firm_a, juniper_client, "client_user")

        ws_juniper = _get_or_create_workspace(
            db, firm_a, "Juniper Transit", "JUNIPER", "Freight & industrial supplies client"
        )
        ws_meridian = _get_or_create_workspace(
            db, firm_a, "Meridian Venue Works", "MERIDIAN", "Venue engineering & GST compliance client"
        )
        ws_cedar = _get_or_create_workspace(
            db, firm_a, "Cedar Fulfilment", "CEDAR", "Cold-chain fulfilment & logistics contracts"
        )

        # Accountant Priya is intentionally assigned ONLY to Juniper & Cedar (NOT Meridian!)
        _ensure_assignment(db, firm_a, ws_juniper, apex_acc, "accountant")
        _ensure_assignment(db, firm_a, ws_cedar, apex_acc, "accountant")
        # Client user belongs ONLY to Juniper Transit
        _ensure_assignment(db, firm_a, ws_juniper, juniper_client, "client_user")

        # Firm B: Harborstone CPA Group (completely isolated tenant)
        harbor_owner = _get_or_create_user(
            db, "owner.harbor@practicedesk.demo", "Maya Lin (Firm B Owner)", "DemoHarbor!2026"
        )
        firm_b = _get_or_create_firm(db, "Harborstone CPA Group", "harborstone-cpa", harbor_owner)
        _ensure_membership(db, firm_b, harbor_owner, "owner")
        ws_harbor = _get_or_create_workspace(
            db, firm_b, "Harborstone Logistics", "HARBOR", "Independent tenant workspace for Firm B"
        )

        db.commit()

        ingested = []
        if import_fixtures:
            here = Path(__file__).resolve()
            candidates = [
                here.parents[2] / "fixtures" / "UBI_SDE_Dense_Demo_Fixtures" if len(here.parents) > 2 else None,
                here.parents[1] / "fixtures" / "UBI_SDE_Dense_Demo_Fixtures",
                Path("/app/fixtures/UBI_SDE_Dense_Demo_Fixtures"),
            ]
            root = fixtures_root or next((c for c in candidates if c is not None and c.exists()), candidates[1])
            mapping = [
                (firm_a.id, ws_juniper.id, apex_owner.id, root / "01_Juniper_Transit"),
                (firm_a.id, ws_meridian.id, apex_owner.id, root / "02_Meridian_Venue_Works"),
                (firm_a.id, ws_cedar.id, apex_owner.id, root / "03_Cedar_Fulfilment"),
            ]
            for fid, wid, uid, folder in mapping:
                if folder.exists():
                    for file_path in sorted(folder.iterdir()):
                        if file_path.is_file() and file_path.suffix.lower() in (".pdf", ".png", ".jpg", ".jpeg"):
                            try:
                                doc_id = _ingest_bytes_through_real_pipeline(
                                    db, fid, wid, uid, file_path.name, file_path.read_bytes()
                                )
                                ingested.append((file_path.name, doc_id))
                            except Exception as exc:
                                db.rollback()
                                log_event(get_logger("practicedesk.seed"), "warning", "Seeded fixture failed", filename=file_path.name, error=str(exc))

            # Also seed synthetic Harborstone invoice in Firm B so Firm B has a READY doc immediately
            fb_pdf = _generate_synthetic_firm_b_invoice_pdf()
            try:
                doc_id = _ingest_bytes_through_real_pipeline(
                    db, firm_b.id, ws_harbor.id, harbor_owner.id, "harborstone_equipment_invoice.pdf", fb_pdf
                )
                ingested.append(("harborstone_equipment_invoice.pdf", doc_id))
            except Exception as exc:
                db.rollback()
                log_event(get_logger("practicedesk.seed"), "warning", "Harborstone seed failed", error=str(exc))

        return {
            "firm_a_id": firm_a.id,
            "firm_b_id": firm_b.id,
            "ws_juniper_id": ws_juniper.id,
            "ws_meridian_id": ws_meridian.id,
            "ws_cedar_id": ws_cedar.id,
            "ws_harbor_id": ws_harbor.id,
            "ingested": ingested,
        }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Seed Practice Desk demo tenants and optionally index fixtures.")
    parser.add_argument("--import-fixtures", action="store_true", help="Run real extraction & indexing on demo fixtures.")
    args = parser.parse_args()
    summary = seed_demo_data(import_fixtures=args.import_fixtures)
    print("Seed complete:", summary)
