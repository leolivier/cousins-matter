import re
import os

from django.conf import settings
from django.core.files.storage import default_storage
from django.db import transaction
from django.test import TestCase
from django.urls import reverse
from django.db.utils import IntegrityError
from django.utils.formats import localize
from django.utils.translation import gettext as _
from django.contrib.auth import get_user_model
from django.core import mail
from ..account import ensure_verified_email
from ..views.views_member import EditProfileView, MemberDetailView
from ..models import Member
from .tests_member_base import (
  MemberTestCaseMixin,
  MemberTestCase,
  modify_member_data,
  get_new_member_data,
  get_fake_request,
  today_minus,
)
from tenants.models import Tenant


class UsersManagersTests(TestCase):
  def test_create_member(self):
    UserModel = get_user_model()
    self.assertEqual(UserModel, Member)
    member = UserModel.objects.create_member(
      username="foobar",
      email="normal@member.com",
      password="foo",
      first_name="foo",
      last_name="bar",
      privacy_consent=True,
    )
    self.assertEqual(member.email, "normal@member.com")
    self.assertFalse(member.is_active)
    self.assertFalse(member.is_staff)
    self.assertFalse(member.is_superuser)
    self.assertEqual(member.first_name, "foo")
    self.assertEqual(member.last_name, "bar")
    with self.assertRaises(TypeError):
      UserModel.objects.create_member()
    with self.assertRaises(TypeError):
      UserModel.objects.create_member(username="")
    with self.assertRaises(ValueError):
      UserModel.objects.create_member(
        username="",
        email="normal@member.com",
        password="foo",
        first_name="foo",
        last_name="bar",
      )
    # with self.assertRaises(ValueError):
    #     UserModel.objects.create_member(username="**+//", email="normal@member.com", password="foo",
    #                                     first_name='foo', last_name='bar')

  def test_create_superuser(self):
    UserModel = get_user_model()
    admin_user = UserModel.objects.create_superuser(
      username="superuser",
      email="super@member.com",
      password="foo",
      first_name="foo",
      last_name="bar",
      privacy_consent=True,
    )
    self.assertEqual(admin_user.email, "super@member.com")
    self.assertTrue(admin_user.is_active)
    self.assertTrue(admin_user.is_staff)
    self.assertTrue(admin_user.is_superuser)
    with self.assertRaises(ValueError):
      UserModel.objects.create_superuser(
        username="superuser",
        email="super@member.com",
        password="foo",
        is_superuser=False,
        first_name="foo",
        last_name="bar",
      )


class MemberViewTestMixin:
  def create_member_by_view(self, member_data=None):
    """creates and returns a new member through the UI using provided member data.
    Compared to create_member directly to DB, created users are supposed to be managed
    """
    member_data = member_data or get_new_member_data()
    response = self.client.post(reverse("members:create"), member_data, follow=True)
    self.assertEqual(response.status_code, 200)
    new_member = Member.objects.filter(username=member_data["username"]).first()
    self.assertIsNotNone(new_member)
    self.assertFalse(new_member.is_active)
    self.assertEqual(new_member.member_manager, self.member)
    self.created_members.append(new_member)
    return new_member


class MemberCreateTest(MemberViewTestMixin, MemberTestCase):
  def test_create_member_with_same_username(self):
    with self.assertRaises(IntegrityError):
      with transaction.atomic():
        Member.objects.create(username=self.member.username)

  def test_create_managed_member_in_view(self):
    prev_number = Member.objects.count()
    managed = self.create_member_by_view()
    new_number = Member.objects.count()
    # a new member has been created
    self.assertEqual(new_number, prev_number + 1)
    # managed is managed by the creating member
    self.assertEqual(managed.member_manager, self.member)

  def test_create_member_view_has_no_oauth_ui(self):
    # the test settings register a google provider with a dummy app, so the
    # OAuth buttons would render if the template gating regressed
    response = self.client.get(reverse("members:create"))
    self.assertNotContains(response, "/accounts/google/login/")


