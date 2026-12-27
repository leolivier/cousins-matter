---
type: Module Reference
title: Management Commands
description: Inventory of the project's manage.py commands (check_okf, generate_test_data, import_test_data, seed_loadtest_data, delete_tenant, migrate_media_to_tenant_dirs, export_tenant_snapshot) and the scripts/manage_cousins_matter.py operations
tags: ["module", "management-commands"]
status: draft
stale_after: 2032-12-27
generated: { by: claude-code/deepseek-v4.1-flash, at: 2026-11-29T00:00:00Z }
---

# Management Commands

Only six `manage.py` commands are project code; everything else comes from
Django or dependencies. Remember to export the settings environment first
(`ENVIRONMENT=test SECRET_KEY=x POSTGRES_PASSWORD=x ./manage.py ...` locally
— see [Setup](/setup-dev.md#choosing-environment)).

## Project commands

| Command | Location | Purpose |
| --- | --- | --- |
| `check_okf [bundle]` | core/management/commands/check_okf.py | Check OKF v0.2 conformance of the docs bundle (frontmatter `type` + `stale_after` date); prints `ERROR`/`STALE` lines, exit 1 on errors. Wired as `make check-docs` (`ENVIRONMENT="test" ./manage.py check_okf docs`). |
| `generate_test_data [--app A] [--count N]` | core/management/commands/generate_test_data.py | Import `<app>/tests/factories.py` for every (or one) app, instantiate N objects per factory and dump fixtures into the app's `tests/resources/` folder. |
| `import_test_data [--app A]` | core/management/commands/import_test_data.py | `loaddata` each app's `tests/resources/fixtures.json` (apps visited in a fixed order because of FKs) to seed a dev/test database. |
| `seed_loadtest_data [--tenant SLUG]` | core/management/commands/seed_loadtest_data.py | Seed a dedicated load-test tenant with realistic content: members (active, common password exported to `--users-file`), families/addresses/avatars, galleries with generated JPEG photos, forum threads, public/private chat rooms, polls with votes, classified ads, troves, login traces and notifications. Options scale each volume (`--members`, `--galleries`, `--photos-per-gallery`, `--threads`, `--chat-rooms`, `--messages-per-room`, `--polls`, `--ads`, `--troves`, `--logins`, `--notifications`, `--seed`); refuses reserved or existing slugs unless `--reset`. Upgrades the tenant to the highest `saas.Plan` level when the optional `saas` app is installed. Production-image safe (Django + Pillow only). |
| `delete_tenant <slug> [--yes]` | tenants/management/commands/delete_tenant.py | Hard-delete a tenant and all its data; refuses the system and currently-active tenants, and asks for confirmation unless `--yes`. |
| `migrate_media_to_tenant_dirs [--dry-run]` | tenants/management/commands/migrate_media_to_tenant_dirs.py | Move every protected media file under its `<tenant slug>/` folder and rewrite the DB file names (galleries, avatars + mini avatars, ad photos, troves). Idempotent, `--dry-run` only reports; no-op when `MULTI_TENANT_ENABLED` is off. Run it before rolling containers that enforce the tenant media ACL. |
| `export_tenant_snapshot --tenant S --out F [--media M]` | tenants/management/commands/export_tenant_snapshot.py | Export any tenant's rows and storage media as a portable `.tar.gz` snapshot (`manifest.json`, `data/<table>.csv`, `media/...`), with primary/foreign keys renumbered above other tenants' ids inside a rolled-back transaction so the archive can be reloaded beside existing tenants. Reads the tenant's storage prefix (unprefixed in mono-tenant mode) and logo; `--media` takes an external tarball instead. Needs the database owner (`session_replication_role`). |

Commands provided by dependencies that matter operationally: `qcluster`,
`qmonitor`, `qinfo` (django-q2 — the cluster that runs notifications), and
`captcha_clean` / `captcha_create_pool` (django-simple-captcha).

## scripts/manage_cousins_matter.py (host CLI, not manage.py)

Run inside the container/directory of a deployment; four subcommands:

- `upgrade` — refreshes the files shipped by a release (`docker-compose.yml`,
  `env.example`, the nginx config, `scripts/healthcheck.py`,
  `scripts/cloudflare/media-worker/` and this script)
  without clobbering local
  edits, then runs `docker compose pull` and `docker compose up -d` (and
  restarts nginx when its bind-mounted config changed). `install`
  and `upgrade` record the checksum of each file they leave in place in
  `.cousins-matter-manifest.json`: a file still matching that checksum is
  overwritten, a locally edited one is kept, and when the release changed it
  too the release version is written next to it as `<file>.new` for the
  operator to merge. A file added by a new release (not yet in the manifest)
  is installed; a file the operator deleted stays deleted (`<file>.new`).
  Without a manifest (an install predating it) every
  differing file is treated as locally edited; `--force` overwrites them and
  `--dry-run` only reports. `.env` is never touched; the command lists keys
  that `env.example` declares but `.env` lacks. Pass `-r` when the image is
  pinned with `COUSINS_MATTER_IMAGE`, so the files match the running release.
- `install` — pre-flight checks (containers down, empty target directory),
  downloads a few files from GitHub, generates/rotates `SECRET_KEY` and the
  Postgres password if missing, creates directories with the right
  permissions, then opens an editor on `.env` after a countdown.
- `rotate-secrets` — rotates `SECRET_KEY` and appends the old one to
  `PREVIOUS_SECRET_KEYS` in `.env`.
- `backup` — dumps, verifies and prunes the database, and uploads it when an
  S3 bucket is configured; see [Database Backups](/ops/backups.md).

`scripts/entrypoint.py` is the container init (atomic first-run lock, wait
for DB, `migrate`, `collectstatic`, `check --deploy`, superuser creation
from env vars) — [Setup](/setup-dev.md#container-entrypoint) and
[Architecture](/architecture.md#docker-topology).

# See also

- [Core](/apps/core.md#management-commands) — the two test-data commands in
  their app context.
- [Testing](/testing.md) — how `generate_test_data`/`import_test_data` feed
  tests.
- User manual: <https://cousinsmatter.com/en/other-management-operations/>.
