---
type: Architecture
title: Architecture
description: How the Django project is wired — settings selection, middleware, ASGI/Channels, static and media serving, Docker topology
tags: [architecture, settings, asgi, docker]
status: draft
stale_after: 2030-12-29
generated: { by: claude-code/glm-5.3-flash, at: 2026-11-23T19:00:00Z }
---

# Architecture

## Project module and settings

`manage.py` sets `DJANGO_SETTINGS_MODULE` to `core.settings` (`manage.py`) — the settings entry
point lives in the `core` app, not in a project-level `settings/` package. `core/settings.py`
reads the `ENVIRONMENT` environment variable (default `production`) and dispatches with a
`match` statement:

| `ENVIRONMENT` | Settings module | Use |
|---|---|---|
| `development` | `config/settings/development.py` | local dev server |
| `production` | `config/settings/production.py` | deployed instances (default) |
| `test` | `config/settings/local_test.py` | unit + UI tests (`make test`, `make cover`) |
| `docker-devt` | `config/settings/docker_devt.py` | containers started by `make up` / `make up4run` |
| `docker-test` | `config/settings/docker_test.py` | tests inside the container (`make dtest`) |

Any other value raises `ValueError` (`core/settings.py`). All variants import
`config/settings/base.py` (or `config/settings/dev_base.py`, itself importing base) via
`from ... import *`.

Facts that hold in every environment:

- `config/settings/base.py` loads `.env` with django-environ and requires `SECRET_KEY`
  (a dummy default exists in `dev_base.py` only).
- `LOCAL_APPS` (`config/settings/base.py`): `core`, `tenants`, `members`, `chat`, `galleries`,
  `classified_ads`, `cousinsmatter`, `forum`, `genealogy`, `pages`, `polls`, `troves`.
  `cousinsmatter` is the project module (settings/ASGI/urls), not a feature app.
- `AUTH_USER_MODEL = "members.Member"` (`config/settings/base.py`).
- Database is PostgreSQL only (`config/settings/base.py` `DATABASES`), with an RLS-oriented
  runtime-user switch: when `MULTI_TENANT_ENABLED` is true the app connects as
  `POSTGRES_RUNTIME_USER`, while migrations run as the table owner (see
  `scripts/entrypoint.py`).
- `MULTI_TENANT_ENABLED` (default `False`) is the product feature flag for multi-tenancy;
  `DEFAULT_TENANT_SLUG` and `SYSTEM_TENANT_SLUG` are defined next to it. See
  [/specs/multi-tenancy.md](/specs/multi-tenancy.md).

## Middleware

Order from `MIDDLEWARE` in `config/settings/base.py`. Development and docker-devt prepend
`debug_toolbar.middleware.DebugToolbarMiddleware` when `DEBUG_TOOLBAR` is enabled (default on
in `config/settings/development.py`, opt-in in `config/settings/docker_devt.py`).
`core.htmlvalidator.HtmlValidatorMiddleware` is available but NOT wired in: the
`MIDDLEWARE.append(...)` lines for it are commented out in `config/settings/local_test.py`,
`config/settings/development.py` and `config/settings/docker_devt.py`, so it appears in no
active chain:

1. `django.middleware.security.SecurityMiddleware`
2. `django.middleware.csp.ContentSecurityPolicyMiddleware` (policy built in
   `config/settings/base.py`: `SECURE_CSP` enforced, `SECURE_CSP_REPORT_ONLY` during rollout;
   a deployment adds external origins per directive with `CSP_EXTRA_<DIRECTIVE>`, e.g.
   `CSP_EXTRA_SCRIPT_SRC`)
3. `whitenoise.middleware.WhiteNoiseMiddleware`
4. sessions, locale, CORS, common, CSRF, authentication
5. `allauth.account.middleware.AccountMiddleware`
6. messages
7. `tenants.middleware.TenantMiddleware` — resolves the current family/tenant
8. `core.middleware.LoginRequiredMiddleware` — every URL requires login except
   `LOGIN_REQUIRED_IGNORE_PATHS` (`config/settings/base.py`: `/static/`, `/captcha/`,
   `/accounts/...`, `/i18n/`, `/robots.txt`, ...)
9. `XFrameOptionsMiddleware`, `FlatpageFallbackMiddleware`
10. `django_htmx.middleware.HtmxMiddleware`

## ASGI and Channels

`cousinsmatter/asgi.py` builds `application` as a `ProtocolTypeRouter`: HTTP goes to
`get_asgi_application()`, websockets to
`AuthMiddlewareStack(URLRouter(chat.routing.websocket_urlpatterns))`. `django.setup()` is
forced before importing `chat.routing` (comment in the file). `"daphne"` is first in
`INSTALLED_APPS` and `ASGI_APPLICATION = "cousinsmatter.asgi.application"`
(`config/settings/base.py`). The channel layer is
`channels_redis.core.RedisChannelLayer` pointed at `REDIS_HOST`/`REDIS_PORT`, with
`socket_timeout: None` and retry/health-check options (see the commented rationale in
`config/settings/base.py` — do not replace the dict with a plain `(host, port)` tuple).

## URL surface

