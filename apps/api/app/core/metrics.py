"""Low-cardinality Prometheus metrics registry for Agent Reliability Platform."""

from __future__ import annotations

from prometheus_client import CollectorRegistry, Counter, Gauge, Histogram, generate_latest

METRICS_REGISTRY = CollectorRegistry(auto_describe=True)

HTTP_REQUESTS_TOTAL = Counter(
    "arp_http_requests_total",
    "Total HTTP requests processed by FastAPI",
    labelnames=("method", "route_group", "status_code"),
    registry=METRICS_REGISTRY,
)

HTTP_REQUEST_DURATION_SECONDS = Histogram(
    "arp_http_request_duration_seconds",
    "HTTP request latency in seconds",
    labelnames=("method", "route_group"),
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0),
    registry=METRICS_REGISTRY,
)

TRACES_INGESTED_TOTAL = Counter(
    "arp_traces_ingested_total",
    "Trace ingestion outcomes",
    labelnames=("outcome", "source"),
    registry=METRICS_REGISTRY,
)

SPANS_INGESTED_TOTAL = Counter(
    "arp_spans_ingested_total",
    "Total spans persisted via ingestion",
    registry=METRICS_REGISTRY,
)

RATE_LIMIT_DECISIONS_TOTAL = Counter(
    "arp_rate_limit_decisions_total",
    "Distributed rate limiter decisions",
    labelnames=("policy", "decision", "backend_state"),
    registry=METRICS_REGISTRY,
)

BACKGROUND_JOBS_BACKLOG = Gauge(
    "arp_background_jobs_backlog",
    "Current count of background jobs by status",
    labelnames=("status",),
    registry=METRICS_REGISTRY,
)

OUTBOX_PENDING_EVENTS = Gauge(
    "arp_outbox_pending_events",
    "Current count of pending transactional outbox events",
    registry=METRICS_REGISTRY,
)

OUTBOX_DISPATCH_LAG_SECONDS = Histogram(
    "arp_outbox_dispatch_lag_seconds",
    "Delay between outbox event creation and Celery dispatch",
    buckets=(0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 15.0, 60.0, 300.0),
    registry=METRICS_REGISTRY,
)

JOB_EXECUTIONS_TOTAL = Counter(
    "arp_job_executions_total",
    "Background job execution outcomes",
    labelnames=("job_type", "outcome"),
    registry=METRICS_REGISTRY,
)

JOB_EXECUTION_DURATION_SECONDS = Histogram(
    "arp_job_execution_duration_seconds",
    "Background job execution duration in seconds",
    labelnames=("job_type",),
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 15.0),
    registry=METRICS_REGISTRY,
)

JOB_RETRIES_TOTAL = Counter(
    "arp_job_retries_total",
    "Background job retry schedule count",
    labelnames=("job_type",),
    registry=METRICS_REGISTRY,
)

JOB_DEAD_LETTERED_TOTAL = Counter(
    "arp_job_dead_lettered_total",
    "Background jobs transitioned to dead_lettered",
    labelnames=("job_type", "error_code"),
    registry=METRICS_REGISTRY,
)

DEPENDENCY_UP = Gauge(
    "arp_dependency_up",
    "Dependency reachability status (1=up, 0=down)",
    labelnames=("dependency",),
    registry=METRICS_REGISTRY,
)

WORKER_LAST_HEARTBEAT_TIMESTAMP = Gauge(
    "arp_worker_last_heartbeat_timestamp",
    "Unix timestamp of latest Celery worker heartbeat",
    registry=METRICS_REGISTRY,
)

DISPATCHER_LAST_HEARTBEAT_TIMESTAMP = Gauge(
    "arp_dispatcher_last_heartbeat_timestamp",
    "Unix timestamp of latest transactional outbox dispatcher loop",
    registry=METRICS_REGISTRY,
)

NEURAL_INFERENCE_DURATION_SECONDS = Histogram(
    "arp_neural_inference_duration_seconds",
    "Batch duration of neural NLI model inference in seconds",
    labelnames=("model_id", "device"),
    buckets=(0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 15.0, 30.0),
    registry=METRICS_REGISTRY,
)

EXTERNAL_PROVIDER_ERRORS_TOTAL = Counter(
    "arp_external_provider_errors_total",
    "External LLM provider invocation errors",
    labelnames=("provider", "error_type"),
    registry=METRICS_REGISTRY,
)


def render_prometheus_metrics() -> bytes:
    """Serialize metrics in Prometheus text exposition format."""
    return generate_latest(METRICS_REGISTRY)
