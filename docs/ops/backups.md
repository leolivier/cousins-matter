---
type: Operations Guide
title: Database Backups
description: Host-scheduled pg_dump inside the postgres container, verified archive, optional R2 upload, retention, and the restore drill
tags: ["ops", "backup", "postgres", "r2"]
status: draft
stale_after: 2029-12-07
generated: { by: claude-code/deepseek-v4.1-flash, at: 2026-12-07T00:00:00Z }
---

# Database Backups

Media lives in the object store (`MEDIA_STORAGE`, Cloudflare R2 in the SaaS
deployment) and is protected by the bucket's own durability. The **database**
is the single copy that has no second home: a lost Postgres volume loses every
family, member, gallery row and subscription snapshot. This page covers the
automated dump and, most importantly, the restore drill.

## What runs

The daily dump is a **host cron job** running
`scripts/manage_cousins_matter.py backup`, not an application task. `pg_dump`
and `pg_restore` run *inside the postgres container* through
`docker compose exec`, so the client is always exactly the server's version
(`postgres:18.2-alpine` in the compose stack) and the application image ships
no PostgreSQL client. The command:

1. dumps in custom format (`--format=custom --compress=9 --no-owner
   --no-privileges`) over the container's local socket as `POSTGRES_USER` (the
   owner) into `./backup/cmm-<UTC timestamp>.dump`;
2. verifies the archive with `pg_restore --list`; the dump is piped in on
   stdin, so the container never needs read access to the host file;
3. deletes local dumps older than `BACKUP_KEEP_DAYS` (14 by default);
4. uploads the new dump with `boto3` to
   `s3://$BACKUP_S3_BUCKET/$BACKUP_S3_PREFIX/` when a bucket is configured
   (Cloudflare R2 or any S3-compatible endpoint).

Each dump gets a new timestamped name, and the file is removed when `pg_dump`
or the verification fails: a failed run never overwrites a previous dump, and
cron simply retries the next day. `./backup` is mounted at `/backup` in the
postgres service, so the restore drill reads the same files and dumps survive
a container rebuild (`backup/` is gitignored).

Because the dump runs as the owner inside the container, row-level security
(`POSTGRES_RUNTIME_USER`) does not restrict it: there is nothing to configure
for the dump role, unlike the old `BACKUP_DB_*` variables.

## Install

`manage_cousins_matter.py install` installs `boto3` for the host Python when
it is missing, so the optional S3 upload works without extra setup. The
`backup` command imports it lazily; every other command stays standard-library
only.

```bash
# once: the host directory the dumps land in
mkdir -p backup

# daily at 03:00, as a user allowed to run docker compose (docker group) or root
crontab -e
0 3 * * * /srv/cousins-matter/scripts/manage_cousins_matter.py backup >> /srv/cousins-matter/backup/backup.log 2>&1
```

The command changes to the compose project root itself; the cron line only
needs the absolute path. It keeps its log next to the dumps.

## Configuration

Each option falls back to an **environment** variable, or to the project
`.env` (the process environment wins). The command runs on the host, outside
any container.

| Option | Variable | Default | Role |
|---|---|---|---|
| `-k/--keep-days` | `BACKUP_KEEP_DAYS` | `14` | local retention in days |
| `--s3-bucket` | `BACKUP_S3_BUCKET` | `""` | empty = local only |
| `--s3-endpoint-url` | `BACKUP_S3_ENDPOINT_URL` | `""` | e.g. `https://<account>.r2.cloudflarestorage.com` |
| `--s3-prefix` | `BACKUP_S3_PREFIX` | `db-backups` | object prefix |
| — | `BACKUP_S3_ACCESS_KEY_ID` / `BACKUP_S3_SECRET_ACCESS_KEY` | `""` | provider credentials for `boto3` |

When the credential variables are unset, `boto3` falls back to its default
chain (`AWS_*` variables, `~/.aws/*`), so existing setups keep working.

## Manual run

```bash
make backup                                    # from the checkout
./scripts/manage_cousins_matter.py backup      # or directly, from anywhere
```

## Restore drill (run monthly)

A backup that has never been restored is a hope, not a backup. Do this on the
VPS, without touching the production database:

```bash
# 1. create a scratch database (the owner role is the one from POSTGRES_USER)
docker compose exec -T postgres sh -c 'createdb -O "$POSTGRES_USER" cmm_restore_test'

# 2. restore the most recent dump (it is visible at /backup inside postgres)
docker compose exec -T postgres sh -c 'pg_restore -U "$POSTGRES_USER" -d cmm_restore_test \
  --clean --if-exists --no-owner "$(ls -t /backup/cmm-*.dump | head -1)"'

# 3. sanity checks
docker compose exec -T postgres sh -c 'psql -U "$POSTGRES_USER" -d cmm_restore_test -c \
  "select (select count(*) from tenants_tenant) as tenants, (select count(*) from members_member) as members, (select count(*) from galleries_photo) as photos;"'

# 4. drop the scratch database
docker compose exec -T postgres sh -c 'dropdb -U "$POSTGRES_USER" cmm_restore_test'
```

Record the counts and the dump date somewhere (release ticket, runbook). A
monthly 2-minute drill is what turns a backup into a recoverable system.

To restore from R2 (when the VPS itself is gone), download the object first:

```bash
rclone copy r2:<bucket>/db-backups/cmm-20261127T030000Z.dump ./backup/
# or, with boto3:
python -c "import boto3; boto3.client('s3', endpoint_url='https://<account>.r2.cloudflarestorage.com').download_file('<bucket>', 'db-backups/<file>', './backup/<file>')"
```

Then follow the same `pg_restore` steps on a fresh stack. Restore into a
**new** database and point `POSTGRES_DB` at it only after the sanity checks.

## R2 side

- Enable **object versioning** (and, on R2, consider Object Lock) on the
  bucket: an application bug or a retention deletion must not be able to erase
  history immediately.
- Keep the backup prefix separate from media (`db-backups/`), and give the
  backup token write access only to that prefix when possible.
- The command prunes only local dumps. Expire remote objects with a **lifecycle
  rule** on `db-backups/`, and do not share that rule with media objects.

## Monitoring

- A backup failure is printed by the command and exits non-zero; cron mails it
  (or it lands in `backup/backup.log`). Alert on staleness independently:
  `find backup -name 'cmm-*.dump' -mtime +2` returning nothing means no
  successful dump in two days.
- The application exposes `/health` (database + Redis + the Django-Q
  heartbeat, 503 when qcluster stops); point an external uptime monitor at it.
- `SENTRY_DSN` enables error tracking in production (no personal data is
  sent). Without it, Django exceptions only reach `docker compose logs`.

## Upgrading from the in-app backup

The `backup_database` command, the django-q schedule and the `BACKUP_*`
settings are gone; the image no longer installs a PostgreSQL client. Install
the cron line above **before** deploying, and remove the old variables from
`.env` (they are now ignored). A `Daily database backup` schedule left in
django-q is deleted automatically on the next `post_migrate`.