class MemberDeleteTest(MemberTestCaseMixin, TestCase):
  def test_delete_member(self):
    member = self.create_member()
    member.delete()
    self.assertEqual(Member.objects.filter(id=member.id).count(), 0)
    self.assertEqual(Member.objects.filter(username=member.username).count(), 0)


class MemberDeleteTestByView(MemberViewTestMixin, MemberTestCase):
  def test_delete_member_by_view(self):
    member = self.create_member_by_view()
    response = self.client.post(reverse("members:delete", args=[member.username]), HTTP_HX_REQUEST="true", follow=True)
    self.assertEqual(response.status_code, 200)
    self.assertEqual(Member.objects.filter(id=member.id).count(), 0)
    self.assertEqual(Member.objects.filter(username=member.username).count(), 0)


class MemberProfileViewTest(MemberTestCase):
  def test_member_profile_view(self):
    profile_url = reverse("members:profile")
    response = self.client.get(profile_url)
    # self.print_response(response)
    self.assertTemplateUsed(response, "members/members/member_upsert.html")
    self.assertIs(response.resolver_match.func.view_class, EditProfileView)

    self.assertContains(
      response,
      f"""<input type="text" name="username" value="{self.member.username}"
                      maxlength="150" class="input" required aria-describedby="id_username_helptext"
                      id="id_username">""",
      html=True,
    )
    self.assertContains(
      response,
      f"""<input type="text" name="first_name" value="{self.member.first_name}"
                      maxlength="150" class="input" id="id_first_name" required>""",
      html=True,
    )
    self.assertContains(
      response,
      f"""<input type="text" name="last_name" value="{self.member.last_name}"
                      maxlength="150" class="input" id="id_last_name" required>""",
      html=True,
    )

    self.assertTrue(self.member.is_active)
    self.assertIsNone(self.member.member_manager)
    self.assertNotContains(response, 'name="email"')
    self.assertContains(response, reverse("account_email"))
    old_email = self.member.email
    new_data = modify_member_data(self.member)
    response = self.client.post(profile_url, new_data, follow=True)
    # print(vars(response))

    self.assertEqual(response.status_code, 200)
    self.member.refresh_from_db()
    self.assertEqual(self.member.first_name, new_data["first_name"])
    self.assertEqual(self.member.phone, new_data["phone"])
    self.assertEqual(self.member.birthdate, new_data["birthdate"])
    # email changes go through allauth's /accounts/email/ flow
    self.assertEqual(self.member.email, old_email)


class EmailChangeTests(MemberTestCase):
  def test_email_change_flow_uses_allauth(self):
    from allauth.account.models import EmailAddress

    old_email = self.member.email
    new_email = "changed-email@example.com"
    response = self.client.get(reverse("account_email"))
    self.assertEqual(response.status_code, 200)
    self.assertTemplateUsed(response, "account/email_change.html")

    mail.outbox = []
    response = self.client.post(reverse("account_email"), {"action_add": "1", "email": new_email}, follow=True)
    self.assertEqual(response.status_code, 200)
    self.assertEqual(len(mail.outbox), 1)
    self.assertEqual(mail.outbox[0].to, [new_email])
    self.member.refresh_from_db()
    self.assertEqual(self.member.email, old_email)  # old email stays until confirmation
    self.assertTrue(EmailAddress.objects.filter(user=self.member, email=new_email, verified=False).exists())

    match = re.search(r'href="(https?://[^"]*confirm-email[^"]*)"', mail.outbox[0].alternatives[0][0])
    self.assertIsNotNone(match)
    self.client.get(match.group(1), follow=True)
    self.member.refresh_from_db()
    self.assertEqual(self.member.email, new_email)
    self.assertTrue(EmailAddress.objects.filter(user=self.member, email=new_email, verified=True).exists())
    self.assertFalse(EmailAddress.objects.filter(user=self.member).exclude(email=new_email).exists())


