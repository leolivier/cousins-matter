---
type: App Reference
title: Tenants
description: Shared-schema multi-tenancy — Tenant/TenantSettings models, thread-local scoping, TenantMiddleware, RLS hardening, per-tenant settings and authz helpers
tags: ["app", "tenants"]
status: draft
stale_after: 2030-12-29
generated: { by: claude-code/glm-5.3-flash, at: 2026-11-23T19:00:00Z }
---

# Tenants

`tenants` implements multi-tenancy (several families on one deployment) with a
**shared schema**: every tenant-scoped row carries a `tenant` FK, isolation is
enforced first by the ORM (tenant-scoped managers) and backstopped by
PostgreSQL row-level security. This fiche documents the code; the
product-level behaviour lives in [Multi-tenancy](https://cousinsmatter.com/en/multi-tenancy/) and the design
rationale in [Multi-tenancy spec](/specs/multi-tenancy.md).

The whole feature is gated by `MULTI_TENANT_ENABLED`
(`env.bool`, default `False`, config/settings/base.py). The middleware is
always installed, but the `/tenants/` URLs and the runtime-role DB switch only
exist when the flag is on.

## Tenant vs Family

Two words, two levels:

- `tenants.models.Tenant` is the **isolation boundary**: one family/site per
  deployment. `TenantSettings` hangs off it.
- `members.models.Family` (members/models.py) is a grouping of members
  *inside* a tenant (name + optional parent family) — it plays no role in
  isolation. Confusingly, the self-service signup view is named
  `FamilySignupView` because "create a family" is the user-facing phrasing for
  "create a tenant".

## Models (tenants/models.py)

- `Tenant` — `name`, unique `slug` (max 63), `is_active`, timestamps.
  Two slugs are special, both `env.str`-configurable
  (config/settings/base.py): `DEFAULT_TENANT_SLUG` (`"default"`) is where
  rows land when no tenant can be resolved (management commands, legacy data),
  and `SYSTEM_TENANT_SLUG` (`"system"`) hosts the cross-tenant platform
  superusers (`create_superuser` assigns it, members/managers.py); it can
  never be deleted (`Tenant.is_system`, `tenants.services.delete_tenant`).
  Instances resolved by slug are memoized in `_tenant_cache`; the memo is
  reset on `post_migrate` and `setting_changed` so tests that flush tables
  don't keep stale pks. `clean()` rejects every slug in
  `RESERVED_TENANT_SLUGS` (declared here, re-exported by
  `tenants/forms.py`) except for the seeded default/system tenants
  themselves: a slug mirroring a root route (`genealogy`, `members`, …) can
  never be taken by a family, whatever the creation path (`full_clean()`
  runs in the Django admin too). The media roots are reserved as well —
  `public` (a tenant named `public` would put protected files under
  `media/public/`, served anonymously), `avatars`, `classified_ads`, `tmp`,
  `env_check`, plus the already-reserved `galleries`, `troves`. Renaming a
  slug after media have been tenant-foldered invalidates every stored path.
- `TenantSettings` — `OneToOneField(Tenant)` plus an `overrides` JSONField
  (feature flags, branding). `tenant_settings_overrides(tenant=None)` returns
  the raw dict (defaulting to the current tenant), `{}` when there is none.
- `_seed_tenants_post_migrate` re-creates the default/system tenants after
  `migrate` **and** after `TransactionTestCase.flush`, mirroring what Django
  does for content types.

## Scoping primitives (tenants/scoping.py)

- A thread-local holds the current tenant: `get_current_tenant()` /
  `set_current_tenant()`.
- `tenant_context(tenant)` activates it for a block — the way Django-Q
  workers, management commands and tests get a tenant that the middleware
  would otherwise provide. It also drives the RLS session variable and snapshots
  it on entry (`get_rls_state`/`restore_rls_state`): a nested context (e.g. the
  `pages` template tags run while a request renders) restores the outer tenant's
  scope and superuser bypass instead of clearing them, so queries later in the
  same request stay visible under the runtime role.
- `TenantManager.get_queryset()` filters by the current tenant when one is
  active and leaves the queryset unfiltered otherwise (authentication lookups,
  `createsuperuser`, migrations). `TenantModel` is the abstract base for
  scoped models: non-editable `tenant` FK, scoped `objects` manager,
  `unscoped` escape hatch, and `ensure_tenant()` auto-assignment on `save()`
  (falling back to the default tenant).
- `Member` deliberately does **not** inherit `TenantModel`: it owns the FK
  that identifies the tenant and redeclares it with its own save() fallback
  (members/models.py, members/managers.py).

## Media folders (tenants/storage.py)

- `tenant_prefix(instance)` returns `""` when `MULTI_TENANT_ENABLED` is off
  (mono-tenant paths unchanged) and the tenant slug otherwise — instance
  tenant, else the active tenant, else the default tenant.
- `tenant_path(instance, *parts)` joins that prefix with a relative storage
  path; every media `upload_to` uses it (galleries, avatars, ad photos,
  troves). See [Media Storage](/specs/media-storage.md).
- `move_file(storage, old, new)` moves one file through the generic Storage
  API (filesystem or S3-compatible); shared by gallery moves and the command.
- `manage.py migrate_media_to_tenant_dirs [--dry-run]` moves files uploaded
  before the feature to `<slug>/…` and rewrites the DB columns; idempotent,
  and a no-op when the flag is off. The command runs unscoped, so each row's
  UPDATE is wrapped in `tenant_context(obj.tenant)` — otherwise the RLS
  `tenant_update` policy silently drops the rewrite.

## TenantMiddleware (tenants/middleware.py)

Listed unconditionally in `MIDDLEWARE` (config/settings/base.py). For each
request it resolves the tenant from the logged-in member's `user.tenant` and
activates it (`set_current_tenant`, `request.tenant`):

- a member whose tenant has been deactivated is logged out with a message and
  bounced to the login page (no redirect loop: the next request is anonymous);
- platform superusers are left unscoped and get `set_rls_bypass(True)`;
- anonymous requests stay unscoped so allauth can resolve a user by email
  before any tenant is known.

`current_or_default_tenant()` covers the flip side: public page renders
(`pages.views.flatpage`, the `pages` template tags) scope themselves to
the active tenant, or to the default one when none is active — without
it, an anonymous render would serve an arbitrary tenant's page copy (or
crash on `MultipleObjectsReturned` when two tenants own the same URL).

