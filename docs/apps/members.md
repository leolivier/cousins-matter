---
type: App Reference
title: Members
description: The custom user model, families and addresses, managed members, invitations and registration links, CSV import/export, following
tags: ["app", "members"]
status: draft
stale_after: 2031-12-27
generated: { by: claude-code/deepseek-v4.1-flash, at: 2026-12-27T12:00:00Z }
---

# Members

`members` owns the custom Django user model and everything that revolves around
people: their profile, their family grouping, who manages whom, how they sign up
(invitation or self-service) and who follows them.

## The `Member` model

`Member` (members/models.py) extends `django.contrib.auth.models.AbstractUser`
and is declared as `AUTH_USER_MODEL = "members.Member"` (config/settings/base.py).
Always resolve it with `django.contrib.auth.get_user_model()`, never import it in
`settings.py`.

Fields that matter beyond `AbstractUser`:

- `role` — `Member.Role` text choices: `member` (default) and `admin`
  ("Tenant admin"). `Member.is_tenant_admin` is the property form; cross-tenant
  platform admins are plain `is_superuser`, not a role.
- `tenant` — non-editable FK to `tenants.Tenant`, `on_delete=PROTECT`
  (see [Tenants](/apps/tenants.md)).
- `member_manager` — self FK (`related_name="managed_members"`): the account that
  manages this (inactive) member. `get_manager()` returns the manager, or the
  member itself when it manages itself.
