"""Advanced observability: metrics, tracing, health checks, profiling."""

from __future__ import annotations

import asyncio
import contextlib
import contextvars
import time
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from prometheus_client import Counter, Gauge, Histogram
from sqlalchemy import text

# Correlation ID context variable
correlation_id_var: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "correlation_id", default=None
)
request_id_var: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "request_id", default=None
)


def get_correlation_id() -> str | None:
    return correlation_id_var.get()


def set_correlation_id(cid: str | None) -> None:
    correlation_id_var.set(cid)


def get_request_id() -> str | None:
    return request_id_var.get()


def set_request_id(rid: str | None) -> None:
    request_id_var.set(rid)


def generate_correlation_id() -> str:
    return f"corr-{uuid.uuid4().hex[:16]}"


def generate_request_id() -> str:
    return f"req-{uuid.uuid4().hex[:12]}"


# Prometheus metrics
HTTP_REQUESTS_TOTAL = Counter(
    "http_requests_total",
    "Total HTTP requests",
    ["method", "endpoint", "status"],
)

HTTP_REQUEST_DURATION_SECONDS = Histogram(
    "http_request_duration_seconds",
    "HTTP request duration in seconds",
    ["method", "endpoint"],
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0),
)

ACTIVE_REQUESTS = Gauge(
    "active_requests",
    "Number of active HTTP requests",
    ["method", "endpoint"],
)

DB_QUERY_DURATION_SECONDS = Histogram(
    "db_query_duration_seconds",
    "Database query duration in seconds",
    ["query_type", "table"],
    buckets=(0.001, 0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0),
)

DB_QUERIES_TOTAL = Counter(
    "db_queries_total",
    "Total database queries",
    ["query_type", "table", "status"],
)

EVAL_RUN_DURATION_SECONDS = Histogram(
    "eval_run_duration_seconds",
    "Evaluation run duration in seconds",
    ["evaluator_type", "status"],
    buckets=(0.1, 0.5, 1.0, 2.5, 5.0, 10.0, 30.0, 60.0, 120.0, 300.0),
)

EVAL_ITEMS_PROCESSED = Counter(
    "eval_items_processed_total",
    "Total evaluation items processed",
    ["evaluator_type", "status"],
)

JOB_QUEUE_DEPTH = Gauge(
    "job_queue_depth",
    "Number of jobs in queue",
    ["job_type", "status"],
)

CACHE_HITS = Counter(
    "cache_hits_total",
    "Total cache hits",
    ["cache_name"],
)

CACHE_MISSES = Counter(
    "cache_misses_total",
    "Total cache misses",
    ["cache_name"],
)

EXTERNAL_API_CALLS = Counter(
    "external_api_calls_total",
    "Total external API calls",
    ["service", "endpoint", "status"],
)

EXTERNAL_API_DURATION = Histogram(
    "external_api_duration_seconds",
    "External API call duration",
    ["service", "endpoint"],
    buckets=(0.01, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0, 30.0),
)

BUSINESS_METRICS = {
    "traces_ingested": Counter(
        "traces_ingested_total", "Total traces ingested", ["project_id", "status"]
    ),
    "spans_ingested": Counter(
        "spans_ingested_total", "Total spans ingested", ["project_id", "span_type"]
    ),
    "eval_runs_completed": Counter(
        "eval_runs_completed_total", "Completed evaluation runs", ["project_id", "status"]
    ),
    "experiments_run": Counter(
        "experiments_run_total", "Experiments executed", ["project_id", "status"]
    ),
    "alerts_fired": Counter("alerts_fired_total", "Alerts fired", ["project_id", "severity"]),
    "guardrail_blocks": Counter(
        "guardrail_blocks_total", "Guardrail blocks", ["project_id", "rule_type"]
    ),
    "dataset_imports": Counter(
        "dataset_imports_total", "Dataset imports", ["project_id", "status"]
    ),
}


def record_http_request(method: str, endpoint: str, status: int, duration: float) -> None:
    HTTP_REQUESTS_TOTAL.labels(method=method, endpoint=endpoint, status=str(status)).inc()
    HTTP_REQUEST_DURATION_SECONDS.labels(method=method, endpoint=endpoint).observe(duration)


def record_db_query(query_type: str, table: str, duration: float, success: bool) -> None:
    DB_QUERY_DURATION_SECONDS.labels(query_type=query_type, table=table).observe(duration)
    DB_QUERIES_TOTAL.labels(
        query_type=query_type, table=table, status="success" if success else "error"
    ).inc()


def record_eval_run(evaluator_type: str, duration: float, status: str, items: int = 1) -> None:
    EVAL_RUN_DURATION_SECONDS.labels(evaluator_type=evaluator_type, status=status).observe(duration)
    EVAL_ITEMS_PROCESSED.labels(evaluator_type=evaluator_type, status=status).inc(items)