The `finally` block always `reset_rls()` and restores the previous
thread-local tenant, so a pooled connection never carries a stale tenant or
bypass flag into the next request.

## RLS hardening (tenants/rls.py)

Defense-in-depth behind the ORM layer. `rls_enabled()` requires
`MULTI_TENANT_ENABLED` **and** `POSTGRES_RUNTIME_USER`/`..._PASSWORD` **and**
the PostgreSQL engine. When enabled, `set_rls_tenant` /
`set_rls_bypass` / `reset_rls` manage the session variables
`app.current_tenant_id` and `app.bypass` that the policies read. Policies are
created by migration `tenants.0003_rls` for the non-owner runtime role, and
extended per app by follow-up migrations (`tenants.0004_rls_chat` for the
chat tables) that reuse the shared `strict_policy_sql()` builder. The role
itself comes from `runtime_role_sql()`, and the `post_migrate` hook
`ensure_runtime_role()` re-creates it on every `migrate` — needed when RLS is
enabled after `0003_rls` was already applied:

- `TENANT_RLS_STRICT_TABLES` (`galleries_gallery`, `galleries_photo`,
  `chat_chatroom`, `chat_chatmessage`) — a
  strict `FOR ALL` policy: rows outside the session tenant are invisible and
  unwritable;
- `TENANT_RLS_SPLIT_TABLES` (`members_member`) — permissive `SELECT` (login by
  email must read cross-tenant before the tenant is known) but hard-scoped
  writes;