- `family` — FK to `Family` (below), plus `address` FK to `Address`.
- `birthdate`, `is_dead` / `deathdate`, `phone`, `website`, `avatar`,
  `description`, `hobbies`, `privacy_consent`. `description` (rich-text
  "Who I am") is rendered through the `sanitize` template filter in
  `members/member_detail.html`. `privacy_consent` is the GDPR
  consent: it belongs to the member themself — the checkbox only appears on
  forms where the member consents for themself (profile `EditProfileView`,
  registration, social signup), never when an admin creates or edits another
  member (a managed member is created with `privacy_consent=False`). Until it
  is True, the consent gate in
  [core middleware](/apps/core.md#middleware) redirects every request to the
  profile, where the member can check the box. The checkbox links to the
  platform privacy policy (`PRIVACY_URL`, the cmm-site RGPD page); families no
  longer own a `/about/privacy-policy/` page.
- `followers` — M2M to `"self"`, `symmetrical=False`,
  `related_name="following"`.
- `email_batch_frequency` — one of `FREQUENCY_NEVER`, `FREQUENCY_IMMEDIATE`
  (default), `FREQUENCY_HOURLY`, `FREQUENCY_DAILY`, `FREQUENCY_WEEKLY`,
  `FREQUENCY_MONTHLY`; consumed by the notification batcher
  (see [Core](/apps/core.md) and [Followers](/modules/followers.md)).

Username handling is unusual: `username` is redeclared with `unique=False` and
uniqueness becomes a `UniqueConstraint` on `(tenant, username)`
(`member_tenant_username_uniq`), so the same username may exist in two tenants —
username is therefore not a reliable identifier and never used to log in.
Email is the global login key: `member_email_uniq`
(`UniqueConstraint` on `Lower("email")`, empty emails excluded) makes it unique
across all tenants, and `member_active_needs_email` requires an email for every
active member — managed (inactive) members may stay email-less, but activating
one demands an email first (the CSV import keeps such members managed with a
warning instead of activating them).
Login is by email only: `EmailModelBackend` (members/auth_backends.py) resolves
candidates globally with `Member.unscoped.filter(email__iexact=...)`
(timing-attack safe) and is first in `AUTHENTICATION_BACKENDS`; `/members/login/`
is allauth's `LoginView` (`members/views/views_auth.py: MemberLoginView`) with
`ACCOUNT_LOGIN_METHODS = {"email"}`: its identifier field is `login` (an email)
and `MemberLoginForm` adds the project's inactive-account message.
`USERNAME_FIELD` stays `"username"` and
`REQUIRED_FIELDS = ["first_name", "last_name", "birthdate", "email"]`.

Model behaviour worth knowing:

- `save()` (members/models.py) assigns the tenant first —
  `get_current_tenant()` or, when none is active (management commands,
  `createsuperuser`, allauth signup), `Tenant.get_default()` — then runs
  `clean()`, then regenerates avatar thumbnails only when the avatar file
  actually changed (a login touching `last_login` must not rewrite files).
  When no tenant is active it also scopes the PostgreSQL RLS session to the
  member's own tenant (`set_rls_tenant`), so the anonymous writes — login's
  `last_login` (`/members/login/`, allauth and admin), password reset (Django
  and allauth), allauth email-confirmation activation (the `email_confirmed`
  signal receiver in `members/account.py`), allauth signup/social and
  `createsuperuser` — pass the `members_member` policies. A tenant-scoped
  request keeps the session `TenantMiddleware` set, so its RLS backstop still
  rejects cross-tenant writes.
- Avatar storage: `avatar_path` puts files at
  `MEDIA_ROOT/[<tenant slug>/]avatars/<file>` (tenant segment only in
  multi-tenant mode, via `tenants.storage.tenant_path`); the field accepts
  paths up to 1000 characters so the tenant prefix never overflows it; the mini avatar is
  written next to it as `mini_<file>` by the same `save()`.
- `avatar_url` / `avatar_mini_url` go through
  `core.utils.protected_media_url` (`/protected_media/…`), never the storage
  backend's own URL: a remote backend would answer a presigned URL that
  bypasses the login/tenant checks (and presigning mangles the mini key).
- `clean()` derives `is_dead`/`is_active` from `deathdate`, clears
  `member_manager` on active members, and assigns one to inactive members
  without one: the first active tenant admin of the member's tenant, falling
  back to any platform superuser (lookups use `unscoped` because `objects` is
  tenant-filtered).
- `delete()` removes the avatar files only after the row deletion succeeded.

`LoginTrace` (members/models.py) records login IP / user agent / geolocation;
it is populated by signal handlers in members/trace_login.py, imported for their
side effects by `MembersConfig.ready` (members/apps.py). The trace row is
written synchronously on login; the external ipapi.co lookup runs in the
`update_login_trace_geolocation` qcluster task and is cached for 24h in the
shared cache. `LOGIN_HISTORY_GEOLOCATION_ENABLED=False` skips that lookup
entirely (the trace is still recorded, without geolocation fields).

## Managers

`MemberManager` (members/managers.py) is tenant-aware:
`get_queryset()` filters by `tenants.scoping.get_current_tenant()` and is left
unfiltered when no tenant is active (anonymous requests, management commands,
platform superusers) so authentication lookups keep working. `Member.unscoped`
is the plain-manager escape hatch for explicit cross-tenant access.

- `create_member(...)` defaults `is_active=False` and resolves the tenant.
- `create_superuser(...)` forces `is_staff`, `is_superuser`, `role="admin"` and
  `tenant=Tenant.get_system()` — superusers live on the *system* tenant.
- `alive()` / `dead()` filter on `is_dead`.
- `fuzzy_search(query)` ranks members by pg_trgm word similarity
  (`TrigramWordSimilarity`, query aligned on the best fragment of the text, so
  short prefixes match long names), taking the best score between the
  concatenated name and the username.

## Family and Address

`Family` (members/models.py) is a named grouping with an optional `parent`
family (self FK). `Address` holds postal fields and is shared by members
through a nullable FK. Both inherit `tenants.scoping.TenantModel`, so they
carry a non-editable `tenant` FK, get a tenant-filtered `objects` manager and
an `unscoped` escape hatch, and auto-assign the current tenant on save —
the same isolation layer as every other content model
(see [Tenants](/apps/tenants.md)). Migrations 0019/0020/0021 add the column,
backfill it from the referencing members (duplicating rows several tenants
shared) and make it non-nullable — three migrations because PostgreSQL blocks
schema changes while the backfill's deferred FK triggers are pending. Both
have standard CRUD views plus HTMX modal variants
(members/views/views_family.py, members/views/views_address.py).

Caveat when adding a form/view over them: a `QuerySet` or `ModelForm` FK
field built at class-definition/import time captures the tenant *at import*
(none), so it stays unscoped. Build it per request/instance instead
(`get_queryset()`, or reset `field.queryset` in `__init__` — see
`MemberFormMixin.initialize_fields` and `FamilyUpdateForm`).

## Managed members

A *managed member* is an inactive `Member` whose `member_manager` is another
account: the manager fills the profile, then activates it.

- `CreateManagedMemberView` (members/views/views_member.py) creates the member;
  its `check_before_member_creation` gate (admin, or
  `allow_members_to_create_members`) is shared with the CSV import;
  `do_init_member` (members/services/members.py) forces `is_active=False` and
  sets `member_manager` to the logged-in user.
- `ManagedMembersView` + "Members I Manage" navbar entry (issue 545) lists the
  members whose `member_manager` is the logged-in user, with an Activate
  button for the inactive ones.
- `activate_member` → `do_activate_member` (members/services/members.py)
  refuses dead, already-active or email-less members, otherwise creates an
  unverified allauth `EmailAddress` (`members/account.py: ensure_unverified_email`)
  and sends its confirmation link (`EmailAddress.send_confirmation`); clicking
  it fires `email_confirmed`, which activates the member (`is_active=True`).
  Platform superusers and tenant admins activate immediately instead
  (`is_active=True`, manager cleared, no email) and get a verified primary
  `EmailAddress` (`ensure_verified_email`); the edit page shows the Activate
  button to the manager, tenant admins and superusers for inactive members
  only.

`manage.py fix_member_emails` (members/management/commands/) re-runs the
migration 0018 data checks — duplicate case-insensitive emails across tenants,
active members without email — and asks per record for the identity decision:
enter an email, or deactivate the member and assign a manager. Re-run until it
reports "Nothing to fix", then `migrate`.

## Invitations and registration links

`RegistrationLinkManager` (members/registration_link_manager.py, subclass of
`TokenManager`) builds one-time links signed with `salted_hmac` over
`SECRET_KEY` (salt `cousinsmatter.members.check_before_registry.TokenManager`),
valid for `MAX_REGISTRATION_AGE` (default 2 days, config/settings/base.py).
The payload is `"<tenant_id>:<email>:<name>"` when the invite is tenant-bound
and carries the invitee's name, so both the tenant and the name are covered by
the HMAC and cannot be swapped in the URL; without a name the payload is
byte-identical to legacy 2-segment links, so in-flight invitations stay valid.

Flow (members/views/views_registration.py):

1. `MemberInvitationView` (`members:invite`) — allowed to platform/tenant
   admins, or to anyone when `tenant_setting("allow_members_to_invite_members")`
   is on. Generates the tenant-bound link for the invitee's email and name
   (`RegistrationLinkManager.generate_link` with `request.user.tenant_id` and
   the form's `invited` name) and emails it.
2. `RegistrationCheckingView` (`members:register/<encoded_email>/<token>`) —
   verifies the link via `decrypt_link` (returns `(tenant_id, email, name)`),
   refuses logged-in or already-active members, stores
   `(invitation_token, invitation_email, invitation_tenant_id,
   invitation_name)` in the session and redirects to allauth's signup view
   (`/accounts/signup/`) with the email pre-filled; `MemberSignupForm` (an
   allauth `SignupForm` subclass configured as `ACCOUNT_FORMS["signup"]`)
   renders the member profile fields and reads the session invitation for the
   invitee's name. Signup is closed by `CustomAccountAdapter.is_open_for_signup`
   unless the session holds a valid signed invitation. On submit, an email
   identical to the invitation's means the mailbox is already proven: the
   member is saved with `is_active=True` and a verified primary `EmailAddress`
   and allauth logs them in; a changed email is saved **inactive** and allauth's
   mandatory email verification sends the `/accounts/confirm-email/<key>/`
   link, whose click activates the member via the `email_confirmed` signal.
   The allauth signup form builds its address/family querysets inside
   `tenant_context` for the invitation's tenant (default tenant for legacy
   links), so the dropdowns and validation never reach another family.
3. `TenantJoinRequestView` (`members:register_request`, plus `/<slug>/join/` as
   `tenant-join`) — captcha-protected self-service request routed to the
   matching family (see below).

Logging in (`members/forms.py: MemberLoginForm`, an allauth `LoginForm`
subclass) distinguishes an inactive member with valid credentials — *"This
account is not yet active. Please use the invitation link sent to you by
email"* — from a wrong password, which still gets the generic
invalid-credentials message (no user-enumeration leak). Email changes go
through allauth's `/accounts/email/` page (`ACCOUNT_CHANGE_EMAIL = True`):
the new address is confirmed by an allauth link, then replaces the old one;
the profile form no longer edits the email field and links to that page.
Admin/manager email edits vouch for the new address and sync a verified
`EmailAddress`.

Social login is wired through `CustomSocialAccountAdapter`
(members/adapter.py): `pre_social_login` validates the session invitation with
`RegistrationLinkManager.check_invitation`, then either links and activates the
existing inactive member (creating a verified `EmailAddress`) or allows
allauth to create the signup with `is_active=True` and the invitation's
`tenant_id` — no invitation, no signup. The invitation stays in session until
`MemberSocialSignupForm`/`save_user` consumes it so allauth's mandatory
verification sees the invited address as verified; a changed social email
stays inactive pending its confirmation link. `get_signup_form_initial_data`
also activates that invitation tenant (thread-local + RLS) before allauth
builds the signup form, so its address/family choices are scoped rather than
unscoped; the middleware resets both at the end of the request. Exception: an
already-active existing member (no `SocialAccount` yet) is connected via
`sociallogin.connect()` and logged in directly, without invitation or signup
form. Existing active members get a verified `EmailAddress` backfill
(migration `members.0023`) and every newly active member is synced, so allauth's
mandatory login stage does not block them.

The allauth signup page uses `members/templates/allauth/account/signup.html`
(profile fields + OAuth buttons); admin-facing create/edit/profile forms keep
`members/members/member_upsert.html` (authenticated views only).

## Join request (tenant-scoped)

Anonymous visitors request an invitation from a family page: `/<slug>/join/`
(`tenant-join`) resolves the family with `resolve_join_tenant`
(tenants/services.py), 404s unknown slugs, and emails the request to that
family's admins (`admin_or_superusers`) with a prefilled invitation link.
Submissions are throttled per IP (5/hour).
`/members/register/request` (`members:register_request`) is an alias resolving
to the default tenant; with `MULTI_TENANT_ENABLED=False` it is the only entry
point and behaves as before. The global invitation-request link is shown on
unscoped pages only when multi-tenancy is off; a family's own page links to
its `tenant-join` URL.

## CSV import / export

- Import: `CSVImportView` (members/views/views_import_export.py) gates both GET
  and POST in `dispatch` with `check_before_member_creation` (the same
  admin-or-`allow_members_to_create_members` rule as
  `CreateManagedMemberView`), then →
  `do_import_members_from_csv` (members/services/import_export.py) validates
  the header (`check_fields` against `ALL_FIELD_NAMES`, members/models.py) and
  dispatches **one Django-Q task per row** —
  `async_task("members.tasks.import_row", ...)`, grouped under a UUID. The
  `ImportContext` carries the importer's `tenant_id` into the worker, which has
  no request/middleware; `import_row` activates it with
  `tenant_context(Tenant(pk=context.tenant_id))` so the tenant manager and the
  RLS backstop resolve the importer's tenant (otherwise imported members fall
  back to the default tenant and RLS rejects the write). Progress is polled through
  `get_import_progress` (`count_group` / `result_group`) via the
  `import_progress` view. A header-only CSV (`rows_num == 0`) is
  intercepted in `CSVImportView.post` and reported as "Nothing to
  import"; `import_progress` guards the percentage against a zero total.
