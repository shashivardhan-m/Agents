#!/usr/bin/env bash
set -euo pipefail

# Decrypt and verify an encrypted PostgreSQL backup against a disposable database without touching active production data.

if [ "$#" -lt 1 ]; then
  echo "Usage: $0 <path-to-backup.dump.enc> [disposable_db_name]" >&2
  exit 2
fi

ENC_FILE="$1"
SHA_FILE="${ENC_FILE}.sha256"
COMPOSE_FILE="${COMPOSE_FILE:-docker-compose.production.yml}"
COMPOSE_PROJECT="${COMPOSE_PROJECT:-arp_prod}"
ENV_FILE="${ENV_FILE:-.env.production}"
PG_USER="${POSTGRES_USER:-arp_prod}"
SOURCE_DB="${POSTGRES_DB:-arp_prod}"
TARGET_DB="${2:-arp_restore_verify_db}"

: "${BACKUP_ENCRYPTION_PASSPHRASE:?Set BACKUP_ENCRYPTION_PASSPHRASE to decrypt backup}"

if [ ! -f "$ENC_FILE" ]; then
  echo "Encrypted backup not found: $ENC_FILE" >&2
  exit 2
fi

if [ "$TARGET_DB" = "$SOURCE_DB" ] || [ "$TARGET_DB" = "postgres" ]; then
  echo "Refusing to overwrite protected database: $TARGET_DB" >&2
  exit 2
fi

if [ -f "$SHA_FILE" ]; then
  if command -v sha256sum >/dev/null 2>&1; then
    sha256sum -c "$SHA_FILE"
  else
    shasum -a 256 -c "$SHA_FILE"
  fi
fi

COMPOSE_ARGS=(-f "$COMPOSE_FILE" -p "$COMPOSE_PROJECT")
if [ -f "$ENV_FILE" ]; then
  COMPOSE_ARGS+=(--env-file "$ENV_FILE")
fi

DEC_DUMP="$(mktemp)"
PASS_FILE="$(mktemp)"
chmod 0600 "$DEC_DUMP" "$PASS_FILE"
printf '%s' "$BACKUP_ENCRYPTION_PASSPHRASE" > "$PASS_FILE"

cleanup() {
  rm -f "$DEC_DUMP" "$PASS_FILE"
  docker compose "${COMPOSE_ARGS[@]}" exec -T postgres psql -U "$PG_USER" -d postgres -v ON_ERROR_STOP=1 -c \
    "DROP DATABASE IF EXISTS \"$TARGET_DB\" WITH (FORCE);" >/dev/null 2>&1 || true
}
trap cleanup EXIT

START_TS="$(date +%s)"
openssl enc -d -aes-256-cbc -pbkdf2 -iter 200000 -in "$ENC_FILE" -out "$DEC_DUMP" -pass "file:$PASS_FILE"
rm -f "$PASS_FILE"

docker compose "${COMPOSE_ARGS[@]}" exec -T postgres psql -U "$PG_USER" -d postgres -v ON_ERROR_STOP=1 -c \
  "DROP DATABASE IF EXISTS \"$TARGET_DB\" WITH (FORCE);" >/dev/null
docker compose "${COMPOSE_ARGS[@]}" exec -T postgres psql -U "$PG_USER" -d postgres -v ON_ERROR_STOP=1 -c \
  "CREATE DATABASE \"$TARGET_DB\";" >/dev/null

docker compose "${COMPOSE_ARGS[@]}" exec -T postgres pg_restore \
  -U "$PG_USER" \
  -d "$TARGET_DB" \
  --no-owner \
  --no-privileges \
  --exit-on-error < "$DEC_DUMP"

echo "Verified restore into disposable DB $TARGET_DB; comparing core row counts:"
for tbl in users organizations projects api_keys traces spans datasets dataset_versions eval_runs eval_results claim_assessments experiments experiment_runs prompt_templates prompt_versions guardrail_rules alert_rules background_jobs audit_logs; do
  src_cnt=$(docker compose "${COMPOSE_ARGS[@]}" exec -T postgres psql -U "$PG_USER" -d "$SOURCE_DB" -tAc "SELECT COUNT(*) FROM \"$tbl\";")
  dst_cnt=$(docker compose "${COMPOSE_ARGS[@]}" exec -T postgres psql -U "$PG_USER" -d "$TARGET_DB" -tAc "SELECT COUNT(*) FROM \"$tbl\";")
  echo "  $tbl: source=$src_cnt restored=$dst_cnt"
  if [ "$src_cnt" != "$dst_cnt" ]; then
    echo "Row count mismatch on $tbl!" >&2
    exit 1
  fi
done

END_TS="$(date +%s)"
echo "Encrypted backup restore & integrity verification PASSED in $((END_TS - START_TS))s."
