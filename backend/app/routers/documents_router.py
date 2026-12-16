"""Document upload (with SHA-256 deduplication), async job status, extraction inspection, and content streaming."""

from datetime import datetime, timezone
import hashlib
from typing import List, Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Response, UploadFile, status
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.auth import get_current_user, require_document_access, require_workspace_access
from app.config import get_settings
from app.database import get_db
from app.logging_utils import get_logger, log_event
from app.models import Document, DocumentJob, DocumentPage, ExtractedField, StructuredInvoice
from app.pipeline.classifier import UploadValidationError, validate_upload_bytes
from app.queue import get_queue
from app.schemas import (
    BatchUploadResponse,
    DocumentExtractionResponse,
    DocumentJobOut,
    DocumentOut,
    DocumentPageOut,
    ExtractedFieldOut,
    InvoiceLineItemOut,
    RetryRequest,
    StructuredInvoiceOut,
    TableOut,
    TextBlockOut,
    UploadItemResult,
)
from app.storage import build_raw_document_key, get_storage

router = APIRouter(tags=["documents"])
logger = get_logger("practicedesk.documents")


def _serialize_job(job: Optional[DocumentJob]) -> Optional[DocumentJobOut]:
    if not job:
        return None
    return DocumentJobOut(
        id=job.id,
        document_id=job.document_id,
        status=job.status,
        stage=job.stage,
        attempt_count=job.attempt_count,
        max_retries=job.max_retries,
        last_error=job.last_error,
        extraction_ms=job.extraction_ms,
        ocr_ms=job.ocr_ms,
        indexing_ms=job.indexing_ms,
        created_at=job.created_at,
        started_at=job.started_at,
        finished_at=job.finished_at,
    )


def _serialize_document(db: Session, doc: Document) -> DocumentOut:
    latest_job = (
        db.query(DocumentJob)
        .filter(DocumentJob.document_id == doc.id)
        .order_by(DocumentJob.created_at.desc())
        .first()
    )
    return DocumentOut(
        id=doc.id,
        firm_id=doc.firm_id,
        client_workspace_id=doc.client_workspace_id,
        original_filename=doc.original_filename,
        mime_type=doc.mime_type,
        file_extension=doc.file_extension,
        size_bytes=doc.size_bytes,
        sha256=doc.sha256,
        document_type=doc.document_type,
        page_count=doc.page_count,
        status=doc.status,
        stage=doc.stage,
        error_message=doc.error_message,
        error_stage=doc.error_stage,
        duplicate_count=doc.duplicate_count,
        created_at=doc.created_at,
        updated_at=doc.updated_at,
        ready_at=doc.ready_at,
        latest_job=_serialize_job(latest_job),
    )


@router.get("/clients/{workspace_id}/documents", response_model=List[DocumentOut])
def list_workspace_documents(
    workspace_id: str,
    user=Depends(get_current_user),
    db: Session = Depends(get_db),
) -> List[DocumentOut]:
    """List documents inside an authorized client workspace."""
    ctx = require_workspace_access(db, user, workspace_id)
    docs = (
        db.query(Document)
        .filter(Document.firm_id == ctx.firm.id, Document.client_workspace_id == ctx.workspace.id)
        .order_by(Document.created_at.desc())
        .all()
    )
    return [_serialize_document(db, d) for d in docs]


