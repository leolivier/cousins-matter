from datetime import date

from django.urls import reverse

from members.models import Member
from members.tests.tests_member_base import MemberTestCase, get_new_member_data

from ..models import Family, Person


class GenealogyPermissionTests(MemberTestCase):
  def setUp(self):
    super().setUp()
    self.person = Person.objects.create(first_name="Alice", last_name="Smith", sex="F", birth_date=date(1990, 1, 1))
    self.other = Person.objects.create(first_name="Bob", last_name="Jones", sex="M", birth_date=date(1988, 5, 15))
    self.family = Family.objects.create(partner1=self.person, partner2=self.other, union_type="MARR")
    self.person_data = {"first_name": "New", "last_name": "Person", "sex": "M"}
    self.family_data = {
      "partner1": self.person.pk,
      "partner2": self.other.pk,
      "union_type": "CIVI",
      "union_date": "",
      "union_place": "",
      "separation_date": "",
    }

  def _destructive_requests(self):
    return [
      ("get", reverse("genealogy:person_create"), None),
      ("post", reverse("genealogy:person_create"), self.person_data),
      ("get", reverse("genealogy:person_update", args=[self.person.pk]), None),
      ("post", reverse("genealogy:person_update", args=[self.person.pk]), self.person_data),
      ("get", reverse("genealogy:person_delete", args=[self.person.pk]), None),
      ("post", reverse("genealogy:person_delete", args=[self.person.pk]), {}),
      ("get", reverse("genealogy:family_create"), None),
      ("post", reverse("genealogy:family_create"), self.family_data),
      ("get", reverse("genealogy:family_update", args=[self.family.pk]), None),
      ("post", reverse("genealogy:family_update", args=[self.family.pk]), self.family_data),
      ("get", reverse("genealogy:family_delete", args=[self.family.pk]), None),
      ("post", reverse("genealogy:family_delete", args=[self.family.pk]), {}),
      ("get", reverse("genealogy:import_gedcom"), None),
      ("post", reverse("genealogy:import_gedcom"), {}),
    ]

  def test_regular_member_forbidden_on_destructive_views(self):
    for method, url, data in self._destructive_requests():
      with self.subTest(method=method, url=url):
        response = getattr(self.client, method)(url, data)
        self.assertEqual(response.status_code, 403)
    self.assertTrue(Person.objects.filter(pk=self.person.pk).exists())
    self.assertTrue(Family.objects.filter(pk=self.family.pk).exists())
    self.assertEqual(Person.objects.filter(first_name="New").count(), 0)

  def test_regular_member_can_read_and_buttons_are_hidden(self):
    for name, args in [
      ("genealogy:person_list", []),
      ("genealogy:person_detail", [self.person.pk]),
      ("genealogy:family_list", []),
      ("genealogy:dashboard", []),
    ]:
      with self.subTest(name=name):
        response = self.client.get(reverse(name, args=args))
        self.assertEqual(response.status_code, 200)
    response = self.client.get(reverse("genealogy:person_list"))
    self.assertNotContains(response, reverse("genealogy:person_create"))
    response = self.client.get(reverse("genealogy:dashboard"))
    self.assertNotContains(response, reverse("genealogy:import_gedcom"))

  def test_tenant_admin_allowed_and_sees_buttons(self):
    admin_data = get_new_member_data(prefix="genealogy-admin-")
    admin_data["role"] = Member.Role.ADMIN
    admin = self.create_member(admin_data, is_active=True)
    self.client.login(username=admin.email, password=admin.password)
    for method, url, data in self._destructive_requests():
      if method == "post" and "delete" in url:
        continue
      with self.subTest(method=method, url=url):
        response = getattr(self.client, method)(url, data)
        self.assertNotEqual(response.status_code, 403)
    response = self.client.get(reverse("genealogy:person_list"))
    self.assertContains(response, reverse("genealogy:person_create"))
    response = self.client.get(reverse("genealogy:dashboard"))
    self.assertContains(response, reverse("genealogy:import_gedcom"))
