"""The delete_tenant command path must scope the RLS session.

The management UI runs as a superuser (RLS bypass), but the command connects as
the runtime role with no session tenant: without an explicit scope the member
DELETE silently removes nothing and the tenant cascade raises ProtectedError.
"""

from unittest.mock import patch

from django.test import TestCase

from tenants.models import Tenant
from tenants.services import delete_tenant


class DeleteTenantRlsScopingTests(TestCase):
  def test_delete_scopes_rls_to_the_tenant(self):
    tenant = Tenant.objects.create(name="Gone", slug="gone", is_active=False)
    tenant_pk = tenant.pk  # tenant.delete() resets the instance pk to None
    with patch("tenants.rls.set_rls_tenant") as set_tenant:
      delete_tenant(tenant)
    set_tenant.assert_called_once_with(tenant_pk)
    self.assertFalse(Tenant.objects.filter(pk=tenant_pk).exists())
