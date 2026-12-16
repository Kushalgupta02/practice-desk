"""Atomic, idempotent extraction + indexing pipeline runner for background jobs."""

from datetime import datetime, timezone
import time
from typing import Optional

from sqlalchemy.orm import Session

from app.logging_utils import get_logger, log_event, metrics
from app.models import (
    ClientWorkspace,
    Document,
    DocumentChunk,
    DocumentJob,
    DocumentPage,
    ExtractedField,
    InvoiceLineItem,
    StructuredInvoice,
)
from app.pipeline.chunker import build_document_chunks
from app.pipeline.classifier import CorruptDocumentError
from app.pipeline.extractor import extract_document_bytes
from app.pipeline.invoice_parser import parse_structured_document
from app.retrieval.embeddings import embed_texts
from app.storage import build_rendered_page_key, get_storage

logger = get_logger("practicedesk.pipeline")


class TransientProcessingError(Exception):
    """Recoverable error eligible for bounded exponential-backoff retry."""


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _clear_prior_document_outputs(db: Session, document_id: str) -> None:
    """Idempotency guard: remove any partial/prior extracted artifacts before writing fresh outputs."""
    db.query(DocumentChunk).filter(DocumentChunk.document_id == document_id).delete(synchronize_session=False)
    db.query(InvoiceLineItem).filter(InvoiceLineItem.document_id == document_id).delete(synchronize_session=False)
    db.query(StructuredInvoice).filter(StructuredInvoice.document_id == document_id).delete(synchronize_session=False)
    db.query(ExtractedField).filter(ExtractedField.document_id == document_id).delete(synchronize_session=False)
    db.query(DocumentPage).filter(DocumentPage.document_id == document_id).delete(synchronize_session=False)
    db.flush()