@router.post(
    "/clients/{workspace_id}/documents",
    response_model=BatchUploadResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
async def upload_documents(
    workspace_id: str,
    files: List[UploadFile] = File(...),
    simulate_transient_failures: int = Form(default=0),
    user=Depends(get_current_user),
    db: Session = Depends(get_db),
) -> BatchUploadResponse:
    """
    Validate and persist uploaded PDFs/PNGs/JPEGs, enforce SHA-256 deduplication per workspace,
    enqueue background jobs, and return 202 immediately without blocking on OCR or indexing.
    """
    ctx = require_workspace_access(db, user, workspace_id, require_write=True)
    settings = get_settings()
    storage = get_storage()
    queue = get_queue()

    if not files:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="At least one file is required")

    # Check current PDF quota in workspace
    existing_pdf_count = (
        db.query(func.count(Document.id))
        .filter(Document.client_workspace_id == ctx.workspace.id, Document.file_extension == "pdf")
        .scalar()
        or 0
    )

    results: List[UploadItemResult] = []
    pending_pdf_count = 0

    for up in files:
        raw_name = (up.filename or "upload").replace("\\", "/").split("/")[-1][:250]
        raw_bytes = await up.read()
        try:
            validated = validate_upload_bytes(raw_name, up.content_type, raw_bytes, settings.max_upload_bytes)
        except UploadValidationError as exc:
            raise HTTPException(status_code=exc.status_code, detail=f"{raw_name}: {exc.message}") from exc

        sha256_hex = hashlib.sha256(raw_bytes).hexdigest()
        existing = (
            db.query(Document)
            .filter(Document.client_workspace_id == ctx.workspace.id, Document.sha256 == sha256_hex)
            .first()
        )
        if existing:
            existing.duplicate_count += 1
            latest_job = (
                db.query(DocumentJob)
                .filter(DocumentJob.document_id == existing.id)
                .order_by(DocumentJob.created_at.desc())
                .first()
            )
            db.commit()
            log_event(
                logger,
                "info",
                "Exact-byte duplicate upload deduplicated",
                firm_id=ctx.firm.id,
                workspace_id=ctx.workspace.id,
                document_id=existing.id,
                sha256=sha256_hex[:12],
            )
            results.append(
                UploadItemResult(
                    document_id=existing.id,
                    job_id=latest_job.id if latest_job else None,
                    original_filename=existing.original_filename,
                    sha256=sha256_hex,
                    status=existing.status,
                    stage=existing.stage,
                    duplicate=True,
                    message=f"Exact-byte duplicate of '{existing.original_filename}'; reused existing document without duplicate indexing.",
                )
            )
            continue

        if validated.extension == "pdf":
            if existing_pdf_count + pending_pdf_count >= settings.max_pdfs_per_workspace:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Workspace PDF limit ({settings.max_pdfs_per_workspace} PDFs) reached.",
                )
            pending_pdf_count += 1

        doc = Document(
            firm_id=ctx.firm.id,
            client_workspace_id=ctx.workspace.id,
            uploaded_by_user_id=user.id,
            original_filename=raw_name,
            mime_type=validated.mime_type,
            file_extension=validated.extension,
            size_bytes=validated.size_bytes,
            sha256=sha256_hex,
            storage_key="pending",
            status="QUEUED",
            stage="UPLOADED",
        )
        try:
            db.add(doc)
            db.flush()
            doc.storage_key = build_raw_document_key(ctx.firm.id, ctx.workspace.id, doc.id, validated.extension)
            storage.put_bytes(doc.storage_key, raw_bytes, content_type=validated.mime_type)

            job = DocumentJob(
                firm_id=ctx.firm.id,
                client_workspace_id=ctx.workspace.id,
                document_id=doc.id,
                status="QUEUED",
                stage="UPLOADED",
                max_retries=settings.worker_max_retries,
                simulate_transient_failures=max(0, min(5, simulate_transient_failures)),
            )
            db.add(job)
            db.commit()
        except IntegrityError:
            db.rollback()
            # Concurrent exact-byte race resolved cleanly via unique constraint
            existing_race = (
                db.query(Document)
                .filter(Document.client_workspace_id == ctx.workspace.id, Document.sha256 == sha256_hex)
                .first()
            )
            if existing_race:
                results.append(
                    UploadItemResult(
                        document_id=existing_race.id,
                        job_id=None,
                        original_filename=existing_race.original_filename,
                        sha256=sha256_hex,
                        status=existing_race.status,
                        stage=existing_race.stage,
                        duplicate=True,
                        message="Exact-byte duplicate detected concurrently; reused existing document.",
                    )
                )
                continue
            raise

        queue.enqueue(job.id, ctx.firm.id, ctx.workspace.id)
        results.append(
            UploadItemResult(
                document_id=doc.id,
                job_id=job.id,
                original_filename=doc.original_filename,
                sha256=doc.sha256,
                status=doc.status,
                stage=doc.stage,
                duplicate=False,
                message="Accepted and queued for asynchronous processing.",
            )
        )

    return BatchUploadResponse(firm_id=ctx.firm.id, client_workspace_id=ctx.workspace.id, accepted=results)