- extend `TENANT_RLS_TABLES` + ship an idempotent RLS migration when
  converting another app to `TenantModel`.

The table owner (used for migrations, see scripts/entrypoint.py) always
bypasses RLS — policies are therefore never `FORCE`d. When the feature is on,
`DATABASES["default"]["USER"]` switches to the runtime role
(config/settings/base.py) unless `POSTGRES_AS_OWNER` is set, which deployment
init (`scripts/entrypoint.py`) and `make mig` use to run as the owner.

## Authorization helpers (tenants/authz.py)

- `is_platform_admin(user)` — authenticated `is_superuser` (cross-tenant).
- `is_tenant_admin(user, tenant=None)` — superuser, or `Member.role ==
  "admin"` on that tenant (defaults to the current one; the middleware
  guarantees a non-superuser's request is scoped to their own tenant).
- `tenant_admins(tenant)` — active `role="admin"` members of the tenant
  (unscoped); the replacement for the old "first superuser" lookups.
- `admin_or_superusers(tenant)` — those admins, or all active platform
  superusers as fallback; the standard recipient list for admin emails.

## Per-tenant settings (tenants/settings_overrides.py)

`TENANT_SETTINGS_SPEC` declares the only keys that may be overridden per
tenant (site_name, site_logo, site_copyright, site_footer, pdf_size,
dark_mode, language_code, time_zone, birthday_days,
allow_members_to_create_members, allow_members_to_invite_members,
family_chart_root_person_id), each mapped to the global Django setting used as
default. `tenant_setting(key)` returns override → global → default, with two
refinements:

- `site_name` falls back to `tenant.name` in multi-tenant mode, except for
  the default/system tenants (they keep the deployment brand);
- `effective_overrides(tenant=None)` is memoized under a version stored in
  the shared cache, so a change is visible to every process;
  `TenantSettings.save()` bumps the version (and clears the local flags memo).

Everything not in the spec is never read per tenant.

## Cache keys (tenants/caching.py)

`tenant_cache_key(key)` prefixes `"t:<tenant pk>:"` when a tenant is active,
so per-tenant computed values (charts, feature sets) cannot leak across
tenants through the shared cache.

## Views and URLs

`tenants/urls.py` (`app_name = "tenants"`) is mounted at `/tenants/` only when
`MULTI_TENANT_ENABLED` (cousinsmatter/urls.py):

- `family_signup/` — `FamilySignupView` (tenants/views/views_signup.py):
  anonymous self-service creation of a new tenant; inside
  `transaction.atomic` it creates `Tenant` + `TenantSettings` and the creator
  as an inactive `role="admin"` member, then sends the allauth confirmation
  email under `tenant_context`. The member form is built/validated under an
  empty tenant context (impossible tenant id) so its address/family choices
  cannot expose or accept another tenant's rows. Throttled per IP through the
  cache
  (`SIGNUP_THROTTLE_LIMIT` submissions per `SIGNUP_THROTTLE_SECONDS`).
- `settings/` — `TenantSettingsUpdateView` (tenants/views/views_settings.py):
  form over `TENANT_SETTINGS_SPEC`; restricted to platform superusers and
  tenant admins (`PermissionDenied` otherwise). `site_logo` is an upload
  field (`ImageField` + `ClearableFileInput`): the file is stored under
  `PUBLIC_MEDIA_ROOT/logos/<tenant slug><ext>` and the override keeps a
  `PUBLIC_MEDIA_URL` string, so the navbar, context processor and the
  directory PDF (`members/services/directory.py`) all resolve it; the clear
  checkbox drops the override and file, falling back to the global
  `SITE_LOGO`. `theme_css` is a textarea stored in the same overrides dict
  (64 KB max, `</style>` rejected because it is inlined unescaped in every
  page through the `settings` context processor). POST is multipart; only
  delta overrides are persisted by `save()` (an untouched logo field returns
  the effective value, never `None`). The screen also shows the absolute
  family home URL (`tenant-home`, `/<slug>/`) as a shareable link for members.
- list / `create/` / `<slug>/toggle-active/` / `<slug>/delete/` —
  `TenantListView`, `TenantCreateView`, `TenantToggleActiveView`,
  `TenantDeleteView` (tenants/views/views_manage.py): platform-superuser only
  (`OnlySuperuserMixin`), and every view is guarded by
  `multi_tenant_required` (tenants/views/__init__.py) which 404s when the
  feature is off. Creating a tenant can send an admin invitation.

Deletion goes through `tenants.services.delete_tenant`, which refuses the
system tenant and still-active tenants (deactivate first), deletes the
tenant's members explicitly (`Member.tenant` is `PROTECT`) and lets
tenant-scoped rows cascade; it returns the number of members removed. The
shared service scopes the RLS session to the deleted tenant before the
deletes: the management view is a superuser (RLS bypass), but
`manage.py delete_tenant` runs as the runtime role with no session tenant,
where the member DELETE would remove nothing and the tenant cascade would
raise `ProtectedError`.

## Family data export (tenants/views/views_export.py, tenants/tasks.py)

`TenantExport` (models.py, a `TenantModel`) tracks one requested archive:
unique `token` (the URL segment), `status`, `file`, `expires_at`.

- `export/` (POST) — `TenantExportCreateView`: tenant admins only (platform
  superusers may pass `?tenant=<slug>`); creates a pending row and queues
  `tenants.tasks.build_tenant_export` with a 30-minute task timeout (the
  cluster default is 60 s, too short for a media-heavy family).
- `export/<uuid:token>/` — `TenantExportDownloadView`: any logged-in member
  of the export's tenant (other tenants get a 404, so a forwarded email link
  is not enough on its own); an expired export is deleted with its file.

