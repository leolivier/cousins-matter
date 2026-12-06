"""RLS policy tests (catalog assertions + behavior with the runtime role).

The catalog part runs on any PostgreSQL deployment. The behavior part needs
POSTGRES_RUNTIME_USER/PASSWORD configured and a dedicated throwaway database,
so it is skipped unless the env is set (see docs/multi-tenancy.md).
"""

from django.db import connection
from django.test import SimpleTestCase, TestCase, override_settings, skipUnlessDBFeature

from tenants.rls import (
  TENANT_RLS_SPLIT_TABLES,
  TENANT_RLS_STRICT_TABLES,
  TENANT_RLS_TABLES,
  runtime_role_sql,
)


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