@router.get("/documents/{document_id}", response_model=DocumentOut)
def get_document(
    document_id: str,
    user=Depends(get_current_user),
    db: Session = Depends(get_db),
) -> DocumentOut:
    doc, _ = require_document_access(db, user, document_id)
    return _serialize_document(db, doc)


@router.get("/documents/{document_id}/status", response_model=DocumentJobOut)
def get_document_status(
    document_id: str,
    user=Depends(get_current_user),
    db: Session = Depends(get_db),
) -> DocumentJobOut:
    doc, _ = require_document_access(db, user, document_id)
    job = (
        db.query(DocumentJob)
        .filter(DocumentJob.document_id == doc.id)
        .order_by(DocumentJob.created_at.desc())
        .first()
    )
    if not job:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Job not found")
    return _serialize_job(job)


@router.post("/documents/{document_id}/retry", response_model=DocumentJobOut, status_code=status.HTTP_202_ACCEPTED)
def retry_document_job(
    document_id: str,
    req: RetryRequest = RetryRequest(),
    user=Depends(get_current_user),
    db: Session = Depends(get_db),
) -> DocumentJobOut:
    """Safely re-enqueue a failed or existing document for idempotent reprocessing."""
    doc, ctx = require_document_access(db, user, document_id, require_write=True)
    settings = get_settings()

    doc.status = "QUEUED"
    doc.stage = "UPLOADED"
    doc.error_message = None
    doc.error_stage = None

    job = DocumentJob(
        firm_id=ctx.firm.id,
        client_workspace_id=ctx.workspace.id,
        document_id=doc.id,
        status="QUEUED",
        stage="UPLOADED",
        attempt_count=0,
        max_retries=settings.worker_max_retries,
        simulate_transient_failures=req.simulate_transient_failures,
        created_at=datetime.now(timezone.utc),
    )
    db.add(job)
    db.commit()
    get_queue().enqueue(job.id, ctx.firm.id, ctx.workspace.id)
    return _serialize_job(job)


