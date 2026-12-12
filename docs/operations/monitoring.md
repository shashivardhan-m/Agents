# Operational Monitoring, Health Probes & Grafana

## Health & Readiness Endpoints

- `GET /api/v1/system/health` (`/health`): Process liveness only (`{"status": "healthy"}`). Never restarts healthy workers during brief Redis or network blips.
- `GET /api/v1/system/ready` (`/ready`): Authoritative readiness check covering:
  - PostgreSQL (`SELECT 1`) -> `503 not_ready` if unreachable
  - Alembic head check (`alembic_version` == repo head) -> `503 not_ready` if behind
  - Redis ping -> `200 degraded` if Redis unreachable (matching fail-open ingestion policy)
  - Worker & Dispatcher Redis heartbeats (`arp:worker:heartbeat`, `arp:dispatcher:heartbeat`)
  - Queue backlog counts (`outbox_events` pending + `background_jobs` per status).

## Prometheus Metrics

Exposed at `/api/v1/system/metrics` (and `/metrics`). When `METRICS_TOKEN` is set (required in `docker-compose.prod.yml`), scrapes must send `Authorization: Bearer <METRICS_TOKEN>`.

All metrics strictly enforce low-cardinality labels (no trace IDs, user IDs, API keys, or prompt text):

- `arp_http_requests_total{method,route_group,status_code}`
- `arp_http_request_duration_seconds{method,route_group}`
- `arp_traces_ingested_total{outcome,source}`
- `arp_spans_ingested_total`
- `arp_rate_limit_decisions_total{policy,decision,backend_state}`
- `arp_background_jobs_backlog{status}`
- `arp_outbox_pending_events`
- `arp_outbox_dispatch_lag_seconds`
- `arp_job_executions_total{job_type,outcome}`
- `arp_job_execution_duration_seconds{job_type}`
- `arp_job_retries_total{job_type}`
- `arp_job_dead_lettered_total{job_type,error_code}`
- `arp_worker_last_heartbeat_timestamp`
- `arp_dispatcher_last_heartbeat_timestamp`
- `arp_dependency_up{dependency}`

## Optional Local Monitoring Profile

Start the core stack plus Prometheus (`127.0.0.1:9090`) and Grafana (`127.0.0.1:3001`):

```bash
GRAFANA_ADMIN_PASSWORD=your-local-strong-password docker compose --profile monitoring up -d --build
```

Provisioning files live under `infrastructure/monitoring/prometheus/` and `infrastructure/monitoring/grafana/`. Grafana sign-up is disabled (`GF_USERS_ALLOW_SIGN_UP=false`).
