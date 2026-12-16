"""Health check and tenant-safe observability metrics endpoints."""

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import func, text
from sqlalchemy.orm import Session

from app.auth import get_current_user
from app.database import get_db
from app.logging_utils import metrics
from app.models import DocumentJob, FirmMembership
from app.queue import get_queue

router = APIRouter(tags=["observability"])


@router.get("/health")
def health_check(db: Session = Depends(get_db)) -> dict:
    """Verify PostgreSQL and Redis reachability for container/load-balancer readiness."""
    db_ok = False
    try:
        db.execute(text("SELECT 1"))
        db_ok = True
    except Exception:
        db_ok = False
    queue_stats = get_queue().stats()
    status_str = "ok" if (db_ok and queue_stats.get("redis_connected")) else "degraded"
    return {
        "status": status_str,
        "database": "ok" if db_ok else "error",
        "redis": "ok" if queue_stats.get("redis_connected") else "error",
        "queue": queue_stats,
    }


@router.get("/observability/metrics")
def get_observability_metrics(
    user=Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """Return queue depths, job counts scoped to the caller's firm(s), and runtime timings."""
    firm_ids = [
        m.firm_id for m in db.query(FirmMembership).filter(FirmMembership.user_id == user.id).all()
    ]
    if not firm_ids:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="No firm membership")

    by_status = dict(
        db.query(DocumentJob.status, func.count(DocumentJob.id))
        .filter(DocumentJob.firm_id.in_(firm_ids))
        .group_by(DocumentJob.status)
        .all()
    )
    by_stage = dict(
        db.query(DocumentJob.stage, func.count(DocumentJob.id))
        .filter(DocumentJob.firm_id.in_(firm_ids))
        .group_by(DocumentJob.stage)
        .all()
    )
    return {
        "queue": get_queue().stats(),
        "firm_jobs_by_status": by_status,
        "firm_jobs_by_stage": by_stage,
        "runtime": metrics.snapshot(),
    }
