# Incident Response Runbook & Platform Alerting (Phase 6 — Sections 6.5 & 6.8)

**Monitoring Config**: [`infrastructure/monitoring/prometheus/prometheus.production.yml`](infrastructure/monitoring/prometheus/prometheus.production.yml)
**Alert Rules**: [`infrastructure/monitoring/prometheus/alerts.yml`](infrastructure/monitoring/prometheus/alerts.yml) (`8` rules loaded & verified in Prometheus `v3.2.1`)
**Grafana Dashboard**: [`infrastructure/monitoring/grafana/dashboards/arp-phase6-cloud-ops.json`](infrastructure/monitoring/grafana/dashboards/arp-phase6-cloud-ops.json)

> **Separation Guarantee**: Platform infrastructure alerts (`alerts.yml`, `scope: platform_ops`) monitor host/service health separately from user-configured AI reliability alert rules managed inside the ARP web UI (`/alerts`).

---

## 1. Platform Alert Playbook

| Alert Rule | Condition | Severity | Immediate Triage Action |
|---|---|---|---|
| `ArpApiUnavailable` | `up{job="agent-reliability-api"} == 0` (`1m`) | `critical` | Check `docker compose ps` & `api` logs via SSM; restart `api` or roll back immutable image tag |
| `ArpPostgresDown` | `arp_dependency_up{dependency="postgres"} == 0` (`30s`) | `critical` | Inspect EBS `/var/lib/arp-data` disk space (`df -h`), `postgres` logs, and `max_connections` |
| `ArpRedisDown` | `arp_dependency_up{dependency="redis"} == 0` (`30s`) | `critical` | Inspect `redis` container health & `maxmemory 512mb`; verify `REDIS_PASSWORD` auth |
| `ArpElevatedHttp5xxRate` | 5xx rate `> 0.05 req/s` (`2m`) | `warning` | Inspect JSON structured `api` logs by `request_id`; check Caddy upstream errors |
| `ArpHighHttpLatencyP95` | `p95 > 1.0s` (`3m`) | `warning` | Inspect `pg_stat_activity`, DB connection wait, and Caddy/uvicorn worker saturation |
| `ArpOutboxBacklogHigh` | `arp_outbox_pending_events > 250` (`2m`) | `warning` | Check `dispatcher` heartbeat (`arp_dispatcher_last_heartbeat_timestamp`) and `worker-ops` / `worker-neural` queue lag |
| `ArpWorkerHeartbeatStale` | Heartbeat age `> 120s` (`1m`) | `critical` | Inspect `worker-ops` and `worker-neural` (`-Q neural`); check OOM kills (`dmesg -T`) |
| `ArpDeadLetterJobsPresent` | `dead_lettered > 0` (`1m`) | `warning` | Inspect `/operations/jobs`, identify `error_code` (e.g., `EVALUATOR_BACKEND_UNAVAILABLE`), fix dependency, and replay safely |

---

## 2. Credential Rotation & Emergency Revocation

- **JWT `SECRET_KEY`**: Rotate in AWS SSM Parameter Store/Secrets Manager -> run `docker compose -f docker-compose.production.yml up -d api worker-ops worker-neural dispatcher`. Active user sessions invalidate cleanly and force fresh login; revoke active sessions immediately via PostgreSQL `UPDATE user_sessions SET revoked_at = NOW(), revoked_reason = 'emergency_rotation' WHERE revoked_at IS NULL;` if compromise is suspected.
- **Project API Keys (`arp_*`)**: Revoke immediately via UI (`/api-keys`) or `DELETE /api/v1/projects/{project_id}/api-keys/{key_id}`; SHA-256 lookup blocks subsequent ingestion immediately.
- **Database / Redis / Metrics Tokens**: Update in AWS SSM Parameter Store & PostgreSQL/Redis passwords simultaneously during maintenance window, regenerate Prometheus `/tmp/prometheus_metrics_token` via container restart.
- **Logging & Redaction**: Production containers use JSON logs (`JSON_LOGS=true`), `redact_sensitive_text()` strips DSNs/Bearer/API keys, and Docker `json-file` caps local storage (`10m` x 5 files per service) while CloudWatch retains 30 days.
