---
type: App Reference
title: Core
description: Site-wide plumbing — NotificationEvent, contact form, site stats, protected media, followers batching, feature flags, context processors, management commands
tags: ["app", "core"]
status: draft
stale_after: 2033-12-25
generated: { by: claude-code/deepseek-v4.1-flash, at: 2026-12-27T12:00:00Z }
---

# Core

`core` is the grab-bag app for cross-app plumbing: the settings entry point,
the home/about/contact pages, health checks, protected media downloads, the
generic follow/notification machinery, feature flags, template helpers and the
test-data management commands. It has a single domain model,
`NotificationEvent`; everything else is views, services and templatetags.

## Model: NotificationEvent

`NotificationEvent` (core/models.py) is one pending notification for one
member: generic FKs to the *followed* object and the *new* object that
triggered it, the `author`, a `followed_object_url` and `created_at`.
Rows are created by `core.followers.do_check_followers` for members whose
`email_batch_frequency` is neither `never` nor `immediate`, consumed (and
deleted) by the batch job below.

## URLs and views

`core/urls.py` (`app_name = "core"`, mounted at the root by
cousinsmatter/urls.py):

- `/` — `HomeView`, a `TemplateView` on `core/base.html`.
- `/contact/` — `ContactView` (core/views/views_contact.py), a `FormView` on
  `ContactForm`; the recipient is `tenants.authz.admin_or_superusers()` for the
  current tenant, falling back to the first platform superuser, and sending is
  delegated to `do_send_contact_email` (core/services.py), which builds a
  multipart email with the optional uploaded attachment.
- `/about/` — `statistics` (core/views/views_stats.py): `get_latest_release_text`
  reads the GitHub API for the latest release and compares it with
  `settings.APP_VERSION` (reporting "not up-to-date" through the messages
  framework), then `build_site_stats(site_url, release_text)`
  (core/services.py) counts members/galleries/forum/chat objects for the
  current tenant and renders `core/about/site-stats.html`. The GitHub answer is
  cached in the shared cache (1h, failures 5 min) and the request has a 5s
  timeout so an unreachable GitHub never holds the request thread.
- `/jsi18n/core/<lang>` — `JavaScriptCatalog`, `last_modified`-cached.

Infrastructure endpoint `health` (cousinsmatter/urls.py; login not required;
served with or without a trailing slash) calls `health_check`
(core/services.py) — a `SELECT 1` on the database plus a Redis `PING` — then
checks the Django-Q heartbeat: the `Django-Q heartbeat` schedule (registered
on `post_migrate` by `setup_q_heartbeat_schedule`) runs
`core.services.q_heartbeat` every minute, writing `qhealth:heartbeat` in
Redis with a 180 s TTL; a missing key reports `q_error` (503) without
enqueuing any task per request. The superuser `/env-check/` page keeps the
live `async_task` round-trip probe (`_probe_django_q`).

## Error pages

`core/templates/404.html` extends `core/base.html` and is rendered by Django's
default `page_not_found` handler whenever `DEBUG=False`. With `DEBUG=True`
Django keeps its technical 404 page (the template is bypassed), so no custom
`handler404` is declared in `cousinsmatter/urls.py`.

## Environment check

`/env-check/` (`core:env_check`, core/views/views_stats.py `env_check`) is a
platform-admin diagnostics page, superuser-only via explicit checks in the
view (anonymous → login redirect, other members → 403 — same semantics as
`OnlySuperuserMixin`, without its multi-tenant requirement). GET renders the
probes;
POSTing `action=send_test_email` (the "send a test email to myself" button)
sends a test email to the requesting superuser through
`send_test_email(user)` (core/services.py) and redirects back (PRG + messages
framework).

`run_env_checks()` (core/services.py) returns one row
`{name, status, label, detail, long_output}` per probe, status
`ok|warning|error|skipped`; **each probe is individually wrapped in
try/except**, so a failing probe degrades to an "error" row and the page
never 500s. Probes:

