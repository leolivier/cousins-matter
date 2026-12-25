import logging
from django.conf import settings
from django.shortcuts import redirect
from django.contrib import messages
from django.utils.translation import gettext_lazy as _
from allauth.account.adapter import DefaultAccountAdapter
from allauth.account.utils import has_verified_email
from allauth.core.exceptions import ImmediateHttpResponse
from allauth.socialaccount.adapter import DefaultSocialAccountAdapter
from tenants.models import Tenant
from tenants.rls import set_rls_tenant
from tenants.scoping import set_current_tenant
from .account import clear_invitation, ensure_verified_email, get_invitation
from .models import Member
from .registration_link_manager import RegistrationLinkManager

logger = logging.getLogger(__name__)


class CustomAccountAdapter(DefaultAccountAdapter):
  error_messages = {
    **DefaultAccountAdapter.error_messages,
    "email_password_mismatch": _("Please enter a correct email and password. Note that both fields may be case-sensitive."),
  }

  def is_open_for_signup(self, request):
    # Only invited visitors may reach allauth's signup view.
    return get_invitation(request) is not None

  def new_user(self, request):
    user = super().new_user(request)
    # Pending accounts stay inactive (and managed like any inactive member)
    # until the invitation/email confirmation activates them.
    user.is_active = False
    invitation = get_invitation(request)
    if invitation and invitation["tenant_id"]:
      user.tenant_id = invitation["tenant_id"]
    return user

  def pre_login(
    self,
    request,
    user,
    *,
    email_verification,
    signal_kwargs,
    email,
    signup,
    redirect_url,
  ):
    # A just-signed-up inactive account must reach allauth's mandatory email
    # verification stage (which sends the confirmation mail and blocks login).
    if not user.is_active and signup and not has_verified_email(user, email):
      return None
    return super().pre_login(
      request,
      user,
      email_verification=email_verification,
      signal_kwargs=signal_kwargs,
      email=email,
      signup=signup,
      redirect_url=redirect_url,
    )


class CustomSocialAccountAdapter(DefaultSocialAccountAdapter):
  def pre_social_login(self, request, sociallogin):
    """
    Intervene after social auth but before account is created/connected.
    We check for an existing invited user in the session.
    """
    # 1. Look for email in social provider
    email = sociallogin.user.email
    if not email:
      messages.error(request, _("The identity provider did not provide an email address."))
      raise ImmediateHttpResponse(redirect("members:login"))

    # 2. Check if user already exists
    try:
      member = Member.objects.get(email=email)

      # If already active, connect the social account to the existing member
      # so allauth logs them in directly instead of showing the signup form.
      if member.is_active:
        sociallogin.connect(request, member)
        return

      # Check for invitation in session
      ok, _tenant_id = self._check_invitation(request, email, clear=True)
      if ok:
        # Valid invitation found! Link and activate.
        sociallogin.connect(request, member)
        member.is_active = True
        member.save()
        ensure_verified_email(member)
        logger.info(f"Member {member.username} activated via social login ({email})")
        return
      else:
        messages.error(
          request,
          _("This account is not yet active. Please use the invitation link sent to you by email."),
        )
        raise ImmediateHttpResponse(redirect("members:login"))

    except Member.DoesNotExist:
      # Case: No such member in DB yet.
      # If they have a valid invitation in session, we allow the signup.
      # Keep the invitation in session until the social signup form is saved,
      # so allauth's is_open_for_signup() and signup hooks can validate it.
      ok, tenant_id = self._check_invitation(request, email, clear=False)
      if ok:
        # Mark the new user as active so allauth creates it as such, and place
        # it on the invitation's tenant (the request is anonymous).
        sociallogin.user.is_active = True
        if tenant_id:
          sociallogin.user.tenant_id = tenant_id
        logger.info(f"New member signup allowed via social login with invitation ({email})")
        return
      else:
        messages.error(request, _("No invitation found for this email address. Please request an invitation first."))
        raise ImmediateHttpResponse(redirect("members:login"))

  def save_user(self, request, sociallogin, form=None):
    user = super().save_user(request, sociallogin, form=form)
    invitation = get_invitation(request)
    if invitation and user.email and user.email.lower() == invitation["email"].lower():
      user.is_active = True
      user.save(update_fields=["is_active"])
      ensure_verified_email(user)
    elif user.is_active:
      user.is_active = False
      user.save(update_fields=["is_active"])
    if form is None:
      clear_invitation(request)
    return user

  def get_signup_form_initial_data(self, sociallogin):
    # Activate the invitation's tenant before the signup form is built: its
    # address/family choice querysets are captured during form __init__ and
    # would be unscoped (all tenants) otherwise. The request is anonymous, so
    # the middleware hasn't set a tenant; both layers are restored when the
    # middleware finishes the request.
    tenant_id = getattr(sociallogin.user, "tenant_id", None)
    tenant = Tenant(pk=tenant_id) if tenant_id else Tenant.get_default()
    set_current_tenant(tenant)
    set_rls_tenant(tenant.pk)
    return super().get_signup_form_initial_data(sociallogin)

  def _check_invitation(self, request, email, clear=False):
    """Checks for a valid invitation for ``email`` in the session.

    Returns ``(ok, tenant_id)``: ``ok`` when the (email, tenant, token) triple
    validates; ``tenant_id`` is the invitation's tenant (or ``None``).
    """
    invitation_token = request.session.get("invitation_token")
    invitation_email = request.session.get("invitation_email")
    invitation_tenant_id = request.session.get("invitation_tenant_id")
    invitation_name = request.session.get("invitation_name")

    if invitation_token and invitation_email == email:
      if RegistrationLinkManager().check_invitation(email, invitation_tenant_id, invitation_token, invitation_name):
        if clear:
          request.session.pop("invitation_token", None)
          request.session.pop("invitation_email", None)
          request.session.pop("invitation_tenant_id", None)
          request.session.pop("invitation_name", None)
        return True, invitation_tenant_id
    return False, None

  def list_providers(self, request):
    providers = super().list_providers(request)
    for p in providers:
      p.confirm_login = not settings.SOCIALACCOUNT_AUTO_SIGNUP
    return providers