class MemberAvatarTest(MemberTestCaseMixin, TestCase):
  def test_avatar(self):
    from django.core.files.uploadedfile import InMemoryUploadedFile
    from io import BytesIO
    from PIL import Image
    import sys

    self.member = self.create_member()
    avatar_file = os.path.join(os.path.dirname(__file__), "resources", self.base_avatar)
    membuf = BytesIO()
    with Image.open(avatar_file) as img:
      img.save(membuf, format="JPEG", quality=90)
      size = sys.getsizeof(membuf)
      self.member.avatar = InMemoryUploadedFile(membuf, "ImageField", self.base_avatar, "image/jpeg", size, None)
    self.member.save()
    self.assertTrue(default_storage.exists(self.member.avatar.name))
    # reusing several times the same image which is renamed each time with a suffix
    testbn_prefix, test_ext = os.path.splitext(self.test_avatar_jpg)
    avatar_prefix, _ = os.path.splitext(self.member.avatar.name)
    avatar_prefix = os.path.relpath(avatar_prefix, settings.BASE_DIR)
    self.assertEqual(test_ext, test_ext)
    # print(avatar_prefix, testbn_prefix)
    self.assertTrue(avatar_prefix.startswith(testbn_prefix))
    # same for mini avatar
    mini_name = self.member.avatar_mini_name
    self.assertTrue(default_storage.exists(mini_name))
    testbn_prefix, test_ext = os.path.splitext(self.test_mini_avatar_jpg)
    avatar_prefix, _ = os.path.splitext(mini_name)
    avatar_prefix = os.path.relpath(avatar_prefix, settings.BASE_DIR)
    self.assertEqual(test_ext, test_ext)
    self.assertTrue(avatar_prefix.startswith(testbn_prefix))

  def test_avatar_not_regenerated_on_unchanged_save(self):
    # A plain re-save (e.g. allauth updating last_login on login triggers save())
    # must NOT regenerate thumbnails when the avatar hasn't changed.
    from django.core.files.uploadedfile import InMemoryUploadedFile
    from io import BytesIO
    from PIL import Image
    from unittest.mock import patch
    import sys
    from members.models import create_thumbnail as real_create_thumbnail

    self.member = self.create_member()
    avatar_file = os.path.join(os.path.dirname(__file__), "resources", self.base_avatar)
    membuf = BytesIO()
    with Image.open(avatar_file) as img:
      img.save(membuf, format="JPEG", quality=90)
    size = sys.getsizeof(membuf)
    self.member.avatar = InMemoryUploadedFile(membuf, "ImageField", self.base_avatar, "image/jpeg", size, None)
    self.member.save()
    self.assertTrue(default_storage.exists(self.member.avatar.name))

    with patch("members.models.create_thumbnail", side_effect=real_create_thumbnail) as mock_thumb:
      self.member.save()
      mock_thumb.assert_not_called()

  def test_create_thumbnail_skips_missing_file(self):
    # create_thumbnail must not raise when the referenced file is missing from storage
    # (orphan avatar reference); it returns the image unchanged instead.
    from core.utils import create_thumbnail

    member = self.create_member()
    member.avatar.name = "avatars/does_not_exist.webp"  # orphan reference, no physical file
    result = create_thumbnail(member.avatar, settings.AVATARS_SIZE)
    self.assertIs(result, member.avatar)


