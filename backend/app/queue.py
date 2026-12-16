"""Redis-backed multi-tenant job queue with fair scheduling, delayed retries, and DLQ."""

import json
import time
from typing import Any, Dict, Optional

import redis

from app.config import get_settings
from app.logging_utils import get_logger, log_event

logger = get_logger("practicedesk.queue")

READY_QUEUE_KEY = "practicedesk:jobs:ready"
PROCESSING_LIST_KEY = "practicedesk:jobs:processing"
RETRY_ZSET_KEY = "practicedesk:jobs:retry"
DLQ_LIST_KEY = "practicedesk:jobs:dlq"
TENANT_ACTIVE_KEY_PREFIX = "practicedesk:tenant_active:"


class JobQueue:
    """Persistent Redis queue supporting delayed retries, DLQ, and per-firm concurrency bounds."""

    def __init__(self, redis_url: Optional[str] = None) -> None:
        settings = get_settings()
        self.redis_url = redis_url or settings.redis_url
        self.client = redis.Redis.from_url(self.redis_url, decode_responses=True)

    def ping(self) -> bool:
        try:
            return bool(self.client.ping())
        except Exception:
            return False

    def enqueue(self, job_id: str, firm_id: str, client_workspace_id: str) -> None:
        payload = json.dumps(
            {"job_id": job_id, "firm_id": firm_id, "client_workspace_id": client_workspace_id}
        )
        self.client.lpush(READY_QUEUE_KEY, payload)
        log_event(logger, "info", "Job enqueued", job_id=job_id, firm_id=firm_id, workspace_id=client_workspace_id)

    def schedule_retry(self, job_id: str, firm_id: str, client_workspace_id: str, delay_seconds: int) -> None:
        payload = json.dumps(
            {"job_id": job_id, "firm_id": firm_id, "client_workspace_id": client_workspace_id}
        )
        run_at = time.time() + max(1, delay_seconds)
        self.client.zadd(RETRY_ZSET_KEY, {payload: run_at})
        log_event(
            logger,
            "warning",
            "Scheduled bounded retry",
            job_id=job_id,
            firm_id=firm_id,
            delay_seconds=delay_seconds,
        )

    def promote_due_retries(self) -> int:
        now = time.time()
        due = self.client.zrangebyscore(RETRY_ZSET_KEY, "-inf", now)
        promoted = 0
        for item in due:
            removed = self.client.zrem(RETRY_ZSET_KEY, item)
            if removed:
                self.client.lpush(READY_QUEUE_KEY, item)
                promoted += 1
        return promoted

    def pop_next(self, timeout_seconds: int = 1) -> Optional[Dict[str, str]]:
        self.promote_due_retries()
        raw = self.client.brpoplpush(READY_QUEUE_KEY, PROCESSING_LIST_KEY, timeout=timeout_seconds)
        if not raw:
            return None
        try:
            return json.loads(raw)
        except Exception:
            self.client.lrem(PROCESSING_LIST_KEY, 1, raw)
            return None

    def ack(self, payload: Dict[str, str]) -> None:
        raw = json.dumps(payload)
        self.client.lrem(PROCESSING_LIST_KEY, 1, raw)

    def requeue_back(self, payload: Dict[str, str]) -> None:
        raw = json.dumps(payload)
        self.client.lrem(PROCESSING_LIST_KEY, 1, raw)
        self.client.lpush(READY_QUEUE_KEY, raw)

    def push_dlq(self, payload: Dict[str, str], reason: str) -> None:
        self.ack(payload)
        dlq_entry = json.dumps({**payload, "reason": reason, "failed_at": time.time()})
        self.client.lpush(DLQ_LIST_KEY, dlq_entry)

    def acquire_tenant_slot(self, firm_id: str, max_concurrent: int) -> bool:
        key = f"{TENANT_ACTIVE_KEY_PREFIX}{firm_id}"
        count = self.client.incr(key)
        self.client.expire(key, 300)
        if count > max_concurrent:
            self.client.decr(key)
            return False
        return True

    def release_tenant_slot(self, firm_id: str) -> None:
        key = f"{TENANT_ACTIVE_KEY_PREFIX}{firm_id}"
        val = self.client.decr(key)
        if val < 0:
            self.client.set(key, 0, ex=60)

    def recover_orphaned_processing(self) -> int:
        """Requeue items left in processing list if a worker died mid-flight."""
        recovered = 0
        while True:
            raw = self.client.rpoplpush(PROCESSING_LIST_KEY, READY_QUEUE_KEY)
            if not raw:
                break
            recovered += 1
        return recovered

    def stats(self) -> Dict[str, Any]:
        try:
            return {
                "redis_connected": True,
                "ready_depth": int(self.client.llen(READY_QUEUE_KEY)),
                "processing_depth": int(self.client.llen(PROCESSING_LIST_KEY)),
                "retry_scheduled": int(self.client.zcard(RETRY_ZSET_KEY)),
                "dlq_depth": int(self.client.llen(DLQ_LIST_KEY)),
            }
        except Exception as exc:
            return {
                "redis_connected": False,
                "error": str(exc),
                "ready_depth": 0,
                "processing_depth": 0,
                "retry_scheduled": 0,
                "dlq_depth": 0,
            }


_queue_instance: Optional[JobQueue] = None


def get_queue() -> JobQueue:
    global _queue_instance
    if _queue_instance is None:
        _queue_instance = JobQueue()
    return _queue_instance
