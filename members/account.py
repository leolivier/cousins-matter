"""allauth glue: invitation session, verified email sync, email-confirmed activation."""

from allauth.account.models import EmailAddress
from allauth.account.signals import email_confirmed
from django.dispatch import receiver

from .registration_link_manager import RegistrationLinkManager

_INVITATION_SESSION_KEYS = ("invitation_token", "invitation_email", "invitation_tenant_id", "invitation_name")


def store_invitation(request, token, email, tenant_id, name):
  request.session["invitation_token"] = token
  request.session["invitation_email"] = email
  request.session["invitation_tenant_id"] = tenant_id
  request.session["invitation_name"] = name


def clear_invitation(request):
  for key in _INVITATION_SESSION_KEYS:
    request.session.pop(key, None)


def get_invitation(request):
  """Return the validated invitation stored in the session, or None."""
  session = getattr(request, "session", None)
  if session is None:
    return None
  token = session.get("invitation_token")
  email = session.get("invitation_email")
  tenant_id = session.get("invitation_tenant_id")
  name = session.get("invitation_name")
  if token and email and RegistrationLinkManager().check_invitation(email, tenant_id, token, name):
    return {"token": token, "email": email, "tenant_id": tenant_id, "name": name}
  return None


def ensure_verified_email(member, email=None):
  """Make ``email`` the member's single verified primary allauth email address."""
  email = (email or member.email or "").strip().lower()
  if not email:
    return None
  address, _created = EmailAddress.objects.update_or_create(
    user=member,
    email=email,
    defaults={"primary": True, "verified": True},
  )
  EmailAddress.objects.filter(user=member).exclude(pk=address.pk).delete()
  return address


def ensure_unverified_email(member):
  """Return an unverified EmailAddress for the member's current email, creating it if needed."""
  email = (member.email or "").strip().lower()
  if not email:
    return None
  address, _created = EmailAddress.objects.get_or_create(
    user=member, email=email, defaults={"primary": False, "verified": False}
  )
  if not address.primary:
    EmailAddress.objects.filter(user=member, primary=True).exclude(pk=address.pk).update(primary=False)
    address.primary = True
    address.save(update_fields=["primary"])
  return address


@receiver(email_confirmed)
def activate_member_on_email_confirmed(sender, request, email_address, **kwargs):
  """Activate an inactive member once allauth confirms their email address."""
  member = email_address.user
  if member.is_dead or member.is_active:
    return
  member.is_active = True
  member.save()