class ManagedMemberChangeTests(MemberViewTestMixin, MemberTestCase):
  def setUp(self):
    super().setUp()
    # first create a new managed member
    self.managed = self.create_member_by_view()
    self.active = self.create_member(None, is_active=True)
    self.assertTrue(self.active.is_active)

  def tearDown(self):
    self.managed.delete()
    self.active.delete()
    super().tearDown()

  def test_managed_change_view(self):
    # change the managed member data
    edit_url = reverse("members:member_edit", kwargs={"username": self.managed.username})
    new_data = modify_member_data(self.managed)
    response = self.client.post(edit_url, new_data, follow=True)
    # print(response.content.decode())
    self.assertEqual(response.status_code, 200)
    self.managed.refresh_from_db()
    self.assertEqual(self.managed.first_name, new_data["first_name"])
    self.assertEqual(self.managed.phone, new_data["phone"])
    self.assertEqual(self.managed.birthdate, new_data["birthdate"])
    self.assertEqual(self.managed.email, new_data["email"])

    # chack that active members can't be changed
    edit_url = reverse("members:member_edit", kwargs={"username": self.active.username})
    new_data = modify_member_data(self.active)
    # for get
    response = self.client.get(edit_url, new_data, follow=True)
    self.assertEqual(response.status_code, 200)
    # self.print_response(response)
    self.assertContainsMessage(response, "error", _("You do not have permission to edit this member."))
    self.assertRedirects(response, reverse("members:detail", kwargs={"username": self.active.username}))
    # and post
    response = self.client.post(edit_url, new_data, follow=True)
    self.assertEqual(response.status_code, 200)
    self.assertContainsMessage(response, "error", _("You do not have permission to edit this member."))
    self.assertRedirects(response, reverse("members:detail", kwargs={"username": self.active.username}))


