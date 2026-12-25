"""Tenant-isolation tests genealogy (TenantModel).

Proves ``Person``/``Family`` honor the tenant-scoped manager — including
per-tenant ``gedcom_id`` uniqueness (two tenants may each import a GEDCOM
using ``@I1@``) — plus tenant derivation from the family partners,
``unscoped`` escape hatch, default-tenant fallback.
"""

from django.core.cache import cache
from django.db import IntegrityError, transaction
from django.test import TestCase
from django.urls import reverse

from genealogy.models import Family, Person
from genealogy.tests.factories import FamilyFactory, PersonFactory
from members.models import Member
from tenants.models import Tenant
from tenants.scoping import set_current_tenant, tenant_context


def _make_member(tenant, username):
  with tenant_context(tenant):
    return Member.objects.create_member(
      username=username,
      password="pw-12345-Aa",
      email=f"{username}@example.com",
      first_name=username,
      last_name="x",
      is_active=True,
      privacy_consent=True,
    )


class GenealogyTenantIsolationTests(TestCase):
  @classmethod
  def setUpTestData(cls):
    cls.tenant_a = Tenant.objects.create(name="A", slug="t-gen-a")
    cls.tenant_b = Tenant.objects.create(name="B", slug="t-gen-b")
    cls.person_a = PersonFactory(tenant=cls.tenant_a, member=None, gedcom_id="@I1@")
    cls.person_b = PersonFactory(tenant=cls.tenant_b, member=None, gedcom_id="@I1@")
    # tenant flows up: a family belongs to its partners' tenant
    cls.family_a = FamilyFactory(partner1=cls.person_a)
    cls.family_b = FamilyFactory(partner1=cls.person_b)

  def setUp(self):
    set_current_tenant(None)

  def tearDown(self):
    set_current_tenant(None)

  def test_queryset_isolation(self):
    with tenant_context(self.tenant_a):
      self.assertNotIn(self.person_b.id, set(Person.objects.values_list("id", flat=True)))
      self.assertNotIn(self.family_b.id, set(Family.objects.values_list("id", flat=True)))
    with tenant_context(self.tenant_b):
      self.assertNotIn(self.person_a.id, set(Person.objects.values_list("id", flat=True)))
      self.assertNotIn(self.family_a.id, set(Family.objects.values_list("id", flat=True)))

  def test_tenant_assignment(self):
    self.assertEqual(self.person_a.tenant_id, self.tenant_a.id)
    self.assertEqual(self.family_a.tenant_id, self.tenant_a.id)
    self.assertEqual(self.family_a.partner1.tenant_id, self.tenant_a.id)

  def test_gedcom_id_unique_per_tenant(self):
    # Same GEDCOM id in two tenants is fine…
    self.assertEqual(self.person_a.gedcom_id, self.person_b.gedcom_id)
    # …but a duplicate inside one tenant is rejected by the constraint.
    with self.assertRaises(IntegrityError), transaction.atomic():
      PersonFactory(tenant=self.tenant_a, member=None, gedcom_id="@I1@")

  def test_unscoped(self):
    unscoped = set(Person.unscoped.values_list("id", flat=True))
    self.assertIn(self.person_a.id, unscoped)
    self.assertIn(self.person_b.id, unscoped)

  def test_save_without_tenant_falls_back_to_default(self):
    p = PersonFactory.build(tenant=None, member=None)
    p.save()
    self.assertEqual(p.tenant.slug, Tenant.get_default().slug)


class GenealogyFamilyChartCacheIsolationTests(TestCase):
  @classmethod
  def setUpTestData(cls):
    cls.tenant_a = Tenant.objects.create(name="CacheA", slug="t-gen-cache-a")
    cls.tenant_b = Tenant.objects.create(name="CacheB", slug="t-gen-cache-b")
    cls.member_a = _make_member(cls.tenant_a, "gen_cache_a")
    cls.member_b = _make_member(cls.tenant_b, "gen_cache_b")
    cls.person_a = PersonFactory(tenant=cls.tenant_a, member=None, first_name="Alice")
    cls.person_b = PersonFactory(tenant=cls.tenant_b, member=None, first_name="Bob")

  def setUp(self):
    set_current_tenant(None)
    cache.clear()

  def tearDown(self):
    set_current_tenant(None)
    cache.clear()

  def _chart(self, member, main_person_id):
    self.client.force_login(member)
    return self.client.get(reverse("genealogy:family_chart_data"), {"main_person_id": main_person_id})

  def test_chart_cache_is_not_shared_across_tenants(self):
    # Tenant A caches its chart for person_a.id
    data_a = self._chart(self.member_a, self.person_a.id).json()
    self.assertIn(str(self.person_a.id), [item["id"] for item in data_a])
    # Tenant B asking for the same id must get nothing from A's cache
    data_b_for_a = self._chart(self.member_b, self.person_a.id).json()
    self.assertEqual(data_b_for_a, [])
    # Tenant B's own chart still works
    data_b = self._chart(self.member_b, self.person_b.id).json()
    self.assertIn(str(self.person_b.id), [item["id"] for item in data_b])
    self.assertNotIn(str(self.person_a.id), [item["id"] for item in data_b])
