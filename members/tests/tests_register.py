import re

from django.urls import reverse
from django.core import mail
from django.core.cache import cache
from django.utils.translation import gettext as _
from django.conf import settings
from django.contrib.auth import get_user
from django.test import TestCase
from django.test.utils import TestContextDecorator
from captcha.conf import settings as captcha_settings

from core.context_processors import override_settings
from tenants.models import Tenant
from ..forms import MemberRegistrationForm
from ..models import Member
from ..registration_link_manager import RegistrationLinkManager
from .tests_member_base import (
  MemberTestCase,
  get_fake_request,
  today_minus,
)


def get_confirmation_url(email):
  for content, mimetype in getattr(email, "alternatives", []):
    if mimetype == "text/html":
      match = re.search(r'href="([^"]*confirm-email[^"]*)"', content)
      if match:
        return match.group(1)
  match = re.search(r"https?://[^\s\"'<>]*confirm-email[^\s\"'<>]*", email.body)
  if not match:
    raise AssertionError(f"no confirmation link in email: {email.body!r}")
  return match.group(0).rstrip(".")


class MemberInviteTests(MemberTestCase):
  def do_test_invite(self, should_fail=False):
    "Executes test inviting a member."
    sender = get_user(self.client)
    test_invite = {
      "invited": "Mr Freeze",
      "email": "test-cousinsmatter@maildrop.cc",
    }
    response = self.client.post(reverse("members:invite"), test_invite, follow=True)
    # self.print_response(response)
    if should_fail:
      self.assertEqual(response.status_code, 403)
      # self.assertEqual(response.content.decode(), _("Only superusers can invite members"))
      return
    self.assertContainsMessage(
      response,
      "success",
      _("Invitation sent to %(email)s.") % {"email": test_invite["email"]},
    )
    # if invite not sent by superuser, he receives a notification
    self.assertEqual(len(mail.outbox), 1 if sender == self.superuser else 2)
    self.assertSequenceEqual(mail.outbox[0].recipients(), [test_invite["email"]])
    self.assertEqual(
      mail.outbox[0].subject,
      _("You are invited to register on %(site_name)s") % {"site_name": settings.SITE_NAME},
    )
    for content, type in mail.outbox[0].alternatives:
      if type == "text/html":
        break
    # print("content=", content)
    self.assertInHTML(
      _('Registration to the "%(site_name)s" site') % {"site_name": settings.SITE_NAME},
      content,
    )
    if sender.is_superuser:
      msg = _("I invite you to register on the %(site_name)s website I created for managing our big family!") % {
        "site_name": settings.SITE_NAME
      }
    else:
      msg = _("I invite you to register on the %(site_name)s website created by %(admin)s for managing our big family!") % {
        "site_name": settings.SITE_NAME,
        "admin": self.superuser.full_name,
      }

    self.assertInHTML(
      f"""<h2 class="center">
      {_("Hello %(invited)s, this is %(inviter)s!") % {"invited": test_invite["invited"], "inviter": sender.full_name}} <br/>
      {msg}
      </h2>""",
      content,
    )
    if not sender.is_superuser:
      for content, type in mail.outbox[1].alternatives:
        if type == "text/html":
          break
      # print("content=", content)
      self.assertInHTML(
        f"""
<h1 class="center" style="padding:2px">
  {
          _("Invitation to register on %(site_name)s sent by %(inviter)s to %(invited)s")
          % {
            "site_name": settings.SITE_NAME,
            "inviter": sender.full_name,
            "invited": test_invite["invited"],
          }
        }
</h1>""",
        content,
      )
    mail.outbox = []  # reset test mailbox

  def test_invite_member_not_staff(self):
    "Tests inviting a member when not staff."
    # depending on settings,only superuser and staff cans send invites
    self.client.login(username=self.member.email, password=self.member.password)
    with override_settings(ALLOW_MEMBERS_TO_INVITE_MEMBERS=False):
      self.do_test_invite(should_fail=True)

  def test_invite_member_staff(self):
    "Tests inviting a member when staff."
    self.client.login(username=self.superuser.email, password=self.superuser.password)
    # should work anyway
    with override_settings(ALLOW_MEMBERS_TO_INVITE_MEMBERS=False):
      self.do_test_invite()
    # log back in again as normal member
    self.client.login(username=self.member.email, password=self.member.password)

  def test_invite_member(self):
    "Tests inviting a member by another member when allowed."
    self.client.login(username=self.member.email, password=self.member.password)
    # default settings for ALLOW_MEMBERS_TO_INVITE_MEMBERS=True, so should work
    self.do_test_invite()

  def test_invite_member_superuser(self):
    "Tests inviting a member by superuser."
    self.client.login(username=self.superuser.email, password=self.superuser.password)
    self.do_test_invite()
    self.client.logout()
    self.client.login(username=self.member.email, password=self.member.password)

  def test_invite_post_invalid_form(self):
    self.client.login(username=self.superuser.email, password=self.superuser.password)
    response = self.client.post(reverse("members:invite"), {"invited": "", "email": "invalid"}, follow=True)
    form = response.context["form"]
    self.assertFormError(form, "invited", _("This field is required."))
    self.assertFormError(form, "email", _("Enter a valid email address."))

  def test_invite_post_member_exists(self):
    self.client.login(username=self.superuser.email, password=self.superuser.password)
    test_invite = {
      "invited": "Existing User",
      "email": self.member.email,
    }
    response = self.client.post(reverse("members:invite"), test_invite, follow=True)
    self.assertContainsMessage(response, "error", _("A member with this email already exists."))

  def test_invite_get_with_mail_param(self):
    self.client.login(username=self.superuser.email, password=self.superuser.password)
    email = "test-param@example.com"
    response = self.client.get(reverse("members:invite") + f"?mail={email}")
    self.assertEqual(response.status_code, 200)
    self.assertContains(response, email)

  def test_invite_get_no_mail_param(self):
    self.client.login(username=self.superuser.email, password=self.superuser.password)
    response = self.client.get(reverse("members:invite"))
    self.assertEqual(response.status_code, 200)


