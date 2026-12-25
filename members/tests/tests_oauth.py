from unittest.mock import patch
from allauth.socialaccount.models import SocialLogin, SocialAccount
from allauth.socialaccount.adapter import get_adapter
from django.contrib.messages.storage.fallback import FallbackStorage
from members.models import Member
from members.tests.tests_member_base import MemberTestCase, get_fake_request
from members.registration_link_manager import RegistrationLinkManager


class OAuthActivationTests(MemberTestCase):
  def setUp(self):
    super().setUp()
    self.adapter = get_adapter()
    self.inactive_member = self.create_member(is_active=False)
    self.token_manager = RegistrationLinkManager()
    # The provider is already configured via settings.SOCIALACCOUNT_PROVIDERS

  def test_pre_social_login_activation_success(self):
    """Test that an inactive member is activated if session has valid token."""
    token = self.token_manager.make_token(self.inactive_member.email)

    # Setup session
    session = self.client.session
    session["invitation_token"] = token
    session["invitation_email"] = self.inactive_member.email
    session.save()

    # Mock social login
    user = Member(email=self.inactive_member.email)
    sociallogin = SocialLogin(user=user, account=SocialAccount(user=user, provider="google"))

    # Setup request with session and messages
    request = get_fake_request()
    request.session = session
    setattr(request, "_messages", FallbackStorage(request))

    # Mock sociallogin.connect to avoid SocialApp.DoesNotExist in CI
    # (allauth looks up a SocialApp DB record which only exists locally)
    with patch.object(sociallogin, "connect"):
      # Run adapter method
      self.adapter.pre_social_login(request, sociallogin)

    # Verify member is now active
    self.inactive_member.refresh_from_db()
    self.assertTrue(self.inactive_member.is_active)
    self.assertIsNone(self.inactive_member.member_manager)

  def test_pre_social_login_no_invitation_rejection(self):
    """Test that social login is rejected if no invitation in session."""
    user = Member(email="uninvited@example.com")
    sociallogin = SocialLogin(user=user, account=SocialAccount(user=user, provider="google"))

    request = get_fake_request()
    request.session = self.client.session  # empty session
    setattr(request, "_messages", FallbackStorage(request))

    from allauth.core.exceptions import ImmediateHttpResponse

    with self.assertRaises(ImmediateHttpResponse):
      self.adapter.pre_social_login(request, sociallogin)

  def test_pre_social_login_already_active(self):
    """Test that an already active member is connected (logged in directly)."""
    user = Member(email=self.member.email)
    sociallogin = SocialLogin(user=user, account=SocialAccount(user=user, provider="google"))

    request = get_fake_request()
    request.session = self.client.session
    setattr(request, "_messages", FallbackStorage(request))

    # The social account must be connected to the existing member so allauth
    # logs them in instead of redirecting to the signup form.
    # Mock connect to avoid SocialApp.DoesNotExist in CI
    # (allauth looks up a SocialApp DB record which only exists locally)
    with patch.object(sociallogin, "connect") as mock_connect:
      self.adapter.pre_social_login(request, sociallogin)
    mock_connect.assert_called_once_with(request, self.member)
    self.assertTrue(self.member.is_active)

  def test_pre_social_login_new_member_with_invitation(self):
    """Test that a non-existent member with a valid invitation is allowed but currently fails."""
    email = "new_invited@example.com"
    token = self.token_manager.make_token(email)

    # Setup session
    session = self.client.session
    session["invitation_token"] = token
    session["invitation_email"] = email
    session.save()

    # Mock social login for a user that doesn't exist in DB
    user = Member(email=email)
    sociallogin = SocialLogin(user=user, account=SocialAccount(user=user, provider="google"))

    # Setup request
    request = get_fake_request()
    request.session = session
    setattr(request, "_messages", FallbackStorage(request))

    # This should NOT raise ImmediateHttpResponse
    self.adapter.pre_social_login(request, sociallogin)

    # Verify sociallogin.user is now set to active (unsaved yet)
    self.assertTrue(sociallogin.user.is_active)

  def test_pre_social_login_named_invitation(self):
    """A named invitation (3-segment payload) validates through the adapter."""
    email = "named_invited@example.com"
    token = self.token_manager.make_token(f"3:{email}:John Doe")

    # Setup session, as done by RegistrationCheckingView.get
    session = self.client.session
    session["invitation_token"] = token
    session["invitation_email"] = email
    session["invitation_tenant_id"] = 3
    session["invitation_name"] = "John Doe"
    session.save()

    user = Member(email=email)
    sociallogin = SocialLogin(user=user, account=SocialAccount(user=user, provider="google"))

    request = get_fake_request()
    request.session = session
    setattr(request, "_messages", FallbackStorage(request))

    self.adapter.pre_social_login(request, sociallogin)

    self.assertTrue(sociallogin.user.is_active)
    self.assertEqual(sociallogin.user.tenant_id, 3)

  def test_social_signup_form_scopes_choices_to_invitation_tenant(self):
    from members.forms import MemberSocialSignupForm
    from members.models import Address, Family
    from tenants.models import Tenant
    from tenants.scoping import set_current_tenant, tenant_context

    tenant_a = Tenant.objects.create(name="OAuth A", slug="oauth-a")
    tenant_b = Tenant.objects.create(name="OAuth B", slug="oauth-b")
    with tenant_context(tenant_a):
      address_a = Address.objects.create(number_and_street="1 A", zip_code="11111", city="A", country="FR")
      family_a = Family.objects.create(name="Family A")
    with tenant_context(tenant_b):
      Address.objects.create(number_and_street="2 B", zip_code="22222", city="B", country="FR")
      Family.objects.create(name="Family B")

    user = Member(email="social-new@example.com", tenant_id=tenant_a.pk)
    sociallogin = SocialLogin(user=user, account=SocialAccount(user=user, provider="google"))
    try:
      form = MemberSocialSignupForm(sociallogin=sociallogin)
      self.assertEqual(set(form.fields["address"].queryset.values_list("id", flat=True)), {address_a.id})
      self.assertEqual(set(form.fields["family"].queryset.values_list("id", flat=True)), {family_a.id})
    finally:
      set_current_tenant(None)