def record_external_api(service: str, endpoint: str, duration: float, status: int) -> None:
    EXTERNAL_API_CALLS.labels(service=service, endpoint=endpoint, status=str(status)).inc()
    EXTERNAL_API_DURATION.labels(service=service, endpoint=endpoint).observe(duration)


def increment_business_metric(metric_name: str, labels: dict[str, str], value: float = 1) -> None:
    if metric_name in BUSINESS_METRICS:
        BUSINESS_METRICS[metric_name].labels(**labels).inc(value)


@dataclass
class HealthCheckResult:
    name: str
    status: str  # healthy, degraded, unhealthy
    message: str
    details: dict[str, Any] = field(default_factory=dict)
    timestamp: datetime = field(default_factory=lambda: datetime.now(UTC))
    duration_ms: float = 0.0


class HealthChecker:
    """Comprehensive health checks for the application."""

    def __init__(self, db_session_factory):
        self.db_session_factory = db_session_factory
        self.custom_checks: dict[str, callable] = {}

    def register_check(self, name: str, check_fn: callable) -> None:
        self.custom_checks[name] = check_fn

    async def check_database(self) -> HealthCheckResult:
        start = time.perf_counter()
        try:
            async with self.db_session_factory() as db:
                await db.execute(text("SELECT 1"))
            duration = (time.perf_counter() - start) * 1000
            return HealthCheckResult(
                name="database",
                status="healthy",
                message="Database connection successful",
                duration_ms=duration,
            )
        except Exception as e:
            duration = (time.perf_counter() - start) * 1000
            return HealthCheckResult(
                name="database",
                status="unhealthy",
                message=f"Database connection failed: {e}",
                duration_ms=duration,
            )

    async def check_redis(self) -> HealthCheckResult:
        start = time.perf_counter()
        try:
            import redis.asyncio as redis

            from app.core.config import settings

            client = redis.from_url(settings.REDIS_URL, socket_timeout=2, socket_connect_timeout=2)
            await client.ping()
            await client.close()
            duration = (time.perf_counter() - start) * 1000
            return HealthCheckResult(
                name="redis",
                status="healthy",
                message="Redis connection successful",
                duration_ms=duration,
            )
        except Exception as e:
            duration = (time.perf_counter() - start) * 1000
            return HealthCheckResult(
                name="redis",
                status="unhealthy",
                message=f"Redis connection failed: {e}",
                duration_ms=duration,
            )

    async def check_celery(self) -> HealthCheckResult:
        start = time.perf_counter()
        try:
            from app.core.celery_app import celery_app

            # Check if workers are responsive
            inspect = celery_app.control.inspect()
            stats = inspect.stats()
            if stats:
                duration = (time.perf_counter() - start) * 1000
                return HealthCheckResult(
                    name="celery",
                    status="healthy",
                    message=f"Celery workers responsive: {len(stats)} workers",
                    duration_ms=duration,
                    details={"workers": list(stats.keys())},
                )
            else:
                duration = (time.perf_counter() - start) * 1000
                return HealthCheckResult(
                    name="celery",
                    status="degraded",
                    message="No Celery workers responding",
                    duration_ms=duration,
                )
        except Exception as e:
            duration = (time.perf_counter() - start) * 1000
            return HealthCheckResult(
                name="celery",
                status="unhealthy",
                message=f"Celery check failed: {e}",
                duration_ms=duration,
            )

    async def check_disk_space(self) -> HealthCheckResult:
        start = time.perf_counter()
        try:
            import shutil

            total, used, free = shutil.disk_usage("/")
            free_pct = (free / total) * 100
            duration = (time.perf_counter() - start) * 1000

            if free_pct < 5:
                status = "unhealthy"
                message = f"Critical disk space: {free_pct:.1f}% free"
            elif free_pct < 15:
                status = "degraded"
                message = f"Low disk space: {free_pct:.1f}% free"
            else:
                status = "healthy"
                message = f"Disk space OK: {free_pct:.1f}% free"

            return HealthCheckResult(
                name="disk_space",
                status=status,
                message=message,
                duration_ms=duration,
                details={"free_bytes": free, "total_bytes": total, "free_percent": free_pct},
            )
        except Exception as e:
            duration = (time.perf_counter() - start) * 1000
            return HealthCheckResult(
                name="disk_space",
                status="unhealthy",
                message=f"Disk check failed: {e}",
                duration_ms=duration,
            )

    async def check_memory(self) -> HealthCheckResult:
        start = time.perf_counter()
        try:
            import psutil

            mem = psutil.virtual_memory()
            duration = (time.perf_counter() - start) * 1000

            if mem.percent > 90:
                status = "unhealthy"
                message = f"Critical memory usage: {mem.percent:.1f}%"
            elif mem.percent > 75:
                status = "degraded"
                message = f"High memory usage: {mem.percent:.1f}%"
            else:
                status = "healthy"
                message = f"Memory usage OK: {mem.percent:.1f}%"

            return HealthCheckResult(
                name="memory",
                status=status,
                message=message,
                duration_ms=duration,
                details={
                    "used_percent": mem.percent,
                    "available_bytes": mem.available,
                    "total_bytes": mem.total,
                },
            )
        except Exception as e:
            duration = (time.perf_counter() - start) * 1000
            return HealthCheckResult(
                name="memory",
                status="unhealthy",
                message=f"Memory check failed: {e}",
                duration_ms=duration,
            )

    async def run_all_checks(self) -> dict[str, Any]:
        """Run all health checks and return aggregated results."""
        checks = [
            self.check_database(),
            self.check_redis(),
            self.check_celery(),
            self.check_disk_space(),
            self.check_memory(),
        ]

        # Add custom checks
        for check_fn in self.custom_checks.values():
            checks.append(check_fn())

        results = await asyncio.gather(*checks, return_exceptions=True)

        health_results = []
        overall_status = "healthy"

        for result in results:
            if isinstance(result, Exception):
                health_results.append(
                    HealthCheckResult(
                        name="unknown",
                        status="unhealthy",
                        message=f"Check failed with exception: {result}",
                    )
                )
                overall_status = "unhealthy"
            elif isinstance(result, HealthCheckResult):
                health_results.append(result)
                if result.status == "unhealthy":
                    overall_status = "unhealthy"
                elif result.status == "degraded" and overall_status == "healthy":
                    overall_status = "degraded"

        return {
            "status": overall_status,
            "timestamp": datetime.now(UTC).isoformat(),
            "checks": [
                {
                    "name": r.name,
                    "status": r.status,
                    "message": r.message,
                    "duration_ms": r.duration_ms,
                    "details": r.details,
                }
                for r in health_results
            ],
        }


