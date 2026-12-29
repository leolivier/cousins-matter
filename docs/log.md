# Log

## 2026-12-29

- Container logs are quiet by default: the `django-q` logger uses `Q_CLUSTER["log_level"] = Q_CLUSTER_LOG_LEVEL` (default `ERROR`, previously INFO) and Daphne runs with `-v ${DAPHNE_VERBOSITY:-0}` so the 10 s `/health/` loopback probe no longer writes an access-log line; both levels are `.env` settings, changeable without rebuilding the image. See [Architecture](/architecture.md).
- `export_tenant_snapshot` now runs its row export inside `tenant_context(source_tenant)`: the raw `COPY` queries bypassed the ORM and returned empty strict-RLS tables (galleries and photos, troves, …) when the command ran through the runtime database role, while permissive `members_member` rows still exported. See [Tenants](/apps/tenants.md).

## 2026-12-28

- Nested `tenant_context()` blocks (such as the `pages` template tags rendered from `core/base.html` before the page content) now snapshot and restore the PostgreSQL RLS session state instead of calling `reset_rls()` on exit. Under the runtime role this previously cleared `app.current_tenant_id`/`app.bypass` mid-request, making gallery photo grids and other strict-table queries return no rows after the navbar/footer rendered (gallery titles and counts still showed because the view fetched them before rendering). See [Tenants](/apps/tenants.md).

## 2026-12-27