`build_tenant_export` runs under `tenant_context` and writes `export.xlsx`
(openpyxl): one sheet per model carrying a `tenant` FK (introspection, so new
tenant-scoped models are included automatically), headers and sheet names
translated in the tenant's `language_code`, FK cells rendered with `str()` of
the related object, `tenant` and `password` columns dropped. Every storage
file under `<slug>/` (its own `exports/` folder excluded) and the tenant's
public logo are stored under `media/` in the same ZIP, which is saved at
`<slug>/exports/<token>.zip`. The requester then receives an email with the
absolute download URL. ZIPs expire after `TENANT_EXPORT_TTL_DAYS` (default 7);
a tenant's expired exports are pruned whenever its next export is built — no
scheduled job. The worker reads its row through `set_rls_bypass` before
activating the tenant, and `tenants_tenantexport` carries the strict RLS
policy (migration `0012_rls_tenant_export`).

## Portable tenant snapshot (tenants/snapshot.py, tenants/management/commands/export_tenant_snapshot.py)

`manage.py export_tenant_snapshot --tenant <slug> --out <file.tar.gz> [--media <archive>]`
exports any tenant as a portable `.tar.gz` containing `manifest.json`,
`data/<table>.csv` (PostgreSQL `COPY` format) and `media/...`. Rows keep the
source database's real primary and foreign keys (read-only `COPY`, no
renumbering or id gap); an importer reloading the archive beside other tenants
must reserve fresh ids and rewrite the keys. `--tenant` defaults to
`settings.DEFAULT_TENANT_SLUG`, which is the whole data set on a mono-tenant
install (`MULTI_TENANT_ENABLED=False`); media paths are unprefixed in that
mode. The manifest carries each table's tenant flag, kind, primary key, file
columns and MTI links; `TenantSettings` and `TenantExport` (and the SaaS
subscription table when the optional `saas` app is installed) are excluded.
`TenantSnapshotExporter` owns the table introspection, CSV/media collection
and bundle writing, and `_media_files`/`_walk` live in the same module (shared
with the admin XLSX export in `tenants/tasks.py`). Row export runs inside
`tenant_context(source tenant)` so the raw `COPY` queries pass the RLS policies
under the runtime DB role (strict tables like galleries would otherwise export
empty). Member emails are exported as stored; importers handle any collision
suffix on load.