class TestDisplayMembers(MemberTestCase):
  def setUp(self):
    super().setUp()
    # create several managed members
    self.members = [self.member]
    for __ in range(3):
      self.members.append(self.create_member())

  def test_view_one_member(self):
    member = self.members[3]
    detail_url = reverse("members:detail", kwargs={"username": member.username})
    response = self.client.get(detail_url)
    self.assertEqual(response.status_code, 200)
    # pprint(vars(response))
    self.assertTemplateUsed(response, "members/members/member_detail.html")
    self.assertIs(response.resolver_match.func.view_class, MemberDetailView)
    active = _("Active member") if member.is_active else _("Member managed by") + " " + member.member_manager.full_name
    self.assertContains(
      response,
      f"""<p class="content small">{member.username}<br>( {active} )</p>""",
      html=True,
    )
    bdate = localize(member.birthdate, use_l10n=True)
    self.assertContains(
      response,
      f"""<tr>
          <td class="content has-text-right">{_("Birthdate")}</td>
          <td class="content">{bdate}</td>
        </tr>""",
      html=True,
    )

  def test_member_description_sanitized(self):
    member = self.members[3]
    member.description = '<p>ok</p><script>alert(1)</script><img src=x onerror="alert(2)">'
    member.save()
    response = self.client.get(reverse("members:detail", kwargs={"username": member.username}))
    self.assertEqual(response.status_code, 200)
    self.assertContains(response, "<p>ok</p>")
    self.assertNotContains(response, "<script>")
    self.assertNotContains(response, "onerror")

  def test_display_members(self):
    response = self.client.get(reverse("members:members"))
    html = response.content.decode("utf-8").replace("is-link", "").replace("is-primary", "").replace("is-dark", "")
    # print(str(response.content))
    for i in range(len(self.members)):
      avatar = (
        ""
        if not self.members[i].avatar
        else f"""<figure class="image mini-avatar mr-2">
                      <img class="is-rounded" src="{self.members[i].avatar_mini_url}">
                     </figure>"""
      )
      self.assertInHTML(
        f"""
  <div class="cell has-text-centered my-auto">
    <a class="button button-wrap" href="/members/{self.members[i].username}/">
      {avatar}
      <strong>{self.members[i].full_name}</strong>
    </a>
  </div>
""",
        html,
      )

  def test_filter_members_display(self):
    def check_is_in(content, member):
      self.assertInHTML(
        f"""<div class="cell has-text-centered my-auto">
        <a class="button button-wrap" href="{reverse("members:detail", kwargs={"username": member.username})}">
          <strong>{member.full_name}</strong></a></div>""",
        content,
      )

    def check_is_not_in(content, member):
      # no assertNotContains or assertNotInHTML in django yet
      self.assertNotIn(content, f"""<strong>{member.full_name}</strong>""")
      self.assertNotIn(
        content,
        f"""href={reverse("members:detail", kwargs={"username": member.username})}>""",
      )

    def filter_member(member, first_name=False, last_name=False):
      filter = {}
      if first_name:  # remove first 4 chars
        if type(first_name) is bool:
          first_name = member.first_name
        filter["first_name_filter"] = first_name[4:]
      if last_name:
        if type(last_name) is bool:
          last_name = member.last_name
        filter["last_name_filter"] = last_name[4:]
      response = self.client.get(reverse("members:members"), filter)
      # print(response.content)
      self.assertEqual(response.status_code, 200)
      return response.content.decode("utf-8").replace("is-link", "").replace("is-primary", "").replace("is-dark", "")

    member1 = self.create_member()
    member2 = self.create_member()
    member3 = self.create_member()
    accented_member = get_new_member_data()
    accented_filter = accented_member["first_name"] + "exxx "
    accented_member["first_name"] += "éxxx"
    member4 = self.create_member(accented_member)
    # can see all members when not filtered
    content = filter_member(None)
    # print(content)
    for member in [member1, member2, member3]:
      check_is_in(content, member)

    # filter on member1 first name part
    content = filter_member(member1, first_name=True)
    check_is_in(content, member1)
    check_is_not_in(content, member2)
    check_is_not_in(content, member3)
    check_is_not_in(content, member4)

    # filter on member2 last name part
    content = filter_member(member2, last_name=True)
    check_is_not_in(content, member1)
    check_is_in(content, member2)
    check_is_not_in(content, member3)
    check_is_not_in(content, member4)

    # filter on member3 first and last name part
    content = filter_member(member3, first_name=True, last_name=True)
    check_is_not_in(content, member1)
    check_is_not_in(content, member2)
    check_is_in(content, member3)
    check_is_not_in(content, member4)

    # check filters and striped spaces are ok
    content = filter_member(member4, first_name=accented_filter)
    check_is_not_in(content, member1)
    check_is_not_in(content, member2)
    check_is_not_in(content, member3)
    check_is_in(content, member4)

  def _check_member_order(self, response, members):
    html = response.content.decode("utf-8").replace("is-link", "").replace("is-primary", "").replace("is-dark", "")
    content = ""
    for m in members:
      url = reverse("members:detail", kwargs={"username": m.username})
      name = m.full_name
      content += f"""<div class="cell has-text-centered my-auto">
        <a class="button button-wrap" href="{url}">
          <strong>{name}</strong>
        </a>
      </div>"""
    self.assertInHTML(content, html)

  def test_sort_members(self):
    """
    Test that the members list page is sorted by last name, then first name by default
    or by the given sort criteria and order
    """
    self.create_member()
    self.create_member()
    self.create_member()
    # check default sort
    response = self.client.get(reverse("members:members"))
    self.assertEqual(response.status_code, 200)
    ms = Member.objects.all().order_by("last_name", "first_name")
    self._check_member_order(response, ms)
    # check sort by birthdate
    response = self.client.get(reverse("members:members"), {"member_sort": "birthdate"})
    self.assertEqual(response.status_code, 200)
    ms = Member.objects.all().order_by("birthdate")
    self._check_member_order(response, ms)
    # check reverse order
    response = self.client.get(
      reverse("members:members"),
      {"member_sort": "birthdate", "toggle_slider": "option2"},
    )
    self.assertEqual(response.status_code, 200)
    ms = Member.objects.all().order_by("-birthdate")
    self._check_member_order(response, ms)
    # invalid sort field falls back to default order instead of raising FieldError
    response = self.client.get(reverse("members:members"), {"member_sort": "not_a_field"})
    self.assertEqual(response.status_code, 200)
    ms = Member.objects.all().order_by("last_name", "first_name")
    self._check_member_order(response, ms)