- Row handling helpers live in members/tasks.py: `manage_avatar`,
  `manage_family`, `get_valid_manager`, `handle_managed_by`, `update_address`,
  `create_member` / `update_member`. `manage_avatar` reads source images from
  the same tenant-prefixed avatars directory
  (`tenant_path(member, settings.AVATARS_DIR, filename)`) through
  `default_storage` (remote-storage compatible), then re-saves them on the
  member.
- Export: `select_members_to_export` → `export_members_to_csv` →
  `do_export_members_to_csv`. Filters are htmx dropdowns fed by the
  `select_name`/`select_city`/`select_family` views (htmx requests only,
  they return `members/common/select_options.html` fragments).

## Birthdays

`birthdays` / `include_birthdays` (members/views/views_birthday.py) call
`get_birthdays(ndays)` (members/services/members.py) with the tenant's
`birthday_days` setting. The queryset annotates each member's anniversary per
year covered by the window, so a range crossing New Year (e.g. late December
with the default 50 days) also lists early-January birthdays; Feb 29th maps to
Feb 28th in non-leap years.

## Following

`Member.followers` / `following` is the people-to-people graph.
`toggle_follow` (members/views/views_followers.py) → `do_toggle_follow`
(members/services/members.py) adds/removes the edge and emails the followed
member (`members/email/new_follower.html`). The view is POST-only (GET returns
405); the follow/unfollow button posts via HTMX (`HX-Redirect` back to the
profile for HTMX requests). Following of *content* (chat rooms, posts, ...) is
a separate generic mechanism documented in [Followers](/modules/followers.md).