class ignore_captcha_errors(TestContextDecorator):
  def __init__(self):
    super().__init__()
    self.captcha_test_mode = captcha_settings.CAPTCHA_TEST_MODE

  def enable(self):
    captcha_settings.CAPTCHA_TEST_MODE = True

  def disable(self):
    captcha_settings.CAPTCHA_TEST_MODE = self.captcha_test_mode

  def decorate_class(self, cls):
    from django.test import SimpleTestCase

    if not issubclass(cls, SimpleTestCase):
      raise ValueError("Only subclasses of Django SimpleTestCase can be decorated with ignore_captcha_errors")
    self.captcha_test_mode = captcha_settings.CAPTCHA_TEST_MODE
    return cls


class RequestRegistrationLinkTests(MemberTestCase):
  @ignore_captcha_errors()
  def test_request_registration(self):
    test_requester = {
      "name": "Mr Freeze",
      "email": "test-cousinsmatter@maildrop.cc",
      "message": "Hi, it's me!",
      "captcha_0": "whatever",
      "captcha_1": "passed",
    }
    response = self.client.post(reverse("members:register_request"), test_requester, follow=True)
    self.assertContainsMessage(response, "success", _("Registration request sent."))
    self.assertEqual(len(mail.outbox), 1)
    admin = Member.objects.filter(is_superuser=True).first()
    self.assertIsNotNone(admin)
    self.assertSequenceEqual(mail.outbox[0].recipients(), [admin.email])
    self.assertEqual(
      mail.outbox[0].subject,
      _("Registration request for %(site_name)s") % {"site_name": settings.SITE_NAME},
    )
    for content, type in mail.outbox[0].alternatives:
      if type == "text/html":
        break
    # print("content=", content)
    self.assertInHTML(
      _('Registration request for the "%(site_name)s" site') % {"site_name": settings.SITE_NAME},
      content,
    )
    self.assertInHTML(
      _("%(name)s (%(email)s) requested to register to your cousinades site")
      % {"name": test_requester["name"], "email": test_requester["email"]},
      content,
    )
    mail.outbox = []  # reset test mailbox
    request = get_fake_request()
    absolute_link = request.build_absolute_uri(reverse("members:invite"))
    self.assertInHTML(
      f"""<a href="{absolute_link}?mail={test_requester["email"]}" class="button green">
                            {_("Open invitation page")}
                          </a>""",
      content,
    )
    mail.outbox = []  # reset test mailbox

  def test_request_registration_get(self):
    response = self.client.get(reverse("members:register_request"))
    self.assertEqual(response.status_code, 200)
    self.assertTemplateUsed(response, "members/registration/registration_request.html")

  @ignore_captcha_errors()
  def test_request_registration_email_already_exists(self):
    test_requester = {
      "name": "Mr Freeze",
      "email": self.superuser.email,
      "message": "Hi, it's me!",
      "captcha_0": "whatever",
      "captcha_1": "passed",
    }
    response = self.client.post(reverse("members:register_request"), test_requester, follow=True)
    self.assertContainsMessage(response, "error", _("A member with this email already exists."))