- **Database + Redis** — reuses `health_check()`; two rows, Redis is
  `skipped` when the database is unreachable, and the row detail carries the
  underlying connection error. The Redis endpoint comes from
  `settings.REDIS_HOST`/`REDIS_PORT`/`REDIS_PASSWORD` (base.py defaults to the docker service
  name; dev_base retargets the default to `localhost` for host-run dev/tests,
  docker_devt/docker_test retarget it back to the service name), so the
  probe, Channels and the Django-Q broker all look at the same place.
- **Django-Q2** — `async_task("core.services.health_check")` + `result(…,
  1000)` roundtrip; `skipped` when the database or Redis (its broker) is
  unreachable, no result (worker down) → `warning`. Caveat: with
  `Q_SYNC=True` the task executes in-process, so the row explicitly states it
  proves nothing about a live qcluster worker.
- **Migrations** — `migrate --check`; pending or inconsistent migrations →
  `warning` (the command exits via `sys.exit(1)`, which is caught alongside
  `CommandError`/`DatabaseError`/`NodeNotFoundError`).
- **Deployment checks** — `check --deploy`; any warning output or
  `CommandError` → `warning`, full output shown collapsible
  (`long_output` → `<details><pre>`).
- **Media storage** — write/read/delete roundtrip of `env_check/<uuid>.txt`
  through `storages["default"]` (the storage replaced by `MEDIA_STORAGE`),
  reporting the backend class path — covers FileSystemStorage as well as
  S3-compatible backends in one probe.
- **Chat (Channels)** — send/receive roundtrip on
  `get_channel_layer().new_channel()` under `asyncio.wait_for(…, 5)`
  (channels-redis `receive()` has no timeout parameter); missing layer →
  `error`, timeout → `warning`.
- **Multi-tenancy** — when `MULTI_TENANT_ENABLED`: `Tenant.get_default()` and
  `get_system()` existence (missing slug → `error`), tenant count and current
  tenant; otherwise a `skipped` row.
- **Email (passive)** — reports `EMAIL_BACKEND`; `warning` for
  console/locmem development backends (config only — `get_connection()`
  would prove nothing since SMTP is lazy).

## Protected media

