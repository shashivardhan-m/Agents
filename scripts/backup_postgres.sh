#!/usr/bin/env bash
set -euo pipefail

# Create a compressed custom-format logical backup of the active PostgreSQL database
# without printing credentials or interrupting active services.

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
OUT_DIR="${1:-$REPO_ROOT/backups}"
mkdir -p "$OUT_DIR"

PG_USER="${POSTGRES_USER:-arp_user}"
PG_DB="${POSTGRES_DB:-arp_db}"
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
BACKUP_FILE="$OUT_DIR/arp_backup_${STAMP}.dump"

docker compose exec -T postgres pg_dump \
  -U "$PG_USER" \
  -d "$PG_DB" \
  -Fc \
  --no-owner \
  --no-privileges > "$BACKUP_FILE"

if [ ! -s "$BACKUP_FILE" ]; then
  echo "Backup failed: $BACKUP_FILE is empty" >&2
  exit 1
fi

echo "Backup written: $BACKUP_FILE ($(wc -c < "$BACKUP_FILE" | tr -d ' ') bytes)"
