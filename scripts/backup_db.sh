#!/usr/bin/env bash
# Export the production database to a local file (read-only; changes nothing on the server).
#
#   DATABASE_URL='postgresql://user:pass@host/db?sslmode=require' scripts/backup_db.sh [out-dir]
#
# Uses a local pg_dump if it's new enough, otherwise the official postgres Docker image.
# pg_dump must be at least the server's major version: set PG_MAJOR to match (Neon default: 17).
# Restore into an EMPTY database:  pg_restore --no-owner --dbname "$TARGET_URL" <file>.dump
set -euo pipefail

: "${DATABASE_URL:?Set DATABASE_URL to the database connection string}"
OUT_DIR="${1:-backups}"
PG_MAJOR="${PG_MAJOR:-17}"
# pg_dump wants the libpq form, not SQLAlchemy's driver prefix.
URL="${DATABASE_URL/postgresql+asyncpg:\/\//postgresql://}"
mkdir -p "$OUT_DIR"
FILE="zerx-$(date -u +%Y%m%dT%H%M%SZ).dump"

if command -v pg_dump >/dev/null && [ "$(pg_dump --version | grep -oE '[0-9]+' | head -1)" -ge "$PG_MAJOR" ]; then
  pg_dump --format=custom --no-owner --no-privileges --dbname "$URL" --file "$OUT_DIR/$FILE"
else
  docker run --rm --network host -v "$(cd "$OUT_DIR" && pwd)":/out "${PG_IMAGE:-postgres:$PG_MAJOR}" \
    pg_dump --format=custom --no-owner --no-privileges --dbname "$URL" --file "/out/$FILE"
fi

echo "Backup written: $OUT_DIR/$FILE ($(du -h "$OUT_DIR/$FILE" | cut -f1))"
echo "Keep it somewhere private: it contains user emails and password hashes."
