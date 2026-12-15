# Phase 4 — Backup & Disaster Recovery Validation Report (Section 4.8)

> Executed against `arp_p4_postgres` (`postgres:16-alpine`) and verified by booting an isolated FastAPI container (`arp_p4_restore_api_check`) against the restored database `arp_db_p4_restored`. Raw evidence: `docs/validation/phase4/4_8_disaster_recovery.json`.

## 1. Recovery Metrics

| Metric | Measured Result |
| :--- | :--- |
| Backup command | `pg_dump -U arp_user -Fc -d arp_db_p4` |
| Backup duration | `0.300 s` |
| Backup archive size | `1,505,359 bytes` (`~1.44 MiB`) |
| Restore command | `pg_restore -U arp_user -d arp_db_p4_restored --no-owner --no-privileges` |
| Restore duration | `0.777 s` |
| Total RTO (restore + API boot & `/ready` green) | `4.108 s` |
| Observed data loss | `0` (`exact_row_parity = true`) |

## 2. Table Parity & Integrity Verification (17 Tables)

| Table | Source Rows | Restored Rows |
| :--- | :---: | :---: |
| `organizations` | 19 | 19 |
| `projects` | 22 | 22 |
| `users` | 40 | 40 |
| `traces` | 2,497 | 2,497 |
| `spans` | 4,400 | 4,400 |
| `datasets` | 14 | 14 |
| `dataset_versions` | 20 | 20 |
| `dataset_items` | 44 | 44 |
| `eval_runs` | 60 | 60 |
| `eval_results` | 238 | 238 |
| `experiments` | 9 | 9 |
| `experiment_runs` | 19 | 19 |
| `prompt_templates` | 6 | 6 |
| `prompt_versions` | 12 | 12 |
| `guardrail_decisions` | 5 | 5 |
| `alert_incidents` | 4 | 4 |
| `background_jobs` | 2,557 | 2,557 |

## 3. Functional & Security Checks on Restored Database

- **Dataset version content hashes**: `dataset_hashes_match = true`.
- **Referential integrity**: `source_orphan_spans = 0`, `restored_orphan_spans = 0`, `restored_eval_fk_orphans = 0`.
- **Restored API startup**: `restored_api_ready = true` (`REQUIRE_SCHEMA_HEAD_ON_STARTUP=true`).
- **Tenant isolation on restored DB**: Newly registered probe user cannot view any restored organization IDs and receives HTTP `403` when requesting a restored `project_id` (`tenant_isolated_on_restored = true`).

## 4. Documented Backup & Restore Procedure

```bash
# 1. Create custom-format PostgreSQL dump
docker exec arp_p4_postgres pg_dump -U arp_user -Fc -d arp_db_p4 -f /tmp/backup.dump

# 2. Provision target database cleanly (separate statements; DROP/CREATE DATABASE cannot share a -c transaction)
docker exec arp_p4_postgres psql -U arp_user -d postgres -c "DROP DATABASE IF EXISTS arp_db_p4_restored;"
docker exec arp_p4_postgres psql -U arp_user -d postgres -c "CREATE DATABASE arp_db_p4_restored;"

# 3. Restore and verify schema head + parity
docker exec arp_p4_postgres pg_restore -U arp_user -d arp_db_p4_restored --no-owner --no-privileges /tmp/backup.dump
```