## Permissions

Per-family roles are two-level by design: `Member.role == "admin"` administers
the member's own tenant, `is_superuser` administers every tenant. The shared
helpers (`is_platform_admin`, `is_tenant_admin`, `tenant_admins`,
`admin_or_superusers`) live in tenants/authz.py and are documented in
[Tenants](/apps/tenants.md). View-level checks (`_can_edit_member`) are in
members/views/views_member.py.

## Performance

`FamilyDetailView` selects `parent`; `MemberAdmin`, `FamilyAdmin` and `LoginTraceAdmin` use
`list_select_related` on their FK columns.

The members list's `member_sort` parameter is validated by the
`MEMBER_SORT_FIELDS` allowlist in `members/services/members.py` (same
pattern as genealogy's `PERSON_SORT_FIELDS`): unknown values fall back to
the default `last_name, first_name` ordering instead of raising `FieldError`.

# See also

- [Tenants](/apps/tenants.md) — the isolation boundary behind `Member.tenant`
- [Followers](/modules/followers.md) — generic follow/notification machinery
- [Core](/apps/core.md) — batched notification emails, protected media
- [Architecture](/architecture.md) — middleware order (TenantMiddleware, login required)
- [Features](https://cousinsmatter.com/en/features/) — member-facing feature tour
- [Settings](https://cousinsmatter.com/en/settings/) — `ALLOW_MEMBERS_TO_*` settings