def process_document_job(db: Session, job_id: str) -> None:
    """
    Execute EXTRACTING -> EXTRACTED -> INDEXING -> READY (or *_FAILED) cleanly and idempotently.
    Never exposes a partially indexed document as READY.
    """
    job = db.query(DocumentJob).filter(DocumentJob.id == job_id).first()
    if not job:
        log_event(logger, "warning", "Job not found", job_id=job_id)
        return

    doc = db.query(Document).filter(Document.id == job.document_id).first()
    if not doc:
        job.status = "FAILED"
        job.stage = "EXTRACTION_FAILED"
        job.last_error = "Parent document record missing."
        job.finished_at = _utcnow()
        db.commit()
        return

    storage = get_storage()
    job.attempt_count += 1
    job.started_at = job.started_at or _utcnow()
    job.status = "PROCESSING"
    job.stage = "EXTRACTING"
    doc.status = "PROCESSING"
    doc.stage = "EXTRACTING"
    doc.error_message = None
    doc.error_stage = None
    db.commit()

    log_event(
        logger,
        "info",
        "Starting document extraction",
        job_id=job.id,
        document_id=doc.id,
        firm_id=doc.firm_id,
        workspace_id=doc.client_workspace_id,
        attempt=job.attempt_count,
    )

    # Simulated transient error hook for testing/demonstrating bounded retry recovery
    if job.simulate_transient_failures > 0:
        job.simulate_transient_failures -= 1
        db.commit()
        raise TransientProcessingError(
            "Simulated transient OCR/storage timeout (will recover automatically via bounded retry)."
        )

    # --- STAGE 1: EXTRACTION ---
    try:
        raw_bytes = storage.get_bytes(doc.storage_key)
        doc_data = extract_document_bytes(raw_bytes, doc.file_extension, doc.original_filename)
        invoice_bundle, extracted_fields = parse_structured_document(doc_data)
    except CorruptDocumentError as exc:
        _mark_terminal_failure(db, doc, job, "EXTRACTION_FAILED", str(exc))
        raise
    except TransientProcessingError:
        raise
    except Exception as exc:
        _mark_terminal_failure(db, doc, job, "EXTRACTION_FAILED", f"Extraction error: {exc}")
        raise

    # Persist rendered page images & record EXTRACTED checkpoint
    page_image_keys = {}
    for pg in doc_data.pages:
        if pg.rendered_png_bytes:
            img_key = build_rendered_page_key(doc.firm_id, doc.client_workspace_id, doc.id, pg.page_number)
            storage.put_bytes(img_key, pg.rendered_png_bytes, content_type="image/png")
            page_image_keys[pg.page_number] = img_key

    job.extraction_ms = doc_data.extraction_ms
    job.ocr_ms = doc_data.ocr_ms
    job.stage = "EXTRACTED"
    doc.stage = "EXTRACTED"
    doc.document_type = doc_data.document_type
    doc.page_count = doc_data.page_count
    db.commit()

    metrics.observe_ms("extraction_ms", doc_data.extraction_ms)
    if doc_data.ocr_ms > 0:
        metrics.observe_ms("ocr_ms", doc_data.ocr_ms)

    # --- STAGE 2: CHUNKING, EMBEDDING & ATOMIC INDEXING ---
    t_idx = time.perf_counter()
    job.stage = "INDEXING"
    doc.stage = "INDEXING"
    db.commit()

    try:
        chunks = build_document_chunks(doc_data, doc.original_filename)
        texts_to_embed = [f"{c.context_prefix}\n{c.text}" for c in chunks]
        embeddings = embed_texts(texts_to_embed)

        # Atomic idempotent write: clear any prior outputs and commit pages + invoice + chunks together
        _clear_prior_document_outputs(db, doc.id)

        for pg in doc_data.pages:
            db.add(
                DocumentPage(
                    firm_id=doc.firm_id,
                    client_workspace_id=doc.client_workspace_id,
                    document_id=doc.id,
                    page_number=pg.page_number,
                    extraction_method=pg.extraction_method,
                    applied_rotation_deg=pg.applied_rotation_deg,
                    deskew_angle_deg=pg.deskew_angle_deg,
                    avg_confidence=pg.avg_confidence,
                    page_width=pg.page_width,
                    page_height=pg.page_height,
                    rendered_image_key=page_image_keys.get(pg.page_number),
                    transcription_text=pg.transcription_text,
                    blocks_json=pg.blocks,
                    tables_json=pg.tables,
                )
            )

        for ef in extracted_fields:
            db.add(
                ExtractedField(
                    firm_id=doc.firm_id,
                    client_workspace_id=doc.client_workspace_id,
                    document_id=doc.id,
                    page_number=ef.page_number,
                    category=ef.category,
                    field_name=ef.field_name,
                    field_value=ef.field_value,
                    severity=ef.severity,
                    confidence=ef.confidence,
                    extraction_method=ef.extraction_method,
                    bbox_json=ef.bbox,
                    source_text=ef.source_text,
                    metadata_json=ef.metadata,
                )
            )

        if invoice_bundle is not None:
            inv = StructuredInvoice(
                firm_id=doc.firm_id,
                client_workspace_id=doc.client_workspace_id,
                document_id=doc.id,
                doc_kind=invoice_bundle.doc_kind,
                vendor_name=invoice_bundle.vendor_name,
                vendor_gstin=invoice_bundle.vendor_gstin,
                buyer_name=invoice_bundle.buyer_name,
                buyer_gstin=invoice_bundle.buyer_gstin,
                manufacturer_name=invoice_bundle.manufacturer_name,
                manufacturer_gstin=invoice_bundle.manufacturer_gstin,
                invoice_number=invoice_bundle.invoice_number,
                original_invoice_ref=invoice_bundle.original_invoice_ref,
                invoice_date=invoice_bundle.invoice_date,
                currency=invoice_bundle.currency,
                subtotal_amount=invoice_bundle.subtotal_amount,
                tax_amount=invoice_bundle.tax_amount,
                total_amount=invoice_bundle.total_amount,
                computed_line_sum=invoice_bundle.computed_line_sum,
                has_total_mismatch=invoice_bundle.has_total_mismatch,
                mismatch_details=invoice_bundle.mismatch_details,
                provenance_json=invoice_bundle.provenance,
            )
            db.add(inv)
            db.flush()
            for item in invoice_bundle.line_items:
                db.add(
                    InvoiceLineItem(
                        firm_id=doc.firm_id,
                        client_workspace_id=doc.client_workspace_id,
                        document_id=doc.id,
                        invoice_id=inv.id,
                        line_index=item.line_index,
                        page_number=item.page_number,
                        sku=item.sku,
                        description=item.description,
                        hsn=item.hsn,
                        uom=item.uom,
                        quantity=item.quantity,
                        unit_price=item.unit_price,
                        tax_rate=item.tax_rate,
                        amount=item.amount,
                        confidence=item.confidence,
                        bbox_json=item.bbox,
                        source_text=item.source_text,
                    )
                )

        for c, emb in zip(chunks, embeddings):
            db.add(
                DocumentChunk(
                    firm_id=doc.firm_id,
                    client_workspace_id=doc.client_workspace_id,
                    document_id=doc.id,
                    chunk_index=c.chunk_index,
                    page_number=c.page_number,
                    section_title=c.section_title,
                    chunk_type=c.chunk_type,
                    text=c.text,
                    context_prefix=c.context_prefix,
                    bbox_json=c.bbox,
                    embedding_json=emb,
                    metadata_json=c.metadata,
                )
            )

        # Bump workspace index_version so cached search/chat results automatically invalidate!
        ws = db.query(ClientWorkspace).filter(ClientWorkspace.id == doc.client_workspace_id).first()
        if ws:
            ws.index_version = (ws.index_version or 1) + 1

        idx_ms = round((time.perf_counter() - t_idx) * 1000.0, 2)
        job.indexing_ms = idx_ms
        job.status = "READY"
        job.stage = "READY"
        job.finished_at = _utcnow()
        job.last_error = None

        doc.status = "READY"
        doc.stage = "READY"
        doc.ready_at = _utcnow()
        doc.error_message = None
        doc.error_stage = None
        db.commit()

        metrics.inc("jobs_ready")
        metrics.observe_ms("indexing_ms", idx_ms)
        log_event(
            logger,
            "info",
            "Document indexed and READY",
            job_id=job.id,
            document_id=doc.id,
            firm_id=doc.firm_id,
            workspace_id=doc.client_workspace_id,
            chunks=len(chunks),
            extraction_ms=job.extraction_ms,
            indexing_ms=idx_ms,
        )
    except Exception as exc:
        db.rollback()
        _mark_terminal_failure(db, doc, job, "INDEXING_FAILED", f"Indexing error: {exc}")
        raise


def _mark_terminal_failure(
    db: Session,
    doc: Document,
    job: DocumentJob,
    stage: str,
    message: str,
) -> None:
    """Persist explicit failure stage without exposing partial index chunks."""
    _clear_prior_document_outputs(db, doc.id)
    doc.status = "FAILED"
    doc.stage = stage
    doc.error_stage = stage
    doc.error_message = message[:2000]

    job.status = "FAILED"
    job.stage = stage
    job.last_error = message[:2000]
    job.finished_at = _utcnow()
    db.commit()

    metrics.inc(f"jobs_{stage.lower()}")
    log_event(
        logger,
        "error",
        "Document processing failed",
        job_id=job.id,
        document_id=doc.id,
        firm_id=doc.firm_id,
        workspace_id=doc.client_workspace_id,
        stage=stage,
        error=message[:300],
    )