class TestActivateManagedMember(MemberTestCase):
  def test_activate(self):
    managed = self.create_member()
    self.assertIsNotNone(managed)
    self.assertFalse(managed.is_active)
    self.assertEqual(managed.member_manager, self.member)
    mail.outbox = []
    response = self.client.post(reverse("members:activate", args=[managed.username]), follow=True)
    self.assertEqual(response.status_code, 200)
    managed.refresh_from_db()
    self.assertEqual(len(mail.outbox), 1)
    email = mail.outbox[0]
    self.assertSequenceEqual(email.to, [managed.email])
    self.assertEqual(email.subject, _("Email verification"))
    for content, type in email.alternatives:
      if type == "text/html":
        break
    s1 = _(
      "You received this mail because you attempted to create an account on our website or "
      "because a member created and activated your account"
    )
    s2 = _("Please click on the link below to confirm the email and activate your account.")
    self.assertInHTML(f"""<p class="mt-2">{s1}<br>{s2}</p>""", content)
    match = re.search(r'href="(https?://[^"]*confirm-email[^"]*)"', content)
    self.assertIsNotNone(match)
    url = match.group(1)
    # The real-world flow is anonymous: the new member clicks the link before
    # ever signing in. Logout so the test exercises that path (LoginRequiredMiddleware).
    self.client.logout()
    response = self.client.get(url, follow=True)
    self.assertEqual(response.status_code, 200)
    managed.refresh_from_db()
    self.assertTrue(managed.is_active)

  def test_activate_already_active(self):
    active = self.create_member()
    active.is_active = True
    active.member_manager = self.member
    active.save()
    response = self.client.post(reverse("members:activate", args=[active.username]), follow=True)
    self.assertEqual(response.status_code, 200)
    self.assertContainsMessage(response, "error", _("Error: Member already active"))
    active.refresh_from_db()
    self.assertIsNone(active.member_manager)

  def test_activate_no_email(self):
    no_email = self.create_member()
    no_email.email = ""
    no_email.save()
    response = self.client.post(reverse("members:activate", args=[no_email.username]), follow=True)
    self.assertEqual(response.status_code, 200)
    self.assertContainsMessage(response, "error", _("Error: Member without email cannot be activated"))


class VerifyEmailLinkTest(MemberTestCase):
  def test_valid_link_for_active_member_does_not_500(self):
    """An admin-activated member may still click the earlier confirmation link."""
    from allauth.account.models import EmailAddress

    member = self.create_member()
    address = EmailAddress.objects.create(user=member, email=member.email, primary=True, verified=False)
    address.send_confirmation(get_fake_request(), signup=True)
    url = re.search(r'href="(https?://[^"]*confirm-email[^"]*)"', mail.outbox[0].alternatives[0][0]).group(1)
    member.is_active = True
    member.save()
    ensure_verified_email(member)
    response = self.client.get(url)
    self.assertNotEqual(response.status_code, 500)


class TestEmailConstraints(MemberTestCase):
  """member_email_uniq / member_active_needs_email constraints (migration 0018)."""

  def test_duplicate_email_across_tenants_rejected(self):
    # email is the global login key: uniqueness spans tenants and is case-insensitive
    tenant_b = Tenant.objects.create(name="Email Tenant", slug="email-tenant")
    Member.objects.create_member(**get_new_member_data(email="shared@test.com"), is_active=True, tenant=Tenant.get_default())
    with self.assertRaises(IntegrityError):
      with transaction.atomic():
        Member.objects.create_member(**get_new_member_data(email="Shared@Test.com"), is_active=True, tenant=tenant_b)

  def test_active_member_without_email_rejected(self):
    with self.assertRaises(IntegrityError):
      with transaction.atomic():
        Member.objects.create_member(**get_new_member_data(email=""), is_active=True)


