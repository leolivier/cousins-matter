import logging
from datetime import date, timedelta

from django.db.models import Case, DateField, F, IntegerField, Value, When
from django.db.models.functions import Cast, ExtractDay, ExtractMonth
from django.utils.translation import gettext as _

from core.mailer import send_mail_async
from core.utils import MakeDate
from tenants.authz import is_tenant_admin
from tenants.settings_overrides import tenant_setting
from ..account import ensure_unverified_email, ensure_verified_email
from ..models import Member

logger = logging.getLogger(__name__)


def do_activate_member(member, request):
  """activate the member with username"""
  if member.is_dead:
    return ("error", _("Error: Cannot activate a dead member"))
  elif member.is_active:
    if member.member_manager is not None:
      member.member_manager = None
      member.save()
    return ("error", _("Error: Member already active"))
  elif not member.email:
    return ("error", _("Error: Member without email cannot be activated"))
  elif is_tenant_admin(request.user):
    # Tenant admins and platform superusers activate immediately: no
    # verification-email round-trip.
    member.member_manager = None  # explicit; do not rely on clean() auto-clear
    member.is_active = True
    member.save(update_fields=["is_active", "member_manager"])
    ensure_verified_email(member)
    logger.info(f"Member {member.username} activated by admin {request.user.username}")
    return ("success", _("Member account activated successfully. The member can now sign in."))
  else:
    address = ensure_unverified_email(member)
    address.send_confirmation(request, signup=True)
    logger.info(f"Member {member.username} activated by {request.user.username}")
    return (
      "success",
      _(
        "Member account successfully activated. The owner of the account will now receive an email "
        "containing an activation link then will be redirected to the password reset screen."
      ),
    )


def get_birthdays(ndays):
  """
  Return the members with their birthday in the next ndays days
  (or previous ndays days if ndays <0)
  """
  today = date.today()
  end_date = today + timedelta(days=ndays)
  start_date, stop_date = sorted((today, end_date))

  bdays = []
  # the range can span the new year: birthdays fall in either year
  for year in range(start_date.year, stop_date.year + 1):
    members = (
      Member.objects
      .only("id", "first_name", "last_name", "birthdate")
      .filter(is_dead=False)
      .annotate(
        birthday=Case(
          # Manages only Feb 29th bithdate when the current year is not a leap year
          # i.e. on a non-leap year, a Feb 29th bithdate is considered as a Feb 28th birthdate
          When(
            birthdate__month=2,
            birthdate__day=29,
            then=MakeDate(
              Value(year),
              Value(2),
              Value(28 if year % 4 != 0 else 29),
            ),
          ),
          default=MakeDate(
            Value(year),
            Cast(ExtractMonth(F("birthdate")), output_field=IntegerField()),
            Cast(ExtractDay(F("birthdate")), output_field=IntegerField()),
          ),
          output_field=DateField(),
        )
      )
      .filter(birthday__range=(start_date, stop_date))
    )
    bdays.extend((m, (m.birthday - today).days) for m in members)

  bdays.sort(key=lambda item: item[1])
  return bdays


# Allowlist of sortable columns: maps the GET `member_sort` value to the model
# fields used for ordering. Also guards against arbitrary order_by fields.
MEMBER_SORT_FIELDS = {
  "first_name": ["first_name"],
  "last_name": ["last_name"],
  "birthdate": ["birthdate"],
  "is_active": ["is_active"],
}


def get_members_page_queryset(query, sort_by: str | None, order: str):
  members = Member.objects.fuzzy_search(query) if query else Member.objects.all()
  lsort_by = MEMBER_SORT_FIELDS.get(sort_by or "", ["last_name", "first_name"])  # default sort
  if order:
    lsort_by = [order + s for s in lsort_by]
  return members.order_by(*lsort_by)


def do_init_member(member: Member, user_id: int):
  # if new managed member is created, it must be inactivated
  member.is_active = False
  # force member_manager to the logged in user
  member.member_manager = Member.objects.get(id=user_id)
  member.save(update_fields=["is_active", "member_manager"])


def do_notify_death(dead_member: Member, sender: Member, deathdate: date, message: str):
  # Send email to the member's tenant admins (fallback: platform superusers).
  from tenants.authz import admin_or_superusers

  emails = [a.email for a in admin_or_superusers(dead_member.tenant) if a.email]

  if emails:
    from django.template.loader import render_to_string

    subject = _("Death notification for %(member)s") % {"member": dead_member.full_name}
    email_context = {
      "member": dead_member,
      "sender": sender,
      "deathdate": deathdate,
      "message": message,
      "site_name": tenant_setting("site_name"),
    }

    html_message = render_to_string("members/email/notify_death_email.html", email_context)

    from django.utils.html import strip_tags

    plain_message = strip_tags(html_message)

    send_mail_async(
      subject,
      plain_message,
      recipient_list=emails,
      html_message=html_message,
    )


def do_toggle_follow(followed: Member, follower: Member, follower_url: str):

  if followed == follower:
    return ("error", _("You can't follow yourself!"))
  elif followed.followers.filter(id=follower.id).exists():
    followed.followers.remove(follower)
    # no notification here?
    return ("success", _("You are no longer following %(followed_name)s") % {"followed_name": followed.full_name})
  elif followed.is_dead:
    return ("error", _("Error: You can't follow dead people"))
  else:
    followed.followers.add(follower)
    # send email to followed to tell him/her someone is following him/her
    title = _("You have a new follower!")
    message = _("%(follower_name)s is now following you!") % {"follower_name": follower.full_name}

    from django.template.loader import render_to_string

    send_mail_async(
      title,
      message,
      recipient_list=[followed.email],
      html_message=render_to_string(
        "members/email/new_follower.html",
        {
          "title": title,
          "follower_name": follower.full_name,
          "followed_name": followed.full_name,
          "follower_url": follower_url,
          "site_name": tenant_setting("site_name"),
        },
      ),
    )
    return ("success", _("You are now following %(followed_name)s") % {"followed_name": followed.full_name})