class MemberRegisterRequestTests(TestCase):
  def test_request_registration_wrong_captcha(self):
    from ..forms import RegistrationRequestForm

    test_requester = {
      "name": "Mr Freeze",
      "email": "test-cousinsmatter@maildrop.cc",
      "message": "Hi, it's me!",
      "captcha_0": "whatever",
      "captcha_1": "whatever",
    }
    form = RegistrationRequestForm(test_requester)
    self.assertFormError(form, "captcha", _("Invalid CAPTCHA"))


class MemberRegisterTests(MemberTestCase):
  def test_register_view_ok(self):
    self.client.logout()  # logout everybody
    request = get_fake_request()
    email = "test-cousinsmatter@maildrop.cc"
    invitation_url = RegistrationLinkManager().generate_link(request, email)
    response = self.client.get(invitation_url, follow=True)
    self.assertEqual(response.status_code, 200)
    self.assertTemplateUsed(response, "account/signup.html")
    # the test settings register a google provider with a dummy app, so the
    # registration page must keep rendering the OAuth buttons
    self.assertContains(response, "/accounts/google/login/")
    self.assertContains(
      response,
      f"""<h1 class="title has-text-centered is-2">{_("Sign up")}</h1>""",
      html=True,
    )

    user = {
      "username": "test_register_view",
      "password1": self.member.password,
      "password2": self.member.password,
      "first_name": self.member.first_name,
      "last_name": self.member.last_name,
      "email": "test_register_view@test.com",
      "phone": "01 23 45 67 78",
      "birthdate": today_minus("30y"),
      "privacy_consent": True,
      "email_batch_frequency": "immediate",
    }

    mail.outbox = []  # reset mailbox
    response = self.client.post(reverse("account_signup"), user, follow=True)
    self.assertRedirects(
      response,
      reverse("account_email_verification_sent"),
      fetch_redirect_response=False,
    )
    self.assertEqual(len(mail.outbox), 1)
    self.assertSequenceEqual(mail.outbox[0].to, [user["email"]])
    self.assertEqual(mail.outbox[0].subject, _("Email verification"))
    member = Member.unscoped.get(username=user["username"])
    self.assertFalse(member.is_active)

  def test_register_needs_privacy_consent(self):
    self.client.logout()
    request = get_fake_request()
    email = "no-consent@example.com"
    invitation_url = RegistrationLinkManager().generate_link(request, email)
    self.client.get(invitation_url, follow=True)
    user = {
      "username": "no_consent",
      "password1": self.member.password,
      "password2": self.member.password,
      "first_name": "No",
      "last_name": "Consent",
      "email": email,
      "phone": "01 23 45 67 78",
      "birthdate": today_minus("30y"),
      "email_batch_frequency": "immediate",
    }
    response = self.client.post(reverse("account_signup"), user)
    self.assertEqual(response.status_code, 200)
    self.assertFormError(response.context["form"], "privacy_consent", [_("This field is required.")])
    self.assertFalse(Member.unscoped.filter(email=email).exists())

  def test_signup_closed_without_invitation(self):
    """Regression: anonymous POST to allauth's signup with no invitation creates nothing."""
    self.client.logout()
    response = self.client.post(
      reverse("account_signup"),
      {
        "username": "leak_attempt",
        "email": "leak@example.com",
        "password1": self.member.password,
        "password2": self.member.password,
      },
    )
    self.assertEqual(response.status_code, 200)
    self.assertFalse(Member.unscoped.filter(email="leak@example.com").exists())
    self.assertFalse(Member.unscoped.filter(username="leak_attempt").exists())

  def test_register_get_prefills_form(self):
    self.client.logout()
    request = get_fake_request()
    email = "prefill@example.com"
    invitation_url = RegistrationLinkManager().generate_link(request, email, name="John Doe")
    response = self.client.get(invitation_url, follow=True)
    self.assertEqual(response.status_code, 200)
    initial = response.context["form"].initial
    self.assertEqual(initial["email"], email)
    self.assertEqual(initial["first_name"], "John")
    self.assertEqual(initial["last_name"], "Doe")

  def test_register_post_same_email_activates_directly(self):
    self.client.logout()
    request = get_fake_request()
    email = "direct-activate@example.com"
    invitation_url = RegistrationLinkManager().generate_link(request, email, name="John Doe")
    self.client.get(invitation_url, follow=True)  # stores the invitation in the session
    user = {
      "username": "direct_activate",
      "password1": self.member.password,
      "password2": self.member.password,
      "first_name": "John",
      "last_name": "Doe",
      "email": email,  # unchanged from the invitation link -> already proven
      "phone": "01 23 45 67 78",
      "birthdate": today_minus("30y"),
      "privacy_consent": True,
      "email_batch_frequency": "immediate",
    }
    mail.outbox = []
    response = self.client.post(reverse("account_signup"), user, follow=True)
    self.assertEqual(response.status_code, 200)
    self.assertEqual(len(mail.outbox), 0)  # no second verification email
    member = Member.unscoped.get(username=user["username"])
    self.assertTrue(member.is_active)
    self.assertTrue(response.wsgi_request.user.is_authenticated)
    self.assertEqual(response.wsgi_request.user.pk, member.pk)

  def test_register_post_changed_email_sends_verification(self):
    self.client.logout()
    request = get_fake_request()
    email = "invitation-target@example.com"
    invitation_url = RegistrationLinkManager().generate_link(request, email, name="John Doe")
    self.client.get(invitation_url, follow=True)  # stores the invitation in the session
    user = {
      "username": "changed_email",
      "password1": self.member.password,
      "password2": self.member.password,
      "first_name": "John",
      "last_name": "Doe",
      "email": "other@example.com",  # differs from the invitation -> must verify
      "phone": "01 23 45 67 78",
      "birthdate": today_minus("30y"),
      "privacy_consent": True,
      "email_batch_frequency": "immediate",
    }
    mail.outbox = []
    response = self.client.post(reverse("account_signup"), user, follow=True)
    self.assertRedirects(
      response,
      reverse("account_email_verification_sent"),
      fetch_redirect_response=False,
    )
    self.assertEqual(len(mail.outbox), 1)  # verification email sent
    self.assertEqual(mail.outbox[0].to, [user["email"]])
    member = Member.unscoped.get(username=user["username"])
    self.assertFalse(member.is_active)  # stays inactive until verified
    # cannot log in while the email is unverified
    login_response = self.client.post(
      reverse("members:login"), {"login": user["email"], "password": user["password1"]}, follow=True
    )
    self.assertFalse(login_response.wsgi_request.user.is_authenticated)
    # clicking the emailed link activates the account
    confirm_url = get_confirmation_url(mail.outbox[0])
    self.client.get(confirm_url, follow=True)
    member.refresh_from_db()
    self.assertTrue(member.is_active)

  def test_register_view_wrong_token(self):
    request = get_fake_request()
    email = "test-cousinsmatter@maildrop.cc"
    invitation_url = RegistrationLinkManager().generate_link(request, email) + "wrong"
    response = self.client.get(invitation_url, follow=True)
    self.assertContains(
      response,
      _("Invalid link. Please contact the administrator."),
      status_code=200,
    )
    self.assertRedirects(response, "/")

  def test_register_view_already_logged_in(self):
    self.client.login(username=self.member.email, password=self.member.password)
    request = get_fake_request()
    invitation_url = RegistrationLinkManager().generate_link(request, "new@example.com")
    response = self.client.get(invitation_url, follow=True)
    self.assertContainsMessage(response, "error", _("You are already logged in"))
    self.assertRedirects(response, "/")

  def test_register_view_member_already_active(self):
    self.client.logout()
    request = get_fake_request()
    invitation_url = RegistrationLinkManager().generate_link(request, self.member.email)
    response = self.client.get(invitation_url, follow=True)
    self.assertContainsMessage(
      response, "error", _("A member with the same email address is already active. Please sign in instead")
    )
    self.assertRedirects(response, "/")

  def test_register_view_member_inactive(self):
    self.client.logout()
    inactive_member = Member.objects.create(
      username="inactive", email="inactive@example.com", is_active=False, member_manager=self.superuser
    )
    request = get_fake_request()
    invitation_url = RegistrationLinkManager().generate_link(request, inactive_member.email)
    response = self.client.get(invitation_url, follow=True)
    self.assertContainsMessage(
      response,
      "error",
      _("You are already registered but not active. Please contact %(admin)s to activate your account")
      % {"admin": self.superuser.full_name},
    )
    self.assertRedirects(response, "/")

  def test_register_get_invalid_link(self):
    self.client.logout()
    request = get_fake_request()
    invitation_url = RegistrationLinkManager().generate_link(request, "new@example.com") + "wrong"
    response = self.client.get(invitation_url, follow=True)
    self.assertContainsMessage(response, "error", _("Invalid link. Please contact the administrator."))
    self.assertRedirects(response, "/")


