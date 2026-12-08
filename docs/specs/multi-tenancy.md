---
type: Feature Spec
title: Multi-Tenancy
description: Design rationale and invariants of shared-schema multi-tenancy — isolation layers (ORM scoping, RLS backstop), the default/system tenants, per-tenant settings, and the known gaps
tags: ["spec", "multi-tenancy"]
status: draft
stale_after: 2028-12-08
generated: { by: claude-code/glm-5.3-flash, at: 2026-11-23T19:00:00Z }
---

# Multi-Tenancy

One deployment serves several families. The design goal was to get real
isolation **without** schema-per-tenant or database-per-tenant operational
cost, so the chosen model is **shared schema**: one database, one set of
tables, and a `tenant` foreign key on every tenant-scoped row. Product-level
behaviour (enabling, signup, lifecycle) lives in [Multi-tenancy](https://cousinsmatter.com/en/multi-tenancy/);
the code tour is [Tenants](/apps/tenants.md). This fiche states the
invariants those pages only point at.

## The two isolation layers

1. **ORM scoping (primary).** `TenantManager.get_queryset()`
   (tenants/scoping.py) filters by the thread-local current tenant; models
   inheriting `TenantModel` get it as `objects`, auto-assign `tenant` on
   `save()` (`ensure_tenant()`, falling back to the default tenant), and keep
   an `unscoped` manager as the explicit escape hatch. `Member` re-declares
   the same behaviour itself (members/managers.py) because it owns the FK that
   *defines* the tenant. The current tenant comes from `TenantMiddleware`
   (HTTP) or `tenant_context()` (Django-Q, commands, tests).
2. **PostgreSQL RLS (backstop).** Active only when
   `MULTI_TENANT_ENABLED=True` **and** `POSTGRES_RUNTIME_USER` is set **and**
   the engine is PostgreSQL (`tenants/rls.py: rls_enabled()`). Policies read
   the session variables `app.current_tenant_id` / `app.bypass`; the
   middleware and `tenant_context()` set them, and always `RESET` them in a
   `finally` so pooled connections never leak a tenant.

Neither layer alone is trusted: ORM scoping is bypassable by a forgotten
`unscoped` call, RLS is bypassable by the table owner. Hence both.

## RLS enforcement points (invariants)

- Policies are created by migration `tenants/migrations/0003_rls.py`, which is
  idempotent, elidable, and a no-op on non-PostgreSQL. The runtime role
  (`NOSUPERUSER`, DML-only grants) is built once by
  `tenants/rls.py: runtime_role_sql()` and created only when
  `POSTGRES_RUNTIME_USER`/`POSTGRES_RUNTIME_PASSWORD` are configured. The
  `post_migrate` hook `ensure_runtime_role()` re-ensures it on every `migrate`,
  so enabling RLS on an already-migrated database still creates the role;
  otherwise the `ENABLE ROW LEVEL SECURITY` statements still run — inert,
  because the app connects as the table owner.
- The owner always bypasses RLS, so policies are never `FORCE`d. That is why
  deployment init (`scripts/entrypoint.py`, `make mig`) sets
  `POSTGRES_AS_OWNER` and runs migrations as `POSTGRES_USER`, while web +
  qcluster switch to the runtime role (`DATABASES["default"]["USER"]` in
  config/settings/base.py). `POSTGRES_RUNTIME_USER`/`..._PASSWORD` are real
  Django settings (read by `tenants/rls.py` and the migrations), not just
  env vars read inline by `DATABASES`.
- Two policy shapes: `TENANT_RLS_STRICT_TABLES` (`galleries_gallery`,
  `galleries_photo`, `chat_chatroom`, `chat_chatmessage`) get a strict
  `FOR ALL` policy — foreign rows invisible *and* unwritable;
  `members_member` gets split policies with permissive
  `SELECT` (login-by-email and admin lookups must read before any tenant is
  known) but tenant-scoped `INSERT`/`UPDATE`/`DELETE`.
- Each app converted to `TenantModel` after the initial pass adds its tables
  to `TENANT_RLS_TABLES`/`TENANT_RLS_STRICT_TABLES` (`tenants/rls.py`, which
  also hosts the shared `strict_policy_sql()` builder) and ships its own
  idempotent RLS migration (`tenants.0004_rls_chat` was the first).
- **Writes outside a request tenant must scope themselves.** Anonymous flows
  (login, password reset, email verification, allauth signup/social), Django-Q
  workers (member import, gallery zip import, chat writes, tenant export),
  Channels consumers and management commands (`delete_tenant`,
  `migrate_media_to_tenant_dirs`) run with no middleware. `Member.save()`
  scopes the session to the member's own tenant when no tenant is active; the
  other paths enter `tenant_context()` (or `set_rls_bypass()` for a platform
  admin) explicitly. Skipping it fails closed at the DB, except for
  `QuerySet.update()`/`delete()`, which affect zero rows silently — hence the
  explicit scopes in those commands.

## Identity invariants

- `username` is unique per **(tenant, username)** only
  (`member_tenant_username_uniq`, members/models.py); Django's
  `auth.W004` (globally unique `USERNAME_FIELD`) is silenced in
  config/settings/base.py. Login is by email (`ACCOUNT_LOGIN_METHODS`).
- `email` carries **no** uniqueness constraint: it is the cross-tenant
  identity key that login and `CustomSocialAccountAdapter` resolve before a
  tenant is known — making it unique would break that lookup.
- Platform superusers live on the `system` tenant (`create_superuser` assigns
  `Tenant.get_system()`) and are deliberately left unscoped, with
  `app.bypass='on'`.

## Reserved tenants

`default` (`DEFAULT_TENANT_SLUG`) and `system` (`SYSTEM_TENANT_SLUG`) are
seeded by data migration `tenants/migrations/0002_seed_tenants.py` and
re-created after `migrate` **and** after `TransactionTestCase.flush` by the
`post_migrate` hook in tenants/models.py — mirroring Django's content types.
Resolved instances are memoized in `_tenant_cache`, invalidated on
`post_migrate`/`setting_changed` (flush between tests would otherwise leave
stale pks). The system tenant can never be deleted
(`tenants/services.py: delete_tenant` refuses it, and refuses still-active
tenants — deactivate first; `Member.tenant` is `PROTECT`, so members are
deleted explicitly before the cascade).

## Per-tenant settings

`TENANT_SETTINGS_SPEC` (tenants/settings_overrides.py) is an **allow-list**:
only its keys (branding, pdf_size, dark_mode, language_code, time_zone,
birthday_days, member creation/invitation permissions,
family_chart_root_person_id) are ever read per tenant, each falling back
override → global Django setting → default. Everything else in
`django.conf.settings` stays global by design. Values are memoized per
(tenant, globals) and cleared by `clear_tenant_settings_cache()`; cache keys
for per-tenant computed values are prefixed `t:<pk>:` via
`tenants/caching.py: tenant_cache_key` so the shared cache cannot leak across
tenants.

## What is *not* tenant-scoped

Media files **are** tenant-scoped in multi-tenant mode: every protected
upload is stored under `<tenant slug>/…` and `/protected_media/` rejects a
path whose first segment is not the caller's tenant slug (platform
superusers stay unscoped). With `MULTI_TENANT_ENABLED` off — the self-hosted
mono-tenant default — paths and the login-only ACL are unchanged. See
[Media Storage](/specs/media-storage.md) for the layout contract and the
`migrate_media_to_tenant_dirs` migration command.

Static assets are global. URLs are not tenant-prefixed: the tenant is
always derived from the session, never from the hostname or path.

# See also

- [Tenants](/apps/tenants.md) — the code: models, middleware, views
- [Media Storage](/specs/media-storage.md) — the tenant folder contract
- [Multi-tenancy](https://cousinsmatter.com/en/multi-tenancy/) — enabling, family lifecycle, RLS setup recipe
- [Architecture](/architecture.md) — middleware order, settings selection
