"""PostgreSQL row-level security wiring (defense-in-depth backstop).

The ORM tenant scoping (TenantManager / TenantMiddleware) is the primary
isolation layer; these policies are the database backstop for the runtime
(non-owner) role created by migration ``tenants.0003_rls``:

* pure TenantModel tables (galleries, chat) get a strict ``FOR ALL`` policy —
  rows outside ``app.current_tenant_id`` are invisible AND unwritable;
* ``members_member`` gets split policies: permissive SELECT (login-by-email
  and cross-tenant admin lookups legitimately read before a tenant is known)
  but hard-scoped INSERT/UPDATE/DELETE;
* ``app.bypass = 'on'`` lets platform superusers administer cross-tenant.

The table owner (used for migrations) always bypasses RLS — never FORCE.
"""

import re

from django.conf import settings

# Tables carrying a tenant_id column that get RLS policies. Extend this list
# when converting an app to TenantModel (rollout complete).
TENANT_RLS_TABLES: list[str] = [
  "members_member",
  "galleries_gallery",
  "galleries_photo",
  "chat_chatroom",
  "chat_chatmessage",
  "troves_trove",
  "forum_message",
  "forum_post",
  "forum_comment",
  "classified_ads_classifiedad",
  "classified_ads_adphoto",
  "polls_poll",
  "polls_question",
  "polls_pollanswer",
  "polls_yesnoanswer",
  "polls_textanswer",
  "polls_datetimeanswer",
  "polls_choiceanswer",
  "polls_multichoiceanswer",
  "genealogy_person",
  "genealogy_family",
  "pages_flatpage",
  "tenants_tenantexport",
]
# Strict FOR ALL policy (read AND write scoped to the session tenant).
TENANT_RLS_STRICT_TABLES: list[str] = [
  "galleries_gallery",
  "galleries_photo",
  "chat_chatroom",
  "chat_chatmessage",
  "troves_trove",
  "forum_message",
  "forum_post",
  "forum_comment",
  "classified_ads_classifiedad",
  "classified_ads_adphoto",
  "polls_poll",
  "polls_question",
  "polls_pollanswer",
  "polls_yesnoanswer",
  "polls_textanswer",
  "polls_datetimeanswer",
  "polls_choiceanswer",
  "polls_multichoiceanswer",
  "genealogy_person",
  "genealogy_family",
  "pages_flatpage",
  "tenants_tenantexport",
]
# Split policies: permissive SELECT + scoped writes.
TENANT_RLS_SPLIT_TABLES: list[str] = [
  "members_member",
]

_TENANT_PREDICATE = (
  "(tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::int OR current_setting('app.bypass', true) = 'on')"
)

_IDENTIFIER_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def qi(identifier: str) -> str:
  """Validate + quote a PostgreSQL identifier (table/schema/role name).

  Raises early on anything that is not a plain [A-Za-z_][A-Za-z0-9_]* token,
  rather than emitting broken/dangerous SQL.
  """
  if not _IDENTIFIER_RE.match(identifier):
    raise ValueError(f"Refusing to quote suspicious identifier: {identifier!r}")
  return f'"{identifier}"'


def ql(value: str) -> str:
  """Quote a literal for embedding in DDL (no bind parameters there)."""
  return "'" + value.replace("'", "''") + "'"


def runtime_role_sql() -> list[tuple[str, str | None]]:
  """Return ``(forward, reverse)`` DDL that (re)creates the runtime role.

  Must run on an owner connection: it creates the role and its DML grants.
  Returns nothing when the role is not fully configured (without a password it
  cannot log in, so the app keeps connecting as the owner). Shared by migration
  ``tenants.0003_rls`` and :func:`ensure_runtime_role`.
  """
  runtime_user = getattr(settings, "POSTGRES_RUNTIME_USER", None) or ""
  runtime_password = getattr(settings, "POSTGRES_RUNTIME_PASSWORD", None) or ""
  if not (runtime_user and runtime_password):
    return []
  user_ident = qi(runtime_user)
  owner_ident = qi(settings.DATABASES["default"].get("USER", "cousinsmatter"))
  grants = f"""
      GRANT USAGE ON SCHEMA public TO {user_ident};
      GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO {user_ident};
      GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO {user_ident};
      ALTER DEFAULT PRIVILEGES IN SCHEMA public FOR ROLE {owner_ident}
        GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO {user_ident};
      ALTER DEFAULT PRIVILEGES IN SCHEMA public FOR ROLE {owner_ident}
        GRANT USAGE, SELECT ON SEQUENCES TO {user_ident};
  """
  return [
    (
      f"""
      DO $$
      BEGIN
        IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = {ql(runtime_user)}) THEN
          CREATE ROLE {user_ident} LOGIN PASSWORD {ql(runtime_password)} NOSUPERUSER NOCREATEDB NOCREATEROLE;
        ELSE
          ALTER ROLE {user_ident} LOGIN PASSWORD {ql(runtime_password)} NOSUPERUSER NOCREATEDB NOCREATEROLE;
        END IF;
      END
      $$;
      """,  # nosec B608 -- identifiers validated by qi(), literals escaped by ql()
      f"DROP ROLE IF EXISTS {user_ident};",
    ),
    (grants, f"REVOKE ALL ON SCHEMA public FROM {user_ident};"),
  ]


