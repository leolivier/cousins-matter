"""RLS policy tests (catalog assertions + behavior with the runtime role).

The catalog part runs on any PostgreSQL deployment. The behavior part needs
POSTGRES_RUNTIME_USER/PASSWORD configured and a dedicated throwaway database,
so it is skipped unless the env is set (see docs/multi-tenancy.md).
"""

from unittest.mock import patch

from django.db import connection
from django.test import SimpleTestCase, TestCase, override_settings, skipUnlessDBFeature

from tenants.models import Tenant
from tenants.rls import (
  TENANT_RLS_SPLIT_TABLES,
  TENANT_RLS_STRICT_TABLES,
  TENANT_RLS_TABLES,
  get_rls_state,
  reset_rls,
  restore_rls_state,
  runtime_role_sql,
  set_rls_bypass,
  set_rls_tenant,
)
from tenants.scoping import get_current_tenant, tenant_context


class RuntimeRoleSqlTests(SimpleTestCase):
  """The role bootstrap SQL only exists when the runtime role is configured."""

  @override_settings(POSTGRES_RUNTIME_USER=None, POSTGRES_RUNTIME_PASSWORD=None)
  def test_no_sql_without_configuration(self):
    self.assertEqual(runtime_role_sql(), [])

  @override_settings(POSTGRES_RUNTIME_USER="cm_app", POSTGRES_RUNTIME_PASSWORD="s3cret")
  def test_role_and_grants(self):
    forward_role, reverse_role = runtime_role_sql()[0]
    self.assertIn('CREATE ROLE "cm_app"', forward_role)
    self.assertIn("'s3cret'", forward_role)
    self.assertEqual(reverse_role, 'DROP ROLE IF EXISTS "cm_app";')
    grants = runtime_role_sql()[1][0]
    self.assertIn('GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO "cm_app"', grants)


@skipUnlessDBFeature("supports_transactions")
class RlsCatalogTests(TestCase):
  """Every tenant-scoped table has RLS enabled (never forced) + policies."""

  def test_rls_enabled_never_forced(self):
    if connection.vendor != "postgresql":
      self.skipTest("postgresql only")
    in_list = ", ".join(f"'{t}'" for t in TENANT_RLS_TABLES)
    with connection.cursor() as c:
      c.execute(f"SELECT relname, relrowsecurity, relforcerowsecurity FROM pg_class WHERE relname IN ({in_list})")
      rows = {r[0]: (r[1], r[2]) for r in c.fetchall()}
    for table in TENANT_RLS_STRICT_TABLES + TENANT_RLS_SPLIT_TABLES:
      self.assertIn(table, rows, table)
      self.assertTrue(rows[table][0], f"{table} must have RLS enabled")
      self.assertFalse(rows[table][1], f"{table} must NOT use FORCE (owner bypass is intended)")

  def test_policies_exist(self):
    if connection.vendor != "postgresql":
      self.skipTest("postgresql only")
    with connection.cursor() as c:
      c.execute("SELECT tablename, policyname FROM pg_policies WHERE schemaname='public'")
      policies = {(r[0], r[1]) for r in c.fetchall()}
    for table in TENANT_RLS_STRICT_TABLES:
      self.assertIn((table, "tenant_isolation"), policies)
    self.assertIn(("members_member", "tenant_read"), policies)
    self.assertIn(("members_member", "tenant_write"), policies)
    self.assertIn(("members_member", "tenant_update"), policies)
    self.assertIn(("members_member", "tenant_delete"), policies)


@override_settings(MULTI_TENANT_ENABLED=True, POSTGRES_RUNTIME_USER="cm_app", POSTGRES_RUNTIME_PASSWORD="secret")
class RlsStateTests(TestCase):
  def test_state_snapshot_roundtrip_restores_tenant_and_bypass(self):
    if connection.vendor != "postgresql":
      self.skipTest("postgresql only")
    try:
      reset_rls()
      before = get_rls_state()
      self.assertEqual(before, (None, False))
      set_rls_bypass(True)
      set_rls_tenant(7)
      self.assertEqual(get_rls_state(), (7, True))
      restore_rls_state(before)
      self.assertEqual(get_rls_state(), (None, False))
    finally:
      reset_rls()


class TenantContextRlsTests(SimpleTestCase):
  def test_nested_context_restores_previous_rls_state_instead_of_clearing_it(self):
    outer, inner = Tenant(pk=6, slug="outer"), Tenant(pk=1, slug="inner")
    with (
      patch("tenants.rls.get_rls_state", return_value=(6, False)) as get_state,
      patch("tenants.rls.restore_rls_state") as restore,
      patch("tenants.rls.set_rls_tenant") as set_tenant,
    ):
      with tenant_context(outer):
        with tenant_context(inner):
          self.assertEqual(get_current_tenant(), inner)
        self.assertEqual(get_current_tenant(), outer)
      self.assertEqual(get_state.call_count, 2)
      restore.assert_any_call((6, False))
      set_tenant.assert_any_call(6)
      set_tenant.assert_any_call(1)

  def test_context_restores_superuser_bypass(self):
    inner = Tenant(pk=1, slug="inner")
    with (
      patch("tenants.rls.get_rls_state", return_value=(None, True)),
      patch("tenants.rls.restore_rls_state") as restore,
      patch("tenants.rls.set_rls_tenant"),
    ):
      with tenant_context(inner):
        self.assertEqual(get_current_tenant(), inner)
      restore.assert_called_once_with((None, True))
