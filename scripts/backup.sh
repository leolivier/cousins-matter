#!/usr/bin/env bash
# Daily logical database backup, run on the host (cron) next to the compose stack.
#
# pg_dump/pg_restore run inside the postgres container: the client always
# matches the server major version and the application image ships no
# PostgreSQL client. Dumps land in ./backup (mounted at /backup in postgres
# for the restore drill), old ones are pruned, and the new one is uploaded
# with the aws CLI when BACKUP_S3_BUCKET is set.
#
# Environment:
#   BACKUP_KEEP_DAYS        local retention in days (default 14)
#   BACKUP_S3_BUCKET       upload when set (Cloudflare R2 or any S3 endpoint)
#   BACKUP_S3_ENDPOINT_URL endpoint for the aws CLI (e.g. R2)
#   BACKUP_S3_PREFIX       object prefix (default db-backups)
#   AWS_ACCESS_KEY_ID / AWS_SECRET_ACCESS_KEY  credentials read by the aws CLI
set -euo pipefail
umask 022 # dumps must stay readable by the container's postgres user

cd "$(dirname "$0")/.."
keep_days=${BACKUP_KEEP_DAYS:-14}
prefix=${BACKUP_S3_PREFIX:-db-backups}
name="cmm-$(date -u +%Y%m%dT%H%M%SZ).dump"
out="backup/$name"
mkdir -p backup

# POSTGRES_USER/POSTGRES_DB come from the container's own environment; the
# official image trusts local socket connections, so no password is needed.
if ! docker compose exec -T postgres sh -c \
  'pg_dump --format=custom --compress=9 --no-owner --no-privileges -U "$POSTGRES_USER" -d "$POSTGRES_DB"' > "$out"; then
  rm -f "$out"
  echo "pg_dump FAILED, no dump written" >&2
  exit 1
fi

# A dump that does not list is not restorable. Pipe it in so the container
# never needs read access to the host file.
if ! docker compose exec -T postgres pg_restore --list < "$out" > /dev/null; then
  rm -f "$out"
  echo "dump verification FAILED, removed $out" >&2
  exit 1
fi

find backup -maxdepth 1 -name 'cmm-*.dump' -mtime "+$keep_days" -delete
echo "Backup written: $out ($(du -h "$out" | cut -f1)), keeping $keep_days days"

if [ -z "${BACKUP_S3_BUCKET:-}" ]; then
  exit 0
fi
if ! command -v aws > /dev/null 2>&1; then
  echo "BACKUP_S3_BUCKET is set but the aws CLI is missing; dump stays local" >&2
  exit 1
fi

set -- s3 cp "$out" "s3://$BACKUP_S3_BUCKET/$prefix/$name"
if [ -n "${BACKUP_S3_ENDPOINT_URL:-}" ]; then
  aws --endpoint-url "$BACKUP_S3_ENDPOINT_URL" "$@"
else
  aws "$@"
fi
echo "Uploaded to s3://$BACKUP_S3_BUCKET/$prefix/$name"