def ensure_runtime_role(*, using: str = "default") -> None:
  """Create/refresh the runtime role and its DML grants (idempotent).

  Runs on every ``migrate`` through the post_migrate hook, so enabling RLS on
  a database whose migration ``0003_rls`` is already applied still creates the
  role. The connection must be the owner's (init runs with POSTGRES_AS_OWNER).
  """
  from django.db import connections

  connection = connections[using]
  if connection.vendor != "postgresql":
    return
  for forward, _reverse in runtime_role_sql():
    with connection.cursor() as cursor:
      cursor.execute(forward)


def strict_policy_sql(table: str) -> tuple[str, str]:
  """Return ``(forward, reverse)`` DDL for the strict ``FOR ALL`` tenant policy.

  Shared by the RLS migrations (``tenants.0003_rls`` and the per-app
  hardening ones extending coverage to newly converted apps).
  """
  ident = qi(table)
  return (
    f"""
ALTER TABLE {ident} ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tenant_isolation ON {ident};
CREATE POLICY tenant_isolation ON {ident} FOR ALL
  USING {_TENANT_PREDICATE}
  WITH CHECK {_TENANT_PREDICATE};
""",
    f"""
DROP POLICY IF EXISTS tenant_isolation ON {ident};
ALTER TABLE {ident} DISABLE ROW LEVEL SECURITY;
""",
  )


def rls_enabled() -> bool:
  """Whether the runtime RLS session wiring should run."""
  return bool(
    getattr(settings, "MULTI_TENANT_ENABLED", False)
    and getattr(settings, "POSTGRES_RUNTIME_USER", None)
    and getattr(settings, "POSTGRES_RUNTIME_PASSWORD", None)
    and settings.DATABASES.get("default", {}).get("ENGINE", "").endswith("postgresql")
  )


def set_rls_tenant(tenant_id) -> None:
  """Set the session tenant for RLS policies (no-op when RLS is off)."""
  if not rls_enabled() or tenant_id is None:
    return
  from django.db import connection

  with connection.cursor() as cursor:
    cursor.execute("SET app.current_tenant_id = %s", [str(int(tenant_id))])


def set_rls_bypass(on: bool) -> None:
  """Escape hatch for platform superusers (no-op when RLS is off)."""
  if not rls_enabled():
    return
  from django.db import connection

  with connection.cursor() as cursor:
    cursor.execute("SET app.bypass = %s", ["on" if on else "off"])


def get_rls_state() -> tuple[int | None, bool] | None:
  """Snapshot the session's RLS scope (tenant id and bypass flag), or None when RLS is off."""
  if not rls_enabled():
    return None
  from django.db import connection

  with connection.cursor() as cursor:
    cursor.execute(
      "SELECT NULLIF(current_setting('app.current_tenant_id', true), ''), "
      "COALESCE(current_setting('app.bypass', true), '') = 'on'"
    )
    tenant_id, bypass = cursor.fetchone()
  return (int(tenant_id) if tenant_id else None, bool(bypass))


def restore_rls_state(state: tuple[int | None, bool] | None) -> None:
  """Restore a scope saved by ``get_rls_state`` (clears both when state is None)."""
  if not rls_enabled():
    return
  from django.db import connection

  tenant_id, bypass = state if state is not None else (None, False)
  with connection.cursor() as cursor:
    if tenant_id is None:
      cursor.execute("RESET app.current_tenant_id")
    else:
      cursor.execute("SET app.current_tenant_id = %s", [str(tenant_id)])
    cursor.execute("SET app.bypass = %s", ["on" if bypass else "off"])


def reset_rls() -> None:
  """Clear the RLS session variables (pooled connections must not leak them)."""
  if not rls_enabled():
    return
  from django.db import connection

  with connection.cursor() as cursor:
    cursor.execute("RESET app.current_tenant_id")
    cursor.execute("RESET app.bypass")