class MemberRegisterConsentTests(TestCase):
  def test_register_needs_consent(self):
    user = {
      "username": "test_register_view",
      "password1": "1213",
      "password2": "1213",
      "first_name": "test",
      "last_name": "test",
      "email": "test_register_view@test.com",
      "phone": "01 23 45 67 78",
      "birthdate": today_minus("40y"),
    }
    form = MemberRegistrationForm(user)
    self.assertFormError(form, "privacy_consent", [_("This field is required.")])


@override_settings(MULTI_TENANT_ENABLED=True)
class TenantJoinRequestTests(RequestRegistrationLinkTests):
  def setUp(self):
    super().setUp()
    cache.clear()
    self.tenant = Tenant.objects.create(name="Famille Dupont", slug="famille-dupont")
    self.tenant_admin = Member.unscoped.create(
      username="dupont-admin",
      email="admin@dupont.fr",
      tenant=self.tenant,
      role=Member.Role.ADMIN,
      is_active=True,
    )

  @staticmethod
  def join_data(email="new@cousin.fr"):
    return {
      "name": "New Cousin",
      "email": email,
      "message": "Hello!",
      "captcha_0": "whatever",
      "captcha_1": "passed",
    }

  @ignore_captcha_errors()
  def test_join_request_emails_tenant_admins_not_superusers(self):
    response = self.client.post(reverse("tenant-join", args=["famille-dupont"]), self.join_data(), follow=True)
    self.assertEqual(len(mail.outbox), 1)
    self.assertSequenceEqual(mail.outbox[0].recipients(), [self.tenant_admin.email])
    self.assertNotIn(self.superuser.email, mail.outbox[0].recipients())
    self.assertContainsMessage(response, "success", _("Registration request sent."))

  @ignore_captcha_errors()
  def test_join_request_redirects_to_family_home(self):
    self.client.logout()  # the join flow is anonymous; family home serves the public page
    response = self.client.post(reverse("tenant-join", args=["famille-dupont"]), self.join_data())
    self.assertRedirects(response, reverse("tenant-home", args=["famille-dupont"]))

  @ignore_captcha_errors()
  def test_join_request_unknown_slug_404(self):
    response = self.client.post(reverse("tenant-join", args=["inconnu"]), self.join_data())
    self.assertEqual(response.status_code, 404)

  @ignore_captcha_errors()
  def test_join_request_existing_email_rejected_unscoped(self):
    data = self.join_data(email=self.superuser.email)  # member of ANOTHER tenant
    response = self.client.post(reverse("tenant-join", args=["famille-dupont"]), data, follow=True)
    self.assertContainsMessage(response, "error", _("A member with this email already exists."))
    self.assertEqual(len(mail.outbox), 0)

  @ignore_captcha_errors()
  def test_join_request_throttled_after_five_posts(self):
    for i in range(5):
      self.client.post(
        reverse("tenant-join", args=["famille-dupont"]),
        self.join_data(email=f"cousin{i}@cousin.fr"),
      )
    response = self.client.post(
      reverse("tenant-join", args=["famille-dupont"]),
      self.join_data(email="sixth@cousin.fr"),
      follow=True,
    )
    self.assertContainsMessage(response, "error", _("Too many requests, please try again later."))
    self.assertEqual(len(mail.outbox), 5)

  def test_invite_page_shows_family_home_url(self):
    self.client.login(username=self.superuser.email, password=self.superuser.password)
    response = self.client.get(reverse("members:invite"))
    self.assertContains(response, reverse("tenant-home", args=[self.superuser.tenant.slug]))

  def test_legacy_link_hidden_when_flag_on(self):
    response = self.client.get(reverse("members:login"))
    self.assertNotContains(response, reverse("members:register_request"))


class JoinFlagOffTests(MemberTestCase):
  @override_settings(MULTI_TENANT_ENABLED=False)
  def test_join_non_default_slug_404(self):
    tenant = Tenant.objects.create(name="Other", slug="other")
    response = self.client.get(reverse("tenant-join", args=[tenant.slug]))
    self.assertEqual(response.status_code, 404)

  @override_settings(MULTI_TENANT_ENABLED=False)
  def test_legacy_link_visible_when_flag_off(self):
    self.client.logout()
    response = self.client.get(reverse("members:login"))
    self.assertContains(response, reverse("members:register_request"))
