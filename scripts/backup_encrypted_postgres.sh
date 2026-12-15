#!/usr/bin/env bash
set -euo pipefail

# Automated encrypted PostgreSQL backup (pg_dump -Fc -> AES-256-CBC PBKDF2 -> SHA-256 -> optional S3 upload).
# Emits sanitized webhook notification if backup or upload fails.

COMPOSE_FILE="${COMPOSE_FILE:-docker-compose.production.yml}"
COMPOSE_PROJECT="${COMPOSE_PROJECT:-arp_prod}"
ENV_FILE="${ENV_FILE:-.env.production}"
BACKUP_DIR="${BACKUP_DIR:-/var/lib/arp-data/backups}"
PG_USER="${POSTGRES_USER:-arp_prod}"
PG_DB="${POSTGRES_DB:-arp_prod}"
RETENTION_DAYS="${BACKUP_RETENTION_DAYS:-14}"

: "${BACKUP_ENCRYPTION_PASSPHRASE:?Set BACKUP_ENCRYPTION_PASSPHRASE before running backups}"

notify_failure() {
  local reason="$1"
  echo "ERROR: backup failed — $reason" >&2
  if [ -n "${OPS_ALERT_WEBHOOK_URL:-}" ]; then
    curl -fsS -X POST -H "Content-Type: application/json" \
      -d "{\"event\":\"arp.backup.failed\",\"reason\":\"${reason//\"/}\"}" \
      "$OPS_ALERT_WEBHOOK_URL" >/dev/null 2>&1 || true
  fi
}

trap 'notify_failure "unexpected failure during encrypted PostgreSQL backup"' ERR

mkdir -p "$BACKUP_DIR"
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
RAW_DUMP="$(mktemp "${BACKUP_DIR}/.arp_${STAMP}_XXXXXX.dump")"
ENC_FILE="${BACKUP_DIR}/arp_backup_${STAMP}.dump.enc"
SHA_FILE="${ENC_FILE}.sha256"

cleanup_raw() {
  rm -f "$RAW_DUMP"
}
trap 'cleanup_raw' EXIT

COMPOSE_ARGS=(-f "$COMPOSE_FILE" -p "$COMPOSE_PROJECT")
if [ -f "$ENV_FILE" ]; then
  COMPOSE_ARGS+=(--env-file "$ENV_FILE")
fi

START_TS="$(date +%s)"
docker compose "${COMPOSE_ARGS[@]}" exec -T postgres pg_dump \
  -U "$PG_USER" \
  -d "$PG_DB" \
  -Fc \
  --no-owner \
  --no-privileges > "$RAW_DUMP"

if [ ! -s "$RAW_DUMP" ]; then
  notify_failure "pg_dump produced empty file"
  exit 1
fi

PASS_FILE="$(mktemp)"
chmod 0600 "$PASS_FILE"
printf '%s' "$BACKUP_ENCRYPTION_PASSPHRASE" > "$PASS_FILE"
trap 'rm -f "$PASS_FILE" "$RAW_DUMP"' EXIT

openssl enc -aes-256-cbc -pbkdf2 -iter 200000 -salt -in "$RAW_DUMP" -out "$ENC_FILE" -pass "file:$PASS_FILE"
rm -f "$PASS_FILE" "$RAW_DUMP"
chmod 0600 "$ENC_FILE"

if command -v sha256sum >/dev/null 2>&1; then
  sha256sum "$ENC_FILE" > "$SHA_FILE"
else
  shasum -a 256 "$ENC_FILE" > "$SHA_FILE"
fi

if [ -n "${BACKUP_S3_BUCKET:-}" ]; then
  # Bucket enforces SSE-KMS default encryption and TLS-only bucket policy
  aws s3 cp "$ENC_FILE" "s3://${BACKUP_S3_BUCKET}/postgres/$(basename "$ENC_FILE")"
  aws s3 cp "$SHA_FILE" "s3://${BACKUP_S3_BUCKET}/postgres/$(basename "$SHA_FILE")"
fi

# Prune local expired dumps safely
find "$BACKUP_DIR" -maxdepth 1 -name 'arp_backup_*.dump.enc*' -mtime +"$RETENTION_DAYS" -delete || true

END_TS="$(date +%s)"
echo "Encrypted backup completed in $((END_TS - START_TS))s: $ENC_FILE ($(wc -c < "$ENC_FILE" | tr -d ' ') bytes)"
