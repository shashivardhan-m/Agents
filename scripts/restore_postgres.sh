#!/usr/bin/env bash
set -euo pipefail

# Verify restoring a PostgreSQL custom-format dump into a separate disposable
# database (never overwriting the active arp_db) and validate row counts across
# core tables.

if [ "$#" -lt 1 ]; then
  echo "Usage: $0 <path-to-backup.dump> [disposable_db_name]" >&2
  exit 2
fi

BACKUP_FILE="$1"
if [ ! -f "$BACKUP_FILE" ]; then
  echo "Backup file not found: $BACKUP_FILE" >&2
  exit 2
fi

PG_USER="${POSTGRES_USER:-arp_user}"
SOURCE_DB="${POSTGRES_DB:-arp_db}"
TARGET_DB="${2:-arp_restore_verify_db}"

if [ "$TARGET_DB" = "$SOURCE_DB" ] || [ "$TARGET_DB" = "postgres" ]; then
  echo "Refusing to overwrite protected database: $TARGET_DB" >&2
  exit 2
fi

cleanup() {
  docker compose exec -T postgres psql -U "$PG_USER" -d postgres -v ON_ERROR_STOP=1 -c \
    "DROP DATABASE IF EXISTS \"$TARGET_DB\" WITH (FORCE);" >/dev/null 2>&1 || true
}
trap cleanup EXIT

docker compose exec -T postgres psql -U "$PG_USER" -d postgres -v ON_ERROR_STOP=1 -c \
  "DROP DATABASE IF EXISTS \"$TARGET_DB\" WITH (FORCE);" >/dev/null
docker compose exec -T postgres psql -U "$PG_USER" -d postgres -v ON_ERROR_STOP=1 -c \
  "CREATE DATABASE \"$TARGET_DB\";" >/dev/null

docker compose exec -T postgres pg_restore \
  -U "$PG_USER" \
  -d "$TARGET_DB" \
  --no-owner \
  --no-privileges \
  --exit-on-error < "$BACKUP_FILE"

echo "Restored backup into disposable database $TARGET_DB. Comparing core table row counts:"
for tbl in organizations projects traces spans background_jobs audit_logs; do
  src_cnt=$(docker compose exec -T postgres psql -U "$PG_USER" -d "$SOURCE_DB" -tAc "SELECT COUNT(*) FROM \"$tbl\";")
  dst_cnt=$(docker compose exec -T postgres psql -U "$PG_USER" -d "$TARGET_DB" -tAc "SELECT COUNT(*) FROM \"$tbl\";")
  echo "  $tbl: source=$src_cnt restored=$dst_cnt"
  if [ "$src_cnt" != "$dst_cnt" ]; then
    echo "Row count mismatch on $tbl!" >&2
    exit 1
  fi
done

echo "Backup & restore verification PASSED against disposable database $TARGET_DB."
