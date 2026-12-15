# Disaster Recovery Runbook & Verification (Phase 6 — Section 6.9)

**Automated Backup Script**: [`scripts/backup_encrypted_postgres.sh`](scripts/backup_encrypted_postgres.sh)
**Disposable Verification Restore Script**: [`scripts/restore_encrypted_postgres.sh`](scripts/restore_encrypted_postgres.sh)
**Verified Runtime Evidence**: [`docs/validation/phase6/6_x_local_prod_validation.json`](docs/validation/phase6/6_x_local_prod_validation.json)

---

## 1. Recovery Objectives

| Objective | Policy / Target | Measured Local Prod Runtime Result | Cloud Staging Schedule Status |
|---|---|---|---|
| **RPO (Recovery Point Objective)** | Automated daily (or pre-upgrade) encrypted dump off-instance to S3 `AES256` bucket (`retention=35d` S3 lifecycle) | `0` lost records on tested checkpoint | Awaiting EC2 cron activation upon cloud provisioning |
| **RTO (Recovery Time Objective)** | `< 15 min` for single-region EC2 replacement + restore | **`4.59 s`** (`backup=0.301 s`, `94,960` bytes AES-256-CBC PBKDF2 dump) across 19 core tables with `0` row mismatch | Measured locally on `arp_p6_prod`; large-DB cloud RTO to be measured post-staging |

---

## 2. Measured End-to-End Encrypted Backup & Restore Verification

Executed against the live isolated [`docker-compose.production.yml`](docker-compose.production.yml) stack (`arp_p6_prod`) via `scripts/phase6_local_prod_verify.py`:
- **Encryption**: OpenSSL AES-256-CBC with PBKDF2 (`-iter 200000 -salt`) verified (`Salted__` header, unencrypted `RAW_DUMP` shredded via trap).
- **Checksum**: SHA-256 verification passed (`arp_backup_*.dump.enc: OK`).
- **Restore**: Restored cleanly into disposable `arp_restore_verify_db` without touching source database `arp_prod`, matching 19 tables (`users=1`, `organizations=1`, `projects=1`, `api_keys=1`, `traces=1`, `spans=1`, `datasets=1`, `dataset_versions=1`, `eval_runs=1`, `eval_results=1`, `claim_assessments=1`, `experiments=1`, `background_jobs=2`, `audit_logs=9`, etc., zero mismatches).

---

## 3. Operational Recovery & Schema Migration Rollback Limits

1. **Automated Pre-Deploy Backup**: Always execute `BACKUP_ENCRYPTION_PASSPHRASE=... BACKUP_S3_BUCKET=... ./scripts/backup_encrypted_postgres.sh` before running schema migrations.
2. **Application-Only Rollback**: Use `.github/workflows/deploy-staging.yml` (`action=rollback`, `target_tag=sha-<prior>`). **Warning**: if a forward deployment altered or dropped columns (`alembic upgrade`), reverting container code alone can fail against incompatible schema changes — restore from the pre-deploy encrypted `.dump.enc` into a clean target database instead of running unverified down-migrations in production.
3. **Failure Alerting**: `backup_encrypted_postgres.sh` invokes `OPS_ALERT_WEBHOOK_URL` on any empty dump, OpenSSL error, checksum error, or S3 upload error.
