"""Standalone background worker consuming Redis job queue with fair tenant bounds & bounded retries."""

from datetime import datetime, timedelta, timezone
import signal
import sys
import time
from typing import Optional

from app.config import get_settings
from app.database import init_db, session_scope
from app.logging_utils import get_logger, log_event, metrics
from app.models import Document, DocumentJob
from app.pipeline.classifier import CorruptDocumentError
from app.pipeline.pipeline_runner import TransientProcessingError, process_document_job
from app.queue import JobQueue, get_queue

logger = get_logger("practicedesk.worker")
_STOP = False


def _handle_sig(*_args) -> None:
    global _STOP
    _STOP = True


def recover_unfinished_jobs_on_startup(queue: JobQueue) -> int:
    """Re-enqueue jobs interrupted by an unexpected worker/app restart."""
    recovered = queue.recover_orphaned_processing()
    with session_scope() as db:
        interrupted = (
            db.query(DocumentJob)
            .filter(DocumentJob.status.in_(["QUEUED", "PROCESSING"]))
            .all()
        )
        for job in interrupted:
            # Reset interrupted PROCESSING jobs cleanly to QUEUED
            if job.status == "PROCESSING":
                job.status = "QUEUED"
                job.stage = "UPLOADED"
                doc = db.query(Document).filter(Document.id == job.document_id).first()
                if doc:
                    doc.status = "QUEUED"
                    doc.stage = "UPLOADED"
                queue.enqueue(job.id, job.firm_id, job.client_workspace_id)
                recovered += 1
    if recovered:
        log_event(logger, "warning", "Recovered interrupted jobs after restart", count=recovered)
    return recovered


def process_single_queue_payload(queue: JobQueue, payload: dict) -> None:
    """Run one popped queue message with per-tenant slot bounds and bounded retry logic."""
    settings = get_settings()
    job_id = payload.get("job_id")
    firm_id = payload.get("firm_id")
    workspace_id = payload.get("client_workspace_id")
    if not job_id or not firm_id or not workspace_id:
        queue.ack(payload)
        return

    if not queue.acquire_tenant_slot(firm_id, settings.worker_per_tenant_concurrency):
        # Fair queuing: push back so other firms proceed without starvation
        queue.requeue_back(payload)
        time.sleep(0.15)
        return

    try:
        with session_scope() as db:
            process_document_job(db, job_id)
        queue.ack(payload)
    except CorruptDocumentError as exc:
        queue.push_dlq(payload, f"terminal_corrupt: {exc}")
    except TransientProcessingError as exc:
        with session_scope() as db:
            job = db.query(DocumentJob).filter(DocumentJob.id == job_id).first()
            doc = db.query(Document).filter(Document.id == job.document_id).first() if job else None
            if job and job.attempt_count < job.max_retries:
                delay = settings.worker_retry_base_seconds * (2 ** max(0, job.attempt_count - 1))
                job.status = "QUEUED"
                job.stage = "UPLOADED"
                job.last_error = str(exc)
                job.next_retry_at = datetime.now(timezone.utc) + timedelta(seconds=delay)
                if doc:
                    doc.status = "QUEUED"
                    doc.stage = "UPLOADED"
                    doc.error_message = f"Transient failure; retry {job.attempt_count}/{job.max_retries} in {delay}s: {exc}"
                db.commit()
                queue.ack(payload)
                queue.schedule_retry(job_id, firm_id, workspace_id, delay)
                metrics.inc("jobs_retried")
            else:
                if job:
                    job.status = "FAILED"
                    job.stage = "EXTRACTION_FAILED"
                    job.last_error = f"Retries exhausted ({job.attempt_count}/{job.max_retries}): {exc}"
                    job.finished_at = datetime.now(timezone.utc)
                if doc:
                    doc.status = "FAILED"
                    doc.stage = "EXTRACTION_FAILED"
                    doc.error_stage = "EXTRACTION_FAILED"
                    doc.error_message = f"Retries exhausted: {exc}"
                db.commit()
                queue.push_dlq(payload, f"retries_exhausted: {exc}")
    except Exception as exc:
        queue.push_dlq(payload, f"unexpected_failure: {exc}")
    finally:
        queue.release_tenant_slot(firm_id)


def run_worker_loop(poll_once: bool = False, register_signals: bool = True) -> None:
    """Main blocking worker loop."""
    if register_signals:
        signal.signal(signal.SIGINT, _handle_sig)
        signal.signal(signal.SIGTERM, _handle_sig)

    init_db()
    queue = get_queue()
    recover_unfinished_jobs_on_startup(queue)
    log_event(logger, "info", "Practice Desk background worker started")

    while not _STOP:
        try:
            payload = queue.pop_next(timeout_seconds=1)
            if payload:
                process_single_queue_payload(queue, payload)
        except Exception as exc:
            log_event(logger, "error", "Worker loop error", error=str(exc))
            time.sleep(1.0)
        if poll_once:
            break


if __name__ == "__main__":
    run_worker_loop()
