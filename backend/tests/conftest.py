"""Shared test fixtures providing isolated database, temp object storage, and deterministic queue."""

from collections import deque
import json
from pathlib import Path
import time
from typing import Any, Dict, Optional

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database import Base, get_db, init_db
from app.main import create_app
import app.queue as queue_mod
from app.storage import LocalStorageBackend, reset_storage_for_tests

FIXTURES_ROOT = (
    Path(__file__).resolve().parents[2] / "fixtures" / "UBI_SDE_Dense_Demo_Fixtures"
)


class InMemoryTestQueue:
    """Deterministic Redis-compatible queue double for isolated unit/integration tests."""

    def __init__(self) -> None:
        self.ready = deque()
        self.processing = []
        self.retry_zset = []
        self.dlq = []
        self.tenant_active: Dict[str, int] = {}
        self.kv: Dict[str, str] = {}

        class _FakeClient:
            def __init__(self, outer: "InMemoryTestQueue") -> None:
                self._outer = outer

            def get(self, k: str) -> Optional[str]:
                return self._outer.kv.get(k)

            def setex(self, k: str, _ttl: int, v: str) -> None:
                self._outer.kv[k] = v

        self.client = _FakeClient(self)

    def ping(self) -> bool:
        return True

    def enqueue(self, job_id: str, firm_id: str, client_workspace_id: str) -> None:
        self.ready.appendleft({"job_id": job_id, "firm_id": firm_id, "client_workspace_id": client_workspace_id})

    def schedule_retry(self, job_id: str, firm_id: str, client_workspace_id: str, delay_seconds: int) -> None:
        self.retry_zset.append(
            (time.time() + delay_seconds, {"job_id": job_id, "firm_id": firm_id, "client_workspace_id": client_workspace_id})
        )

    def promote_due_retries(self) -> int:
        now = time.time()
        due = [item for ts, item in self.retry_zset if ts <= now]
        self.retry_zset = [(ts, item) for ts, item in self.retry_zset if ts > now]
        for item in due:
            self.ready.appendleft(item)
        return len(due)

    def pop_next(self, timeout_seconds: int = 1) -> Optional[Dict[str, str]]:
        self.promote_due_retries()
        if not self.ready:
            return None
        item = self.ready.pop()
        self.processing.append(item)
        return item

    def ack(self, payload: Dict[str, str]) -> None:
        if payload in self.processing:
            self.processing.remove(payload)

    def requeue_back(self, payload: Dict[str, str]) -> None:
        self.ack(payload)
        self.ready.appendleft(payload)

    def push_dlq(self, payload: Dict[str, str], reason: str) -> None:
        self.ack(payload)
        self.dlq.append({**payload, "reason": reason})

    def acquire_tenant_slot(self, firm_id: str, max_concurrent: int) -> bool:
        cur = self.tenant_active.get(firm_id, 0) + 1
        if cur > max_concurrent:
            return False
        self.tenant_active[firm_id] = cur
        return True

    def release_tenant_slot(self, firm_id: str) -> None:
        self.tenant_active[firm_id] = max(0, self.tenant_active.get(firm_id, 0) - 1)

    def stats(self) -> Dict[str, Any]:
        return {
            "redis_connected": True,
            "ready_depth": len(self.ready),
            "processing_depth": len(self.processing),
            "retry_scheduled": len(self.retry_zset),
            "dlq_depth": len(self.dlq),
        }


@pytest.fixture()
def test_env(tmp_path: Path, monkeypatch):
    """Provide isolated SQLite DB, temp storage directory, and test queue for each test."""
    db_path = tmp_path / "test_practicedesk.db"
    engine = create_engine(f"sqlite:///{db_path}", connect_args={"check_same_thread": False})
    TestingSession = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)
    init_db(engine)

    storage = LocalStorageBackend(tmp_path / "storage")
    reset_storage_for_tests(storage)

    fake_queue = InMemoryTestQueue()
    monkeypatch.setattr(queue_mod, "_queue_instance", fake_queue)

    import app.database as db_mod
    import app.worker as worker_mod
    import app.routers.observability_router as obs_mod
    import app.routers.documents_router as docs_mod
    import app.retrieval.cache as cache_mod

    monkeypatch.setattr(db_mod, "engine", engine)
    monkeypatch.setattr(db_mod, "SessionLocal", TestingSession)
    monkeypatch.setattr(docs_mod, "get_queue", lambda: fake_queue)
    monkeypatch.setattr(obs_mod, "get_queue", lambda: fake_queue)
    monkeypatch.setattr(cache_mod, "get_queue", lambda: fake_queue)
    monkeypatch.setattr(worker_mod, "get_queue", lambda: fake_queue)

    app = create_app()

    def override_get_db():
        db = TestingSession()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    client = TestClient(app)

    return {
        "client": client,
        "Session": TestingSession,
        "queue": fake_queue,
        "storage": storage,
    }


def auth_headers(token: str) -> Dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def run_worker_drain(env: dict, force_promote_retries: bool = True) -> int:
    """Drain all queued jobs (and promoted retries) through the real pipeline runner."""
    from app.pipeline.classifier import CorruptDocumentError
    from app.pipeline.pipeline_runner import TransientProcessingError, process_document_job
    from app.models import Document, DocumentJob
    from datetime import datetime, timezone

    q: InMemoryTestQueue = env["queue"]
    Session = env["Session"]
    processed = 0

    while True:
        if force_promote_retries and q.retry_zset:
            for _, item in q.retry_zset:
                q.ready.appendleft(item)
            q.retry_zset.clear()

        payload = q.pop_next()
        if not payload:
            break
        processed += 1
        job_id = payload["job_id"]
        firm_id = payload["firm_id"]
        ws_id = payload["client_workspace_id"]
        db = Session()
        try:
            process_document_job(db, job_id)
            q.ack(payload)
        except CorruptDocumentError as exc:
            q.push_dlq(payload, str(exc))
        except TransientProcessingError as exc:
            job = db.query(DocumentJob).filter(DocumentJob.id == job_id).first()
            doc = db.query(Document).filter(Document.id == job.document_id).first() if job else None
            if job and job.attempt_count < job.max_retries:
                job.status = "QUEUED"
                job.stage = "UPLOADED"
                job.last_error = str(exc)
                if doc:
                    doc.status = "QUEUED"
                    doc.stage = "UPLOADED"
                db.commit()
                q.ack(payload)
                q.schedule_retry(job_id, firm_id, ws_id, 1)
            else:
                if job:
                    job.status = "FAILED"
                    job.stage = "EXTRACTION_FAILED"
                    job.finished_at = datetime.now(timezone.utc)
                if doc:
                    doc.status = "FAILED"
                    doc.stage = "EXTRACTION_FAILED"
                db.commit()
                q.push_dlq(payload, str(exc))
        finally:
            db.close()
    return processed
