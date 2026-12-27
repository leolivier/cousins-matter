from datetime import date
from unittest.mock import patch
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.contrib.messages import get_messages
from ..models import Family, Person
from members.tests.tests_member_base import MemberTestCase


class PersonViewsTest(MemberTestCase):
  def setUp(self):
    super().setUp()
    self.client.login(username=self.superuser.email, password=self.superuser.password)
    self.person = Person.objects.create(
      first_name="Alice",
      last_name="Smith",
      sex="F",
      birth_date=date(1990, 1, 1),
    )

  # ── person_list ───────────────────────────────────────────────

  def test_person_list_get(self):
    response = self.client.get(reverse("genealogy:person_list"))
    self.assertEqual(response.status_code, 200)
    self.assertTemplateUsed(response, "genealogy/person_list.html")

  def test_person_list_search(self):
    response = self.client.get(reverse("genealogy:person_list"), {"q": "Alice"})
    self.assertEqual(response.status_code, 200)
    people = list(response.context["page"].object_list)
    self.assertIn(self.person, people)

  def test_person_list_search_by_last_name(self):
    response = self.client.get(reverse("genealogy:person_list"), {"q": "Smith"})
    self.assertEqual(response.status_code, 200)
    people = list(response.context["page"].object_list)
    self.assertIn(self.person, people)

  def test_person_list_search_no_match(self):
    response = self.client.get(reverse("genealogy:person_list"), {"q": "ZZZNotExist"})
    self.assertEqual(response.status_code, 200)
    people = list(response.context["page"].object_list)
    self.assertEqual(len(people), 0)

  def test_person_list_pagination(self):
    response = self.client.get(reverse("genealogy:person_list_page", args=[1]))
    self.assertEqual(response.status_code, 200)

  def test_person_list_htmx_uses_fragment_template(self):
    response = self.client.get(
      reverse("genealogy:person_list"),
      HTTP_HX_REQUEST="true",
    )
    self.assertEqual(response.status_code, 200)
    self.assertTemplateUsed(response, "person_list_table")

  def test_person_list_page_out_of_bounds_redirects(self):
    response = self.client.get(reverse("genealogy:person_list_page", args=[9999]))
    self.assertEqual(response.status_code, 302)

  def _make_sortable_people(self):
    Person.objects.create(first_name="Bob", last_name="Anderson", birth_date=date(2000, 1, 1))
    Person.objects.create(first_name="Carol", last_name="Brown", birth_date=date(1980, 1, 1))

  def test_person_list_default_sort_is_name_asc(self):
    self._make_sortable_people()
    response = self.client.get(reverse("genealogy:person_list"))
    self.assertEqual(response.status_code, 200)
    last_names = [p.last_name for p in response.context["page"].object_list]
    self.assertEqual(last_names, sorted(last_names))
    self.assertEqual(response.context["sort"], "name")
    self.assertEqual(response.context["dir"], "asc")

  def test_person_list_sort_by_name_desc(self):
    self._make_sortable_people()
    response = self.client.get(reverse("genealogy:person_list"), {"sort": "name", "dir": "desc"})
    self.assertEqual(response.status_code, 200)
    last_names = [p.last_name for p in response.context["page"].object_list]
    self.assertEqual(last_names, sorted(last_names, reverse=True))
    self.assertEqual(response.context["sort"], "name")
    self.assertEqual(response.context["dir"], "desc")

  def test_person_list_sort_by_birth_date(self):
    self._make_sortable_people()
    response = self.client.get(reverse("genealogy:person_list"), {"sort": "birth_date", "dir": "asc"})
    self.assertEqual(response.status_code, 200)
    dates = [p.birth_date for p in response.context["page"].object_list]
    self.assertEqual(dates, sorted(dates))
    self.assertEqual(response.context["sort"], "birth_date")

  def test_person_list_invalid_sort_falls_back_to_default(self):
    self._make_sortable_people()
    # An unknown sort value must not crash nor leak into order_by (injection guard).
    response = self.client.get(reverse("genealogy:person_list"), {"sort": "bogus;DROP TABLE"})
    self.assertEqual(response.status_code, 200)
    self.assertEqual(response.context["sort"], "name")

  def test_person_list_invalid_dir_falls_back_to_asc(self):
    response = self.client.get(reverse("genealogy:person_list"), {"sort": "name", "dir": "sideways"})
    self.assertEqual(response.status_code, 200)
    self.assertEqual(response.context["dir"], "asc")

  # ── person_detail ─────────────────────────────────────────────

  def test_person_detail(self):
    response = self.client.get(reverse("genealogy:person_detail", args=[self.person.pk]))
    self.assertEqual(response.status_code, 200)
    self.assertTemplateUsed(response, "genealogy/person_detail.html")
    self.assertEqual(response.context["person"], self.person)

  def test_person_detail_404(self):
    response = self.client.get(reverse("genealogy:person_detail", args=[99999]))
    self.assertEqual(response.status_code, 404)

  # ── person_create ─────────────────────────────────────────────

  def test_person_create_get(self):
    response = self.client.get(reverse("genealogy:person_create"))
    self.assertEqual(response.status_code, 200)
    self.assertTemplateUsed(response, "genealogy/person_form.html")
    self.assertIn("form", response.context)

  @patch("genealogy.views.views_person.clear_genealogy_caches")
  def test_person_create_post_valid(self, mock_clear):
    data = {
      "first_name": "Bob",
      "last_name": "Jones",
      "sex": "M",
      "birth_date": "",
      "birth_place": "",
      "death_date": "",
      "death_place": "",
      "notes": "",
    }
    response = self.client.post(reverse("genealogy:person_create"), data, follow=True)
    self.assertEqual(response.status_code, 200)
    self.assertTrue(Person.objects.filter(first_name="Bob", last_name="Jones").exists())
    msgs = [str(m) for m in get_messages(response.wsgi_request)]
    self.assertTrue(len(msgs) > 0)
    mock_clear.assert_called_once()

  def test_person_create_post_invalid(self):
    data = {"first_name": "", "last_name": ""}  # required fields missing
    response = self.client.post(reverse("genealogy:person_create"), data)
    self.assertEqual(response.status_code, 200)
    self.assertTemplateUsed(response, "genealogy/person_form.html")
    self.assertTrue(response.context["form"].errors)

  # ── person_update ─────────────────────────────────────────────

  def test_person_update_get(self):
    response = self.client.get(reverse("genealogy:person_update", args=[self.person.pk]))
    self.assertEqual(response.status_code, 200)
    self.assertTemplateUsed(response, "genealogy/person_form.html")
    form = response.context["form"]
    self.assertEqual(form.instance, self.person)

  @patch("genealogy.views.views_person.clear_genealogy_caches")
  def test_person_update_post_valid(self, mock_clear):
    data = {
      "first_name": "Alice",
      "last_name": "Johnson",
      "sex": "F",
      "birth_date": "1990-01-01",
      "birth_place": "Paris",
      "death_date": "",
      "death_place": "",
      "notes": "Updated",
    }
    response = self.client.post(reverse("genealogy:person_update", args=[self.person.pk]), data, follow=True)
    self.assertEqual(response.status_code, 200)
    self.person.refresh_from_db()
    self.assertEqual(self.person.last_name, "Johnson")
    self.assertEqual(self.person.birth_place, "Paris")
    msgs = [str(m) for m in get_messages(response.wsgi_request)]
    self.assertTrue(len(msgs) > 0)
    mock_clear.assert_called_once()

  def test_person_update_post_invalid(self):
    data = {
      "first_name": "",
      "last_name": "",
      "sex": "F",
    }
    response = self.client.post(reverse("genealogy:person_update", args=[self.person.pk]), data)
    self.assertEqual(response.status_code, 200)
    self.assertTrue(response.context["form"].errors)

  def test_person_update_404(self):
    response = self.client.get(reverse("genealogy:person_update", args=[99999]))
    self.assertEqual(response.status_code, 404)

  # ── person_delete ─────────────────────────────────────────────

  def test_person_delete_get(self):
    response = self.client.get(reverse("genealogy:person_delete", args=[self.person.pk]))
    self.assertEqual(response.status_code, 200)
    self.assertTemplateUsed(response, "genealogy/person_confirm_delete.html")
    self.assertEqual(response.context["person"], self.person)

  @patch("genealogy.views.views_person.clear_genealogy_caches")
  def test_person_delete_post(self, mock_clear):
    pk = self.person.pk
    response = self.client.post(reverse("genealogy:person_delete", args=[pk]), follow=True)
    self.assertEqual(response.status_code, 200)
    self.assertFalse(Person.objects.filter(pk=pk).exists())
    msgs = [str(m) for m in get_messages(response.wsgi_request)]
    self.assertTrue(len(msgs) > 0)
    mock_clear.assert_called_once()

  def test_person_delete_404(self):
    response = self.client.get(reverse("genealogy:person_delete", args=[99999]))
    self.assertEqual(response.status_code, 404)

  # ── query counts ──────────────────────────────────────────────

  def _detail_query_count(self, person):
    with CaptureQueriesContext(connection) as ctx:
      response = self.client.get(reverse("genealogy:person_detail", args=[person.pk]))
    self.assertEqual(response.status_code, 200)
    return len(ctx)

  def test_person_detail_queries_do_not_scale_with_unions(self):
    """get_partners() consumes the prefetched unions+partners; the detail page must not
    re-query partners per union. Two persons with unions (1 vs 4) trigger the same
    prefetch queries, so their render query counts must be equal."""
    one_union = Person.objects.create(first_name="Onemade", last_name="Smith", sex="F", birth_date=date(1990, 1, 1))
    four_unions = Person.objects.create(first_name="Fourmade", last_name="Smith", sex="F", birth_date=date(1990, 1, 1))
    spouse1 = Person.objects.create(first_name="Spouse", last_name="Smith", sex="M", birth_date=date(1989, 1, 1))
    Family.objects.create(partner1=one_union, partner2=spouse1, union_type="MARR")
    for i in range(4):
      partner = Person.objects.create(first_name=f"Bob{i}", last_name="Smith", sex="M", birth_date=date(1989, 1, 1))
      Family.objects.create(partner1=four_unions, partner2=partner, union_type="MARR")
    self.assertEqual(self._detail_query_count(four_unions), self._detail_query_count(one_union))