## Family home (anonymous)

`/<slug>/` (`tenant-home`, `tenants/views/views_home.TenantHomeView`) renders
the tenant-scoped unauthenticated home: the same public home page as `/`
(core `HomeView` → unauthenticated flatpage + navbar with the Sign in link and
the family's "Request invitation" link), with the family's branding applied
(`request.tenant`, resolved with `resolve_join_tenant`, 404 on unknown or
inactive slugs). The wrapped `HomeView` TemplateResponse is rendered
*synchronously inside the view's `tenant_context` block*: deferred rendering
would run outside it, where the thread-local tenant is unset for anonymous
requests and `include_page` lookups would serve an arbitrary tenant's copy of
the flatpage. Authenticated users are redirected to the site home and POST
is not served (405) — signing in happens through the Sign in link.
`/<slug>/join/` (`tenant-join`) is the matching join-request form served by
`TenantJoinRequestView` (members/views/views_registration.py). Both routes are
mounted even when `MULTI_TENANT_ENABLED=False`; without multi-tenancy only the
default tenant's slug responds, other slugs 404. Tenant slugs cannot shadow
root routes (`RESERVED_TENANT_SLUGS`, tenants/models.py — enforced by
`Tenant.clean()` and by the signup forms) and the catch-all is mounted last in
cousinsmatter/urls.py.

## Internationalization

The app ships its own per-app catalogues
(`tenants/locale/{en,fr,es,de,it,pt}/LC_MESSAGES/django.{po,mo}`), generated
with `make mkmsg a=tenants` and compiled with `make cpmsg a=tenants`, like
every other app. `en` is the source language and stays untranslated; user-facing
strings uniformly say "family" (fr « famille ») even where the code says
`tenant`. Both `.po` and `.mo` are committed.

## Performance

`TenantSettingsAdmin` uses `list_select_related` on `tenant`.
## Tests

`tenants/tests/tests_feature_on.py` and `tenants/tests/tests_export.py` only run when `MULTI_TENANT_ENABLED` is
on (`_skip_if_off`); CI exercises it through the dedicated `test-multi-tenant`
job (job 5 of build-and-publish-image.yml, `MULTI_TENANT_ENABLED=True`). Two
conventions for those tests:

- pin the language with `@override_settings(LANGUAGE_CODE="en")` when a test
  asserts a message string — the CI and the dev `.env` set `LANGUAGE_CODE=fr`;
- every tenant created with `Tenant.objects.create` gets its own copy of the
  predefined pages through the `post_save` signal registered in
  pages/apps.py — tests no longer need to call `seed_tenant_pages` by hand
  (a tenant's family home 500s without them).

`tenants/tests/tests_onboarding_e2e.py` covers the whole family onboarding
flow (signup → admin → managed member → join request → invitation →
registration → login). It runs on the same flag and is driven by
`scripts/tests/run_tenant_onboarding_e2e.sh`; see [Testing](/testing.md).
`members/tests/tests_cross_tenant_isolation_e2e.py` mirrors the isolation
flow (two families seed the same content in every app, then probe each
other's lists, objects, members, chat, media and deactivation); run it with
`scripts/tests/run_cross_tenant_isolation_e2e.sh`.

# See also

- [Multi-tenancy spec](/specs/multi-tenancy.md) — design rationale and roadmap
- [Members](/apps/members.md) — `Member.tenant`, `Member.role`, invitation links
- [Core](/apps/core.md) — feature flags and `{{ settings }}` overrides
- [Architecture](/architecture.md) — middleware order, settings selection
- [Multi-tenancy](https://cousinsmatter.com/en/multi-tenancy/) — enabling and administering families