`download_protected_media` and `download_public_media`
(core/views/views_general.py) are mounted at `settings.MEDIA_URL` and
`settings.PUBLIC_MEDIA_URL` in cousinsmatter/urls.py — media is **never**
served by the web server directly. Both stream in 64 KB chunks from
`default_storage` and answer `If-None-Match` with a blake2b ETag built from
`"<username>@<media>"`. The public variant is decorated `@login_not_required`
and prefixes `public/` (i.e. `PUBLIC_MEDIA_ROOT = MEDIA_ROOT / "public"`,
config/settings/base.py); the protected one requires login through
`core.middleware.LoginRequiredMiddleware` (below) and, in multi-tenant mode
(`MULTI_TENANT_ENABLED`), rejects with 404 any path whose first segment is
not `request.tenant.slug` — platform superusers (`request.tenant = None`)
stay unscoped. Both views reject `..`, absolute paths and backslashes with
404 before touching storage. Helper: `protected_media_url` (core/utils.py). A
configured media CDN (`MEDIA_CDN_URL`) takes precedence and is described in
[Protected Media](/modules/protected-media.md#media-cdn-optional).

## Transactional e-mail

`core/mailer.py` is the single entry point for e-mails sent from a view or a
model save:

- `send_mail_async(subject, message, from_email=None, recipient_list=(),
  html_message=None)` mirrors `django.core.mail.send_mail` and queues the send
  on qcluster (`async_task("django.core.mail.send_mail", ...)`). Subjects and
  bodies are converted to `str` before queueing, so lazy translations resolve
  in the caller's language and the payload stays picklable.
- `send_multi_alternatives_async(...)` does the same for one plain+HTML e-mail
  with `bcc` recipients (follower notifications).

`Q_CLUSTER["sync"]` defaults to `True` in development and is pinned to `True`
in `config/settings/local_test.py`, so the helper sends inline there and tests
can assert on `mail.outbox`. In production the request returns as soon as the task
is queued; qcluster retries a failed SMTP send (`MAIL_TASK_TIMEOUT`, 30 s per
attempt). If the broker itself is down, the helper logs the error and sends
synchronously so the e-mail is not lost.

Keep the old `send_mail` for a user who is waiting for the result (the
environment-check test e-mail in `core/services.py`). Do not call
`send_mail` directly from an upload, signup or webhook path.

## E-mail verification

Email verification and signup are delegated to `django-allauth`
(`ACCOUNT_EMAIL_VERIFICATION = "mandatory"`, mandatory confirmation links
under `/accounts/confirm-email/<key>/`). The project keeps only the invitation
gate (`members/adapter.py: CustomAccountAdapter.is_open_for_signup`), the
`Member.is_active` sync (`members/account.py`: `ensure_verified_email`,
`ensure_unverified_email`, the `email_confirmed` receiver) and the branded
HTML templates (`members/templates/allauth/account/email/`). django-verify-email
and its production-only AppConfig were removed; see [Members](/apps/members.md).

## Followers and notification batching

Generic following of *any* model lives in core/followers.py:

- `check_followers(request, followed_object, owner, url, new_internal_object, author)`
  makes the URL absolute and dispatches `do_check_followers` as a Django-Q
  task (`async_task`), passing `tenant_id` explicitly because the worker has
  no request/middleware; `post_check_followers` is the hook.
- `do_check_followers` runs inside `tenant_context(...)` (tenants/scoping.py),
  collects recipients from `followed_object.followers` plus the owner's and
  author's own followers, drops the author, then splits:
  `FREQUENCY_NEVER` → skipped; `FREQUENCY_IMMEDIATE` → emailed now via
  `generate_emails`; anything else → one `NotificationEvent` row per recipient.
- `toggle_follow(request, followed_object, owner, url)` is the follow/unfollow
  entry point used by content apps; its views are POST-only, and HTMX requests
  receive `HX-Redirect` instead of a 302.

The batch job `process_batched_notifications(frequency)` (core/tasks.py)
selects the pending events of every member whose
`email_batch_frequency == frequency`, groups them per member, renders
`core/followers/email-notification-summary.html` (with
`tenant_setting("site_name")`), sends one digest email, then deletes the
events. It is scheduled by `setup_notification_schedules`
(core/tasks_schedules.py): hourly/daily/weekly/monthly Django-Q `Schedule`
rows (monthly falls back to cron `"0 0 1 * *"` on Django-Q versions without
`Schedule.MONTHLY`), created `get_or_create` so manual admin edits survive.
`core/apps.py` connects it to `post_migrate`; the handler no-ops during
`migrate`/`test`/`collectstatic`. The same handler creates the hourly
`Gallery Zip Import Cleanup` schedule (`galleries.tasks.cleanup_stale_zip_imports`)
that sweeps stale bulk-upload temp directories.

See [Followers](/modules/followers.md) for the end-to-end flow.

## Feature flags and context processors

Global flags come from `FEATURES_FLAGS` (an `env.dict` with a `show_*`
boolean default, config/settings/base.py). Their resolution is **template
side**, not a context processor:

- the `featured` filter (core/templatetags/cm_tags.py) returns whether the
  flag is on, honouring per-tenant overrides: `_feature_flags(tenant)` merges
  the global dict with the current tenant's `TenantSettings.overrides` and
  memoizes the result in `_tenant_flags_cache`;
  `clear_flags_cache()` invalidates it (call it after editing
  `TenantSettings.overrides`). Templates use it as e.g.
  `{% if 'show_galleries'|featured %}` (core/templates/core/navbar.html).
- `core.utils.privacy_policy_url(language=None)` returns the platform privacy
  policy URL for the active (or given) language: `settings.PRIVACY_URL` with
  `{lang}` substituted. Default
  `https://cousinsmatter.com/{lang}/legal/privacy/`; override it with the
  `PRIVACY_URL` environment variable (keep `{lang}` for a per-language URL)
  and restart. Platform admin only: it is not in `TENANT_SETTINGS_SPEC`, so a
  family admin cannot override it. Families no longer own a
  `/about/privacy-policy/` page (deleted by `pages.0005`). The site footer
  (core/templates/core/base.html) and the About menu of the navbar
  (core/templates/core/navbar.html) link to it through the
  `{% privacy_policy_url %}` tag (core/templatetags/cm_tags.py), so the policy
  stays reachable once the per-family page is gone.
- `core.context_processors.settings` exposes the settings listed in
  `EXPOSED_SETTINGS` to templates as `{{ settings.X }}`, with the current
  tenant's overrides from `tenants.settings_overrides.effective_overrides`
  layered on top (e.g. per-family `SITE_NAME`, `DARK_MODE`,
  `BIRTHDAY_DAYS`). `recompute_settings_in_templates()` refreshes the
  memoized global dict, and the `override_settings` subclass re-computes it so
  tests see template-visible changes.

## Navbar and static assets

`core/templates/core/navbar.html` is the Bulma navbar; `core.min.css` /
`core.min.js` (compiled by `make minify` from `core/static/core/css/core.css`
and `core/static/core/js/core.js`) contain its behavior. Bulma's collapse
breakpoint is fixed at 1024px but the menu content needs ~1500px with all
features on: `core.css` media-queries the burger up to 1600px and
`core.js` keeps its `NAVBAR_BREAKPOINT` constant (1600) in sync — the two
must be updated together. The burger menu's dropdowns open on click or
hover inside the panel.

`core/base.html` also renders a permanent `notification is-warning
superuser-warning` banner for platform superusers when
`MULTI_TENANT_ENABLED` is on: `TenantMiddleware` leaves them unscoped, so
their session sees every family's data (the galleries tree included) and
the reminder must never be dismissible.

The language switcher is a navbar item shared by `navbar.html` and
`unauthenticated-navbar.html` through
`core/templates/core/language_menu.html`: the trigger shows the current
language's flag and two-letter code, and each dropdown entry posts to
`set_language`. The flag is a regional-indicator emoji built by the `flag`
filter; `LANGUAGE_FLAGS` maps language codes that are not country codes
(`en` → `GB`).

The default navbar logo is the `core/_brand.html` lockup: the vector
`core/static/core/images/cousins-matter-mark.svg` (tree canopy) plus a
`COUSINS MATTER` wordmark, rendered by both navbars. `SITE_LOGO_DEFAULT`
holds the legacy raster path: when `SITE_LOGO` equals it the lockup is
shown, while any custom value — including a tenant's uploaded logo served
from `PUBLIC_MEDIA_URL` — keeps the historical
`<img width="112" height="28">`. Any page can include the partial and pass
`brand_class` (`cm-brand--navbar`, `cm-brand--hero` or `cm-brand--small`) to
pick a variant; its styles live in `core.css` so they load on every page.

The pages menu (`/publish/...`) is not a `navbar-start` item: `navbar.html`
renders it as a hover dropdown attached to the brand (`cm-brand-dropdown`) at
1600px and up. Below that breakpoint the same entry stays in the burger menu
(`cm-pages-menu`), since the brand dropdown would only open on hover and
would otherwise render inline.

## Middleware

`core.middleware.LoginRequiredMiddleware` extends Django's
`LoginRequiredMiddleware` and exempts every path prefix in
`LOGIN_REQUIRED_IGNORE_PATHS` (allauth/OAuth callbacks must stay reachable
while anonymous). It sits right after `tenants.middleware.TenantMiddleware` in
`MIDDLEWARE` (config/settings/base.py) — see
[Architecture](/architecture.md).
The list also exempts `/accounts/signup/`, `/accounts/confirm-email/` and the
other allauth entrance paths: signup (gated by the invitation check in
`CustomAccountAdapter`) and emailed confirmation links must stay reachable
while anonymous.

The same `process_view` also enforces the GDPR consent gate: an authenticated
user with `privacy_consent=False` (see [Members](/apps/members.md)) is
redirected to their profile with a warning, so consent is unavoidable after
login or account activation. Exempt prefixes (`CONSENT_EXEMPT_PATHS`): the
profile itself (shows the consent form), logout, `/protected_media/` and
`/media/` (profile avatar). It reads `request.user.privacy_consent`, already
loaded by `AuthenticationMiddleware` — no extra query. The rule is uniform,
including admins and superusers.

Also in core: `core.mixins` (`LoginNotRequiredMixin`, `OnlyAdminMixin`) and
`core.utils` (paginator, thumbnails `create_thumbnail` /
`create_video_thumbnail`, date parsing helpers `parse_locale_date`,
`storage_rmtree`, `confirm_delete_modal`, ...). The paginator's
`normalize_page_size` helper is the single validation point for
`page_size`: non-integer or values outside `possible_per_pages` fall back
to the caller's default.

## Management commands

- `generate_test_data` (core/management/commands/generate_test_data.py) —
  for each app (or `--app`), imports `<app>/tests/factories.py`, instantiates
  `--count` objects per factory and dumps them as fixtures into the app's
  resources folder.
- `import_test_data` (core/management/commands/import_test_data.py) —
  `loaddata`s `<app>/tests/resources/fixtures.json` per app, in FK-friendly
  order (members first).
- `seed_loadtest_data` (core/management/commands/seed_loadtest_data.py,
  generator in core/loadtest_data.py) — fills a dedicated `--tenant` slug with
  realistic load-test content (members + families + addresses + avatars,
  galleries with Pillow-generated photos, forum threads/replies/comments, chat
  rooms/messages, polls/votes, classified ads, troves, login traces and
  notifications) from a deterministic `--seed`; runnable in the production
  image (no dev-only Faker/factory-boy). Refuses an existing slug unless
  `--reset` (which deletes the tenant first), rejects reserved slugs, exports
  login credentials to `--users-file`, and lifts the tenant to the highest
  `saas.Plan` level when the optional SaaS app is installed.
- `check_okf` — validates the frontmatter of this documentation bundle (see
  [Conventions](/conventions.md)).

## Widgets and crispy forms

`core/widgets.py` defines `RichTextarea` (summernote) and `BulmaCalendar`
(a `DateInput` with ISO format used by the member `birthdate`/`deathdate`
fields). crispy-bulma derives a field's CSS class from the widget class name
and only knows standard Django widget names, so `CRISPY_CLASS_CONVERTERS` in
config/settings/base.py maps `bulmacalendar` back to `dateinput input` —
without that mapping the JS in `include-bulma-calendar.html`
(`attachCalendar('.dateinput')`) never attaches the picker (regression fixed
from b4b2e846, guarded by members/tests/tests_forms.py).

## Template helpers

`core/templatetags/cm_tags.py` holds the shared tags (`icon`, view
inclusion, `normalized_language_code`…). `user_manual_url` builds a
link into the public site (cmm-site, Astro/Starlight) for the current
language: the section anchor follows the *translated* heading in
cmm-site's `src/content/docs/<lang>/features.md` (Starlight slugs it),
so only the languages diverging from the default slug are mapped in the
tag — `pages/tests/tests_manual_docs_url.py` pins the anchors for all six
languages; update both when a manual heading changes.

## Rich-text sanitization (shared XSS defense)

`sanitize_rich_html` (core/utils.py, on top of **nh3**) and its
`sanitize` template filter (core/templatetags/cm_tags.py) are the
single cleaning point for rich-text HTML rendered with
`{% autoescape off %}`. nh3 allows summernote-style tags and
`href/src/alt/class` attributes, `http/https/mailto` schemes only, and
forces `rel="noopener noreferrer"` on links. Used today by
[forum](/apps/forum.md), [galleries](/apps/galleries.md),
[troves](/apps/troves.md), [members](/apps/members.md),
[classified ads](/apps/classified-ads.md) and the admin flatpage banner
in core/templates/core/base.html. The `{% title %}` tag escapes object
titles before `mark_safe` so user-supplied names (chat rooms, polls) are
rendered as text. Plain-text surfaces that used to disable
escaping (framework messages in base.html, the upload
progress-bar.html, followers/contact e-mails) now use default
autoescaping instead.

## Performance

The shared followers template tags (`followers/followers-count-tag.html`,
`followers/toggle-follow-button.html`) only fall back to a per-object follower query when
`nfollowers` / `is_following` are not passed; annotated callers (forum, chat lists) render
without N+1 queries.

# See also

- [Members](/apps/members.md) — `Member.email_batch_frequency`, managed members
- [Tenants](/apps/tenants.md) — `TenantSettings.overrides` behind flags and `tenant_setting`
- [Followers](/modules/followers.md) — the follow/notification flow
- [Architecture](/architecture.md) — settings entry point, middleware order
- [Settings](https://cousinsmatter.com/en/settings/) — feature-flag and per-tenant settings from an admin's perspective
