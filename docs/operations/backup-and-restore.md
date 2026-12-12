# Backup, Restore & Data Retention

## Documented Retention Defaults

Configured globally via `Settings` and customizable per project (`PATCH /api/v1/projects/{project_id}/operations/retention`):

- `TRACE_RETENTION_DAYS`: `90` days default (min `1`)
- `AUDIT_LOG_RETENTION_DAYS`: `365` days default (min `30`)
- Expired `user_sessions`: purged `30` days after `expires_at`

Cleanup executes in bounded batches (`batch_limit=200`) via scheduled task `app.workers.tasks.run_retention_maintenance`. Active or recent data is never removed.

## Reproducible Local Backup

Create a custom-format compressed dump without printing credentials or stopping running services:

```bash
bash scripts/backup_postgres.sh ./backups
```

This writes `./backups/arp_backup_<timestamp>.dump` via `docker compose exec -T postgres pg_dump -Fc --no-owner --no-privileges`. Backup dumps and `backups/` are excluded from clean source archives created by `scripts/create_archive.sh`.

## Disposable-Database Restore Verification

Test dump integrity safely into a separate disposable database (`arp_restore_verify_db`) without overwriting `arp_db`:

```bash
bash scripts/restore_postgres.sh ./backups/arp_backup_<timestamp>.dump arp_restore_verify_db
```

The verification script:
1. Refuses to target `arp_db` or `postgres`.
2. Creates a clean disposable database (`arp_restore_verify_db`).
3. Restores the dump using `pg_restore --exit-on-error --no-owner --no-privileges`.
4. Compares exact row counts across `organizations`, `projects`, `traces`, `spans`, `background_jobs`, and `audit_logs`.
5. Drops the disposable database cleanly on exit via an `EXIT` trap.

## Production Recovery Runbook (Full Replace)

```bash
docker compose stop api dispatcher worker beat
docker compose exec -T postgres pg_restore -U "${POSTGRES_USER:-arp_user}" -d "${POSTGRES_DB:-arp_db}" --clean --if-exists < arp_backup_file.dump
docker compose run --rm migrate
docker compose up -d api dispatcher worker beat
curl -fsS http://127.0.0.1:8000/api/v1/system/ready
```

## Known Operational Limitations (Phase 1D)

- Audit logs are append-only by convention and route restriction (no modification/deletion APIs exposed), but are not cryptographically hash-chained or WORM-immutable at the database engine level.
- Single-region Docker Compose storage; off-host encrypted backup shipping is the operator's responsibility.