- Media path fields (`Member.avatar`, `Photo.thumbnail`, `AdPhoto.image`/`thumbnail`, `Trove.picture`/`thumbnail`/`file`) now accept 1000 characters (previously Django's default 100): the tenant slug prefix added in multi-tenant mode could overflow `varchar(100)` on upload and during `tenant-reset` imports (e.g. `galleries_photo.thumbnail`).
- `export_tenant_snapshot` now exports the source rows with their real primary and foreign keys (read-only `COPY`, no renumbering and no id gap), so re-exporting a tenant is stable and does not need the database owner. Importers reserve fresh ids against their target instead. See [Tenants](/apps/tenants.md).
- Added `manage.py export_tenant_snapshot` (`tenants/snapshot.py`): exports any tenant's rows and media as a portable `.tar.gz` snapshot (`manifest.json`, `data/<table>.csv`, `media/...`) with primary/foreign keys renumbered above other tenants' retained ids, so the archive can be reloaded beside existing tenants. Works on mono-tenant installs (tenant `default`, unprefixed media) and multi-tenant installs; `_media_files`/`_walk` moved to `tenants/snapshot.py` and are shared with the admin XLSX export. See [Tenants](/apps/tenants.md).

## 2026-12-25

- Signup and email verification now run through `django-allauth` (mandatory email verification, allauth `SignupView`/`LoginView`); the custom `django-verify-email` stack (`verify_email` dependency, `core/verify_email_app.py`, `/verification/` URLs and templates) is removed. Invitations remain custom (`RegistrationLinkManager`) and gate allauth's signup through `CustomAccountAdapter.is_open_for_signup`; `/accounts/signup/` without a session invitation is closed (fixes the open-signup bypass). `Member.is_active` stays the activation flag, synced with `EmailAddress` via `members/account.py` and the `email_confirmed` signal; migration `members.0023` backfills verified addresses for existing active members. Email changes move to allauth's `/accounts/email/` page (`ACCOUNT_CHANGE_EMAIL=True`). See [Members](/apps/members.md), [Core](/apps/core.md), [Member Invitation](/flows/member-invitation.md), [OAuth Login](/flows/oauth-login.md).

## 2026-12-19

- Throughput pass 1: nginx serves `/static/` straight from the mounted `./static` volume (gzipped) instead of routing every asset through WhiteNoise/Daphne; production sessions move to `cached_db` (Redis read, Postgres write-through); `Q_CLUSTER_WORKERS` (default 4) sizes the qcluster workers; the login-trace geolocation lookup runs as a qcluster task (`update_login_trace_geolocation`) with a shared 24h cache and can be disabled with `LOGIN_HISTORY_GEOLOCATION_ENABLED=False`; the GitHub latest-release lookup is cached (1h / 5 min on error) with a 5s timeout. See [Architecture](/architecture.md), [Members](/apps/members.md), [Core](/apps/core.md).
- Added `seed_loadtest_data` (generator in `core/loadtest_data.py`) to build a realistic load-test tenant from scratch in the production image: members/families/addresses/avatars, galleries with Pillow-generated photos, forum threads/replies/comments, public and private chat rooms with messages, polls with votes, classified ads, troves, login traces and notification events, all deterministic from `--seed` and scalable by options. It rejects reserved slugs and existing tenants unless `--reset`, writes load-test credentials to an optional CSV, and upgrades the tenant to the highest `saas.Plan` level when the SaaS app is installed. See [Core](/apps/core.md#management-commands) and [Management Commands](/modules/management-commands.md).

## 2026-12-17

- The platform privacy policy is linked from the site footer and from the About menu of the navbar, both through the new `{% privacy_policy_url %}` template tag (the active language's `PRIVACY_URL`). Removing the per-family `/about/privacy-policy/` page in #630 had left the site with no privacy link outside the signup consent checkbox. See [Core](/apps/core.md).
- Media can now go through an optional Cloudflare Worker in front of the media store (`MEDIA_CDN_URL`, `MEDIA_CDN_SECRET`, `MEDIA_CDN_TTL`). `_direct_media_url()` returns a short-lived HMAC-signed Worker URL (`core/media_cdn.py`) that carries the storage's own presigned URL; the Worker (`scripts/cloudflare/media-worker/`) verifies the token, fetches that URL and caches the bytes at the edge by path, so every browser and every user share one copy. It works for any S3-compatible store (R2, AWS S3, MinIO, …). The CDN origin joins the CSP and replaces the bucket as the preconnect target. Without those variables the presigned redirect is unchanged.

## 2026-12-14

- First load of protected media on a remote backend (S3, R2, …) no longer pays an `exists()` HEAD per file: a missing key is answered by the bucket, and only the authorization stays in the view. Grids and member lists mark thumbnails `loading="lazy" decoding="async"`, and templates emit `<link rel="preconnect">` to the storage origin (`settings.MEDIA_ORIGIN`, also allowed in CSP `connect-src`).
- Member creation no longer 500s with `duplicate key value violates unique constraint "verify_email_linkcounter_requester_id_key"`. django-verify-email's `increase_count` receiver created the `LinkCounter` row unconditionally; a leftover row from a deleted member whose id the sequence reused made that `create()` fail. `core/verify_email_app.py` now provides the `verify_email` AppConfig in production: it replaces the receiver with an idempotent `update_or_create`. See [Core](/apps/core.md).
- Opening a verification link for an already-active account no longer 500s. django-verify-email raises `UserAlreadyActive`, which its view does not catch; `verify_email_link` (mounted before the package URLs) catches it and shows the verification-success page. See [Members](/apps/members.md).

## 2026-12-09

- Removed the obsolete `migrate-v1-v2` subcommand of `scripts/manage_cousins_matter.py`, its V1 directory/permission checks, the sqlite3-to-Postgres pgloader path, and the matching test (`scripts/tests/test_migrate_v1_v2.sh`, `check_after_migration.py`, `resources/cm-v1-tests.zip`). `install`, `upgrade`, `rotate-secrets` and `backup` remain.
- `scripts/manage_cousins_matter.py upgrade` refreshes the files shipped by a release (`docker-compose.yml`, `env.example`, the nginx config and the script itself) before running `docker compose pull` and `docker compose up -d` (restarting nginx when its config changed). `install` and `upgrade` record each file's checksum in `.cousins-matter-manifest.json`; a pristine file is overwritten, a locally edited one is kept, and a conflict (edited locally and changed by the release) leaves the release version as `<file>.new` with instructions. `--dry-run` reports only, `--force` overwrites local edits. `.env` is never touched; missing keys from `env.example` are listed. See [Management Commands](/modules/management-commands.md).

## 2026-12-08

- RLS scoping for writes that run without a request tenant. `Member.save()` now scopes the PostgreSQL session to the member's own tenant when no tenant is active, covering login's `last_login` (Django, allauth and admin), password reset (Django and allauth), `verify_email` activation, allauth signup/social and `createsuperuser`; a tenant-scoped request keeps the session `TenantMiddleware` set. The CSV import worker activates `ImportContext.tenant_id` (imported members no longer fall back to the default tenant), the chat consumer holds `tenant_context` around its message create/update writes, and `delete_tenant` plus `migrate_media_to_tenant_dirs` scope their deletes/updates. Previously these failed closed at the DB — and `QuerySet.update()`/`delete()` affected zero rows silently.
- The privacy policy is now platform-level only: the consent checkbox links to `PRIVACY_URL` (env, default `https://cousinsmatter.com/{lang}/legal/privacy/`), families cannot override it, and the per-family `/about/privacy-policy/` pages were removed from the predefined pages and deleted (`pages.0005_delete_tenant_privacy_pages`). See [Core](/apps/core.md) and [Pages](/apps/pages.md).

## 2026-12-06

- The user manual moved to the separate cmm-site repository (Astro/Starlight, served at <https://cousinsmatter.com>). `user-manual/` is removed from this repository; `user_manual_url` and the page editor now link to the cmm-site pages, and the ReadTheDocs configuration is gone. The only manual is the cmm-site documentation, e.g. <https://cousinsmatter.com/en/installation>.
## 2026-12-07

- The `backup` command now uploads with `boto3` (the same S3 library as the application's media storage, `django-storages[s3]`) instead of the `aws` CLI. `install` installs `boto3` for the host Python when it is missing; `backup` imports it lazily and every other command stays standard-library only. S3-compatible endpoints are unchanged; credentials come from `BACKUP_S3_ACCESS_KEY_ID` / `BACKUP_S3_SECRET_ACCESS_KEY` (falling back to boto3's default chain), and `backup` reads its options from the project `.env` without overriding the process environment. See [Database Backups](/ops/backups.md).

## 2026-12-03

- The host database backup is now the `backup` subcommand of `scripts/manage_cousins_matter.py` (`make backup` still works); `scripts/backup.sh` is removed. Behaviour is unchanged: `pg_dump`/`pg_restore` inside the `postgres` container, verified archive, local pruning, optional `aws` upload, settings from `BACKUP_*` environment variables (now also exposed as CLI options). Existing cron lines must point at the new command; see [Database Backups](/ops/backups.md).

## 2026-11-29

- The database backup moved out of the application: `scripts/backup.sh` (host cron, also `make backup`) runs `pg_dump`/`pg_restore` inside the `postgres` container over `docker compose exec`, so the client always matches the server and the app image no longer installs `postgresql-client-18`. `core.backup`, the `backup_database` command, the django-q schedule and the `BACKUP_*` settings are removed; an old `Daily database backup` schedule row is deleted on the next `post_migrate`. Remote pruning is now an R2 lifecycle rule; see [Database Backups](/ops/backups.md).

## 2026-11-28

- The daily database backup now runs as a django-q `Schedule` on the existing qcluster workers instead of a dedicated always-on container. `core.backup.enqueue_backup` queues the dump with a one-hour per-task timeout, and the run hour comes from `BACKUP_SCHEDULE_HOUR` (0-23, `TIME_ZONE`, default 3).

## 2026-11-27

- Media downloads on a remote backend (S3, Cloudflare R2, MinIO) now answer a `302` to the signed object URL instead of streaming through Django, so bytes and egress never transit the application server; filesystem deployments keep streaming. The redirect carries a shorter `private` max-age than the signed URL lifetime, and an `exists()` HEAD keeps a missing object from reaching the bucket's XML 404.

- Added `manage.py backup_database` and a dedicated compose `backup` service (replaced on 2026-11-28 by a daily qcluster schedule): daily `pg_dump` in custom format, `pg_restore --list` verification, optional R2 upload, local/remote age-based pruning. The image now ships `postgresql-client-18`; the restore drill is documented in `ops/backups.md`.

- PostgreSQL and Redis no longer publish a host port in `docker-compose.yml`; they are reachable only on the compose network. Redis has no password, so the published port was an unauthenticated broker/cache on the VPS.

- Transactional e-mails now go through `core/mailer.py` (`send_mail_async` / `send_multi_alternatives_async`): invitations, registration requests, follower notifications and classified-ad messages are queued on qcluster instead of blocking the request on SMTP. A broker outage falls back to a synchronous send. Tests pin `Q_CLUSTER["sync"] = True` so they never enqueue to a real Redis.

- Optional Sentry error tracking in production (`SENTRY_DSN`, no personal data); disabled when unset.

## 2026-09-05

- Root fiches: architecture, conventions, setup-dev, testing.
- App fiches (11): members, core, tenants, galleries, forum, chat, polls, classified-ads, pages, troves, genealogy.
- Module fiches (6): followers, notifications, protected-media, feature-flags, themes, management-commands.
- Flow fiches (4): member-invitation, gedcom-import-export, gallery-bulk-import, oauth-login.
- Spec fiches (3): multi-tenancy, oauth-authentication, media-storage.
- Plan fiches: plan/roadmap, plan/debt.
- Added index.md (this bundle's directory) and log.md, documented the maintenance rule in `CLAUDE.md`, and fixed six dead anchors pointing into `apps/core.md`.

## 2026-09-04

- Created the OKF bundle: root fiches (architecture, conventions, setup-dev, testing), 11 app fiches, 6 module fiches, 4 flow fiches, 3 feature specs, plan/roadmap + plan/debt, and the `manage.py check_okf` conformance check wired into `make check`.
- All fiches `status: draft`, `stale_after: 2027-03-04` (plan/ fiches: 2026-12-04).