class StructuredLogger:
    """Structured logging with correlation IDs."""

    def __init__(self, logger_name: str):
        import structlog

        self.logger = structlog.get_logger(logger_name)

    def _base_fields(self) -> dict[str, Any]:
        fields = {}
        cid = get_correlation_id()
        if cid:
            fields["correlation_id"] = cid
        rid = get_request_id()
        if rid:
            fields["request_id"] = rid
        return fields

    def info(self, message: str, **kwargs) -> None:
        self.logger.info(message, **self._base_fields(), **kwargs)

    def warning(self, message: str, **kwargs) -> None:
        self.logger.warning(message, **self._base_fields(), **kwargs)

    def error(self, message: str, **kwargs) -> None:
        self.logger.error(message, **self._base_fields(), **kwargs)

    def debug(self, message: str, **kwargs) -> None:
        self.logger.debug(message, **self._base_fields(), **kwargs)

    def exception(self, message: str, **kwargs) -> None:
        self.logger.exception(message, **self._base_fields(), **kwargs)


@asynccontextmanager
async def trace_context(
    operation_name: str,
    attributes: dict[str, Any] | None = None,
) -> AsyncIterator[None]:
    """Context manager for tracing operations."""
    start = time.perf_counter()
    cid = get_correlation_id() or generate_correlation_id()
    token = correlation_id_var.set(cid)

    logger = StructuredLogger("trace")
    logger.info(f"Starting {operation_name}", operation=operation_name, attributes=attributes)

    try:
        yield
    except Exception as e:
        duration = (time.perf_counter() - start) * 1000
        logger.error(
            f"Failed {operation_name}", operation=operation_name, error=str(e), duration_ms=duration
        )
        raise
    else:
        duration = (time.perf_counter() - start) * 1000
        logger.info(f"Completed {operation_name}", operation=operation_name, duration_ms=duration)
    finally:
        correlation_id_var.reset(token)


# Performance profiling
class Profiler:
    """Simple performance profiler."""

    def __init__(self):
        self.spans: list[dict[str, Any]] = []
        self._current_span: dict[str, Any] | None = None

    @contextlib.contextmanager
    def span(self, name: str, attributes: dict[str, Any] | None = None):
        start = time.perf_counter()
        span = {
            "name": name,
            "start_time": datetime.now(UTC).isoformat(),
            "attributes": attributes or {},
            "parent": self._current_span["name"] if self._current_span else None,
        }
        self.spans.append(span)
        prev_span = self._current_span
        self._current_span = span
        try:
            yield span
        except Exception as e:
            span["error"] = str(e)
            span["status"] = "error"
            raise
        finally:
            span["duration_ms"] = (time.perf_counter() - start) * 1000
            span["end_time"] = datetime.now(UTC).isoformat()
            span["status"] = span.get("status", "ok")
            self._current_span = prev_span

    def get_spans(self) -> list[dict[str, Any]]:
        return self.spans

    def clear(self) -> None:
        self.spans.clear()
        self._current_span = None


profiler = Profiler()


def get_metrics_summary() -> dict[str, Any]:
    """Get summary of all metrics for debugging."""
    return {
        "timestamp": datetime.now(UTC).isoformat(),
        "correlation_id": get_correlation_id(),
        "request_id": get_request_id(),
    }