`cousinsmatter/urls.py` includes each app's urls (`core/`, `members/`, `posts/` (forum),
`chat/`, `galleries/`, `polls/`, `genealogy/`, `pages-edit/`, `troves/`,
`classified-ads/`), plus `admin/`, `accounts/` (allauth), `i18n/`, `captcha/`,
flatpages under `settings.PAGES_URL_PREFIX`, and the `health/` view from
`core/views/views_general.py`. The `tenants/` include is appended only when
`settings.MULTI_TENANT_ENABLED` is true.

## Static and media

- Static files: WhiteNoise. `STORAGES["staticfiles"]` is
  `whitenoise.storage.CompressedManifestStaticFilesStorage`, collected into `STATIC_ROOT`
  (`static/`, `config/settings/base.py`). Test settings swap in plain
  `StaticFilesStorage` so tests run without `collectstatic`
  (`config/settings/local_test.py`, `config/settings/docker_test.py`). In the
  Docker stack nginx serves `/static/` directly from the mounted `./static`
  volume (gzipped), so asset requests never reach the single-threaded Daphne
  process; WhiteNoise remains the fallback for non-nginx setups.
- Protected media: `MEDIA_URL = "/protected_media/"` (`config/settings/base.py`) and
  `MEDIA_ROOT = media/`. Downloads go through the `download_protected_media` view in
  `core/views/views_general.py`, routed in `cousinsmatter/urls.py` — never link a protected
  file directly. In multi-tenant mode uploads are tenant-foldered
  (`media/<tenant slug>/…`) and the view rejects a path whose first segment is
  not the caller's tenant slug (superusers unscoped); flag off keeps the flat
  layout and login-only check.
- Public media: `PUBLIC_MEDIA_ROOT = MEDIA_ROOT / "public"` (filesystem `media/public/`),
  served at `PUBLIC_MEDIA_URL = "/public_media/"` through `download_public_media`
  (`cousinsmatter/urls.py`).
- `MEDIA_STORAGE` / `MEDIA_STORAGE_OPTIONS` replace the `default` storage alias
  (used by uploads and both download views) with any Django backend. The
  "public" subset is the `public/` prefix inside that same backend
  (`config/settings/base.py`).

## Async tasks

Django-Q2 (`django-q2` in `pyproject.toml`). `Q_CLUSTER` in `config/settings/base.py` uses
Redis and `"sync": env.bool("Q_SYNC", False)`; `config/settings/dev_base.py` flips the
default to `True` so tasks run synchronously in development and tests, and
`config/settings/local_test.py` pins it to `True` so tests never enqueue to a
real Redis. The number of qcluster worker processes is `Q_CLUSTER_WORKERS`
(default 4). `Q_CLUSTER_LOG_LEVEL` (default `ERROR`) sets the `django-q` logger level,
independently of `DJANGO_LOG_LEVEL`/`CM_LOG_LEVEL`. The `qcluster` process runs as its own
container (below).

In production, sessions use `django.contrib.sessions.backends.cached_db`: the
hot read comes from the shared Redis cache (DB 2) and writes go through to
Postgres, so a Redis restart does not log everyone out.

Transactional e-mails go through `core/mailer.py` (`send_mail_async`):
production queues them on qcluster, which retries a failed SMTP send; dev and
tests send inline. A broker outage falls back to a synchronous send so the
e-mail is not lost.

## Docker topology

`docker-compose.yml` defines five services on the `cousins_matter_network` bridge:

- `cousins-matter` — the ASGI app image (`ghcr.io/leolivier/cousins-matter`), health-checked
  by `scripts/healthcheck.py`; its loopback probe sends the `SITE_DOMAIN` Host header
  and `X-Forwarded-Proto: https` so `ALLOWED_HOSTS` and `SECURE_SSL_REDIRECT` accept it.
  Daphne runs with `-v ${DAPHNE_VERBOSITY:-0}` (`DAPHNE_VERBOSITY` in `.env`, default 0):
  no access log (the 10 s `/health/` probe stays out of the logs), WARNING/ERROR only.
- `qcluster` — same image, command `python manage.py qcluster` (emails,
  notifications, media tasks).
- `postgres` — `postgres:18.2-alpine`, data in the `cousins_matter_postgres_data`
  volume; `./backup` is mounted at `/backup` for the host-run backup command
  (see [Database Backups](/ops/backups.md)).
- `redis` — used by both Channels and Django-Q2.
- `nginx` — reverse proxy serving `static/` and `media/`, exposing port 8000.

PostgreSQL and Redis publish **no host port**: they are reachable only from the
compose network. Redis is additionally protected by `REDIS_PASSWORD` (generated
by the installer into `.env`, empty means no authentication), so publishing it
would still hand the broker and the session cache to anyone who can reach the VPS. Only nginx (port 8000)
is bound to the host; put a firewall in front of it anyway.

`scripts/entrypoint.py` initializes the app container: it takes a leadership lock in Redis,
checks `.env`/`SECRET_KEY`, then runs `migrate`, `collectstatic`, creates the superuser from
env vars, and finally execs the container command.

# See also

- [Conventions](/conventions.md) — services pattern, custom user model, feature flags
- [Development Setup](/setup-dev.md) — running the stack locally
- [Testing](/testing.md) — test commands and environments
- [Multi-Tenancy spec](/specs/multi-tenancy.md)
- User manual: [settings](https://cousinsmatter.com/en/settings/),
  [installation](https://cousinsmatter.com/en/installation/),
  [reverse proxying](https://cousinsmatter.com/en/reverse-proxying/)
