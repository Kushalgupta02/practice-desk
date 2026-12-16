"""Structured, tenant-safe JSON logging and lightweight runtime telemetry."""

import json
import logging
import sys
import threading
import time
from collections import defaultdict
from datetime import datetime, timezone
from typing import Any, Dict, Optional

_REDACT_KEYS = {"password", "password_hash", "token", "access_token", "authorization", "secret", "api_key"}


def _sanitize_value(key: str, val: Any) -> Any:
    if any(r in key.lower() for r in _REDACT_KEYS):
        return "[REDACTED]"
    if isinstance(val, str) and len(val) > 500:
        return val[:500] + "...[truncated]"
    return val


class JsonFormatter(logging.Formatter):
    """Formats log records as single-line JSON without leaking secrets or raw document content."""

    def format(self, record: logging.LogRecord) -> str:
        payload: Dict[str, Any] = {
            "ts": datetime.now(timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
        }
        extra = getattr(record, "extra_fields", None)
        if isinstance(extra, dict):
            for k, v in extra.items():
                payload[k] = _sanitize_value(k, v)
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, default=str)


def get_logger(name: str, level: str = "INFO") -> logging.Logger:
    """Create or return a JSON-configured logger."""
    logger = logging.getLogger(name)
    if not logger.handlers:
        handler = logging.StreamHandler(sys.stdout)
        handler.setFormatter(JsonFormatter())
        logger.addHandler(handler)
        logger.propagate = False
    logger.setLevel(getattr(logging, level.upper(), logging.INFO))
    return logger


def log_event(logger: logging.Logger, level: str, message: str, **fields: Any) -> None:
    """Emit a structured log record with sanitized extra metadata."""
    log_fn = getattr(logger, level.lower(), logger.info)
    log_fn(message, extra={"extra_fields": fields})


class MetricsRegistry:
    """Thread-safe in-process counters and latency trackers exposed via /observability/metrics."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._counters: Dict[str, int] = defaultdict(int)
        self._timings_ms: Dict[str, list[float]] = defaultdict(list)

    def inc(self, metric: str, value: int = 1) -> None:
        with self._lock:
            self._counters[metric] += value

    def observe_ms(self, metric: str, elapsed_ms: float) -> None:
        with self._lock:
            bucket = self._timings_ms[metric]
            bucket.append(round(elapsed_ms, 2))
            if len(bucket) > 200:
                del bucket[: len(bucket) - 200]

    def snapshot(self) -> Dict[str, Any]:
        with self._lock:
            timings = {}
            for name, vals in self._timings_ms.items():
                if not vals:
                    continue
                s = sorted(vals)
                p95_idx = min(len(s) - 1, int(0.95 * len(s)))
                timings[name] = {
                    "count": len(vals),
                    "avg_ms": round(sum(vals) / len(vals), 2),
                    "p95_ms": s[p95_idx],
                    "max_ms": s[-1],
                }
            return {
                "counters": dict(self._counters),
                "timings": timings,
                "captured_at": datetime.now(timezone.utc).isoformat(),
            }


metrics = MetricsRegistry()


class Timer:
    """Simple context manager for recording stage latencies."""

    def __init__(self, metric_name: Optional[str] = None) -> None:
        self.metric_name = metric_name
        self.start = 0.0
        self.elapsed_ms = 0.0

    def __enter__(self) -> "Timer":
        self.start = time.perf_counter()
        return self

    def __exit__(self, *args: Any) -> None:
        self.elapsed_ms = (time.perf_counter() - self.start) * 1000.0
        if self.metric_name:
            metrics.observe_ms(self.metric_name, self.elapsed_ms)
