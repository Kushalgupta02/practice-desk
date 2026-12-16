"""Tenant-isolated, index-versioned retrieval/QA cache (Redis L1 + PostgreSQL L2)."""

from datetime import datetime, timedelta, timezone
import hashlib
import json
from typing import Any, Dict, Optional, Tuple

from sqlalchemy.orm import Session

from app.config import get_settings
from app.logging_utils import get_logger, log_event, metrics
from app.models import QueryCache
from app.queue import get_queue
from app.retrieval.search import normalize_query

logger = get_logger("practicedesk.cache")


def build_cache_key(
    firm_id: str,
    workspace_id: str,
    document_id: Optional[str],
    query: str,
    index_version: int,
    kind: str = "chat",
) -> Tuple[str, str]:
    """Compute deterministic tenant-scoped and index-versioned SHA-256 cache key."""
    settings = get_settings()
    norm_q = normalize_query(query)
    doc_scope = document_id or "ALL_READY"
    payload = {
        "kind": kind,
        "firm_id": firm_id,
        "client_workspace_id": workspace_id,
        "document_scope": doc_scope,
        "normalized_query": norm_q,
        "index_version": index_version,
        "config_version": settings.retrieval_config_version,
        "llm_provider": settings.llm_provider,
    }
    raw = json.dumps(payload, sort_keys=True)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest(), norm_q


def get_cached_response(
    db: Session,
    firm_id: str,
    workspace_id: str,
    cache_key: str,
    index_version: int,
) -> Optional[Dict[str, Any]]:
    """Fetch cached response only if firm_id, workspace_id, index_version, and TTL match."""
    redis_key = f"practicedesk:qcache:{firm_id}:{workspace_id}:{cache_key}"
    try:
        r_client = get_queue().client
        cached_raw = r_client.get(redis_key)
        if cached_raw:
            payload = json.loads(cached_raw)
            if payload.get("_index_version") == index_version:
                metrics.inc("cache_hits")
                log_event(
                    logger,
                    "info",
                    "Query cache HIT (Redis L1)",
                    firm_id=firm_id,
                    workspace_id=workspace_id,
                    cache_key=cache_key[:12],
                    index_version=index_version,
                )
                return payload
    except Exception:
        pass

    now = datetime.now(timezone.utc)
    row = (
        db.query(QueryCache)
        .filter(
            QueryCache.cache_key == cache_key,
            QueryCache.firm_id == firm_id,
            QueryCache.client_workspace_id == workspace_id,
            QueryCache.index_version == index_version,
            QueryCache.expires_at > now,
        )
        .first()
    )
    if row:
        row.hit_count += 1
        db.commit()
        metrics.inc("cache_hits")
        log_event(
            logger,
            "info",
            "Query cache HIT (DB L2)",
            firm_id=firm_id,
            workspace_id=workspace_id,
            cache_key=cache_key[:12],
            index_version=index_version,
        )
        return row.response_json

    metrics.inc("cache_misses")
    return None


def set_cached_response(
    db: Session,
    firm_id: str,
    workspace_id: str,
    document_id: Optional[str],
    normalized_query: str,
    cache_key: str,
    index_version: int,
    response_payload: Dict[str, Any],
) -> None:
    """Persist response in bounded Redis + PostgreSQL query_cache."""
    settings = get_settings()
    ttl = max(10, settings.cache_ttl_seconds)
    payload_with_ver = {**response_payload, "_index_version": index_version}

    redis_key = f"practicedesk:qcache:{firm_id}:{workspace_id}:{cache_key}"
    try:
        r_client = get_queue().client
        r_client.setex(redis_key, ttl, json.dumps(payload_with_ver, default=str))
    except Exception:
        pass

    now = datetime.now(timezone.utc)
    expires_at = now + timedelta(seconds=ttl)

    # Enforce bounded DB cache entries (FIFO eviction of oldest expired/excess rows)
    total_entries = db.query(QueryCache).count()
    if total_entries >= settings.cache_max_entries:
        db.query(QueryCache).filter(QueryCache.expires_at <= now).delete(synchronize_session=False)
        remaining = db.query(QueryCache).count()
        if remaining >= settings.cache_max_entries:
            oldest = (
                db.query(QueryCache.cache_key)
                .order_by(QueryCache.created_at.asc())
                .limit(max(1, remaining - settings.cache_max_entries + 10))
                .all()
            )
            keys = [k[0] for k in oldest]
            if keys:
                db.query(QueryCache).filter(QueryCache.cache_key.in_(keys)).delete(synchronize_session=False)

    existing = db.query(QueryCache).filter(QueryCache.cache_key == cache_key).first()
    if existing:
        existing.response_json = payload_with_ver
        existing.index_version = index_version
        existing.expires_at = expires_at
    else:
        db.add(
            QueryCache(
                cache_key=cache_key,
                firm_id=firm_id,
                client_workspace_id=workspace_id,
                index_version=index_version,
                normalized_query=normalized_query,
                document_scope=document_id or "ALL_READY",
                config_version=settings.retrieval_config_version,
                response_json=payload_with_ver,
                hit_count=0,
                expires_at=expires_at,
            )
        )
    db.commit()