class TestAdminActivateMember(MemberTestCase):
  """Tenant admins and platform superusers activate members immediately, without email."""

  def activate(self, member):
    # activation is confirmed through an htmx modal; POST is the effective step
    return self.client.post(reverse("members:activate", args=[member.username]), follow=True)

  def check_immediate_activation(self, response, managed):
    self.assertEqual(response.status_code, 200)
    self.assertContainsMessage(response, "success", _("Member account activated successfully. The member can now sign in."))
    managed.refresh_from_db()
    self.assertTrue(managed.is_active)
    self.assertIsNone(managed.member_manager)
    self.assertEqual(len(mail.outbox), 0)

  def test_superuser_activation_is_immediate(self):
    # inactive member managed by self.member, not by the superuser
    managed = self.create_member()
    # reload: setUpTestData replaced self.superuser.password with clear text in
    # memory, which would make force_login() store a wrong session auth hash
    superuser = Member.objects.get(pk=self.superuser.pk)
    self.client.force_login(superuser)
    response = self.activate(managed)
    self.check_immediate_activation(response, managed)

  def test_tenant_admin_activation_is_immediate(self):
    admin = Member.objects.create_member(
      **get_new_member_data(prefix="tadmin-"),
      is_active=True,
      role=Member.Role.ADMIN,
      tenant=Tenant.get_default(),
    )
    managed = self.create_member()
    self.client.force_login(admin)
    response = self.activate(managed)
    self.check_immediate_activation(response, managed)


class TestDeadMembers(MemberViewTestMixin, MemberTestCase):
  def get_dead_member_data(self):
    data = get_new_member_data()
    # set death date 5 days ago
    data["deathdate"] = today_minus("5d")
    return data

  def check_dead_member(self, member):
    self.assertFalse(member.is_active)
    self.assertTrue(member.is_dead)
    # member manager can be self.member (ie member creator) or superuser
    self.assertIn(member.member_manager.username, [self.member.username, self.superuser.username])
    self.assertIsNotNone(member.deathdate)
    self.assertGreater(member.deathdate, member.birthdate)

  def test_create_dead_member(self):
    data = self.get_dead_member_data()
    dead = self.create_member(data)
    self.check_dead_member(dead)

  def test_post_dead_member(self):
    data = self.get_dead_member_data()
    dead = self.create_member_by_view(data)
    self.check_dead_member(dead)

  def test_update_dead_member(self):
    user = self.create_member()
    # change the managed member data
    edit_url = reverse("members:member_edit", kwargs={"username": user.username})
    new_data = modify_member_data(user)
    # set deathdate
    new_data["deathdate"] = today_minus("5d")
    response = self.client.post(edit_url, new_data, follow=True)
    # print(response.content.decode())
    self.assertEqual(response.status_code, 200)
    user.refresh_from_db()
    self.check_dead_member(user)

    # check that dead members can't be activated
    activate_url = reverse("members:activate", kwargs={"username": user.username})
    response = self.client.post(activate_url, {}, follow=True)
    self.assertEqual(response.status_code, 200)
    # self.print_response(response)
    self.assertContainsMessage(response, "error", _("Error: Cannot activate a dead member "))
    self.assertRedirects(response, reverse("members:detail", kwargs={"username": user.username}))

  def test_display_dead_members(self):
    data = self.get_dead_member_data()
    dead = self.create_member(data)
    self.check_dead_member(dead)
    dead_url = reverse("members:detail", kwargs={"username": dead.username})
    response = self.client.get(dead_url, follow=True)
    self.assertEqual(response.status_code, 200)
    self.assertContains(
      response,
      """<span class="icon is-large">
    <i class="mdi mdi-24px mdi-shield-cross-outline" aria-hidden="true"></i>
</span>""",
      html=True,
    )
    deathdate = localize(dead.deathdate, use_l10n=True)
    self.assertContains(
      response,
      f"""<tr>
    <td class="content has-text-right">{_("Deceased on")}</td>
    <td class="content">{deathdate}</td>
  </tr>""",
      html=True,
    )