def _build_extraction_response(db: Session, doc: Document) -> DocumentExtractionResponse:
    pages = (
        db.query(DocumentPage)
        .filter(DocumentPage.document_id == doc.id)
        .order_by(DocumentPage.page_number.asc())
        .all()
    )
    fields = (
        db.query(ExtractedField)
        .filter(ExtractedField.document_id == doc.id)
        .order_by(ExtractedField.page_number.asc(), ExtractedField.category.asc())
        .all()
    )
    inv = db.query(StructuredInvoice).filter(StructuredInvoice.document_id == doc.id).first()

    pages_out = [
        DocumentPageOut(
            page_number=p.page_number,
            extraction_method=p.extraction_method,
            applied_rotation_deg=p.applied_rotation_deg,
            deskew_angle_deg=p.deskew_angle_deg,
            avg_confidence=p.avg_confidence,
            page_width=p.page_width,
            page_height=p.page_height,
            image_url=f"/documents/{doc.id}/pages/{p.page_number}/image" if p.rendered_image_key else None,
            transcription_text=p.transcription_text,
            blocks=[TextBlockOut(**b) for b in (p.blocks_json or [])],
            tables=[TableOut(**t) for t in (p.tables_json or [])],
        )
        for p in pages
    ]

    all_fields_out = [
        ExtractedFieldOut(
            id=f.id,
            page_number=f.page_number,
            category=f.category,
            field_name=f.field_name,
            field_value=f.field_value,
            severity=f.severity,
            confidence=f.confidence,
            extraction_method=f.extraction_method,
            bbox=f.bbox_json,
            source_text=f.source_text,
            metadata=f.metadata_json or {},
        )
        for f in fields
    ]
    warnings_out = [f for f in all_fields_out if f.severity in ("warning", "needs_review") or f.category in ("warning", "ambiguous_region", "handwritten_note")]

    inv_out = None
    if inv:
        inv_out = StructuredInvoiceOut(
            doc_kind=inv.doc_kind,
            vendor_name=inv.vendor_name,
            vendor_gstin=inv.vendor_gstin,
            buyer_name=inv.buyer_name,
            buyer_gstin=inv.buyer_gstin,
            manufacturer_name=inv.manufacturer_name,
            manufacturer_gstin=inv.manufacturer_gstin,
            invoice_number=inv.invoice_number,
            original_invoice_ref=inv.original_invoice_ref,
            invoice_date=inv.invoice_date,
            currency=inv.currency,
            subtotal_amount=inv.subtotal_amount,
            tax_amount=inv.tax_amount,
            total_amount=inv.total_amount,
            computed_line_sum=inv.computed_line_sum,
            has_total_mismatch=inv.has_total_mismatch,
            mismatch_details=inv.mismatch_details,
            provenance=inv.provenance_json or {},
            line_items=[
                InvoiceLineItemOut(
                    line_index=li.line_index,
                    page_number=li.page_number,
                    sku=li.sku,
                    description=li.description,
                    hsn=li.hsn,
                    uom=li.uom,
                    quantity=li.quantity,
                    unit_price=li.unit_price,
                    tax_rate=li.tax_rate,
                    amount=li.amount,
                    confidence=li.confidence,
                    bbox=li.bbox_json,
                    source_text=li.source_text,
                )
                for li in inv.line_items
            ],
        )

    return DocumentExtractionResponse(
        document=_serialize_document(db, doc),
        pages=pages_out,
        extracted_fields=all_fields_out,
        warnings=warnings_out,
        structured_invoice=inv_out,
    )


@router.get("/documents/{document_id}/extraction", response_model=DocumentExtractionResponse)
def get_document_extraction(
    document_id: str,
    user=Depends(get_current_user),
    db: Session = Depends(get_db),
) -> DocumentExtractionResponse:
    """Return full page-by-page transcription, structured invoice, warnings, and provenance."""
    doc, _ = require_document_access(db, user, document_id)
    return _build_extraction_response(db, doc)


@router.get("/documents/{document_id}/export")
def export_document_extraction_json(
    document_id: str,
    user=Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Response:
    """Export traceable extraction JSON with attachment headers (tenant-isolated)."""
    doc, _ = require_document_access(db, user, document_id)
    payload = _build_extraction_response(db, doc).model_dump_json(indent=2)
    safe_name = doc.original_filename.rsplit(".", 1)[0]
    return Response(
        content=payload,
        media_type="application/json",
        headers={"Content-Disposition": f'attachment; filename="{safe_name}_extraction.json"'},
    )


@router.get("/documents/{document_id}/content")
def download_document_content(
    document_id: str,
    user=Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Response:
    """Serve raw document bytes strictly after enforcing firm + workspace boundaries."""
    doc, _ = require_document_access(db, user, document_id)
    raw = get_storage().get_bytes(doc.storage_key)
    return Response(
        content=raw,
        media_type=doc.mime_type,
        headers={"Content-Disposition": f'inline; filename="{doc.original_filename}"'},
    )


@router.get("/documents/{document_id}/pages/{page_number}/image")
def get_rendered_page_image(
    document_id: str,
    page_number: int,
    user=Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Response:
    """Serve rendered upright PNG page image for the interactive Evidence Viewer."""
    doc, _ = require_document_access(db, user, document_id)
    page = (
        db.query(DocumentPage)
        .filter(DocumentPage.document_id == doc.id, DocumentPage.page_number == page_number)
        .first()
    )
    if not page or not page.rendered_image_key:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Rendered page image not found")
    png = get_storage().get_bytes(page.rendered_image_key)
    return Response(content=png, media_type="image/png")
