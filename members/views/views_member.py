import logging

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import logout
from django.core.paginator import Page
from django.http import HttpResponseForbidden, JsonResponse
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.translation import gettext_lazy as _
from django.views import generic
from django_htmx.http import HttpResponseClientRedirect, HttpResponseClientRefresh

from core.utils import (
  PageOutOfBounds,
  Paginator,
  confirm_delete_modal,
)
from ..account import ensure_verified_email
from ..forms import ChangeManagerForm, MemberUpdateForm, NotifyDeathForm
from ..models import Family, Member
from ..services.members import (
  do_activate_member,
  get_members_page_queryset,
  do_init_member,
  do_notify_death,
)
from tenants.settings_overrides import tenant_setting

logger = logging.getLogger(__name__)


def validate_username(request):
  """Check username availability"""
  username = request.GET.get("username", None)
  response = {"is_taken": username != request.user.username and Member.objects.filter(username__iexact=username).exists()}
  return JsonResponse(response)


def validate_family_name(request):
  """Check family name availability"""
  family_name = request.GET.get("name", None)
  response = {"is_taken": Family.objects.filter(name__iexact=family_name).exists()}
  return JsonResponse(response)


def logout_member(request):
  logout(request)
  messages.success(request, _("You have been logged out"))
  return redirect("members:login")


def member_manager_name(member) -> str | None:
  return member.member_manager.full_name if member and member.member_manager else None


def get_search_query(request) -> str | None:
  """Get search query from request"""
  q = request.GET.get("q", "").strip()
  return q if len(q) > 2 else None  # return only if query is long enough


def get_members_page(request, page_num: int) -> Page:
  # print("request.GET", request.GET)

  q: str | None = get_search_query(request)
  sort_by = request.GET.get("member_sort")
  order = "-" if request.GET.get("toggle_slider") == "option2" else ""  # default is ascending
  members = get_members_page_queryset(q, sort_by, order)
  page_size = request.GET.get("page_size", settings.DEFAULT_MEMBERS_PAGE_SIZE)
  # print(f"page_size: {page_size}, page_num: {page_num}, sort_by: {sort_by}, filters: {filters}")
  return Paginator.get_page(
    request,
    object_list=members,
    page_num=page_num,
    reverse_link="members:members_page",
    default_page_size=page_size,
  )


class MembersView(generic.ListView):
  template_name = "members/members/members.html"
  model = Member

  def get(self, request, page_num=1):
    try:
      page = get_members_page(request, page_num)
      if request.htmx:
        return render(request, self.template_name + "#members_list", {"page": page, "members": page.object_list})
      return render(request, self.template_name, {"page": page, "members": page.object_list})
    except PageOutOfBounds as exc:
      return redirect(exc.redirect_to)


class ManagedMembersView(generic.ListView):
  """List the members managed by the logged-in user (issue 545)"""

  template_name = "members/members/managed_members.html"

  def get(self, request):
    members = request.user.managed_members.order_by("last_name", "first_name")
    return render(request, self.template_name, {"members": members})


class MemberDetailView(generic.DetailView):
  model = Member
  template_name = "members/members/member_detail.html"
  slug_field = "username"
  slug_url_kwarg = "username"

  def get_queryset(self):
    return Member.objects.select_related("member_manager", "address", "family")

  def get_context_data(self, **kwargs):
    member = self.object
    return super().get_context_data(**kwargs) | {
      "can_edit": _can_edit_member(self.request, member),
      "member_manager_name": member.member_manager.username if member.member_manager else None,
      "hobbies_list": [s.strip() for s in member.hobbies.split(",")] if member.hobbies else [],
      "notify_death_form": NotifyDeathForm(),
    }

  def get_absolute_url(self):
    return reverse("members:detail", kwargs={"username": self.object.username})


def check_before_member_creation(request):
  is_admin = request.user.is_superuser or getattr(request.user, "is_tenant_admin", False)
  if is_admin or tenant_setting("allow_members_to_create_members"):
    return None
  return HttpResponseForbidden(_("Only admins can create members"))


class CreateManagedMemberView(generic.CreateView):
  """View used to create a managed member"""

  model = Member
  template_name = "members/members/member_upsert.html"

  def check_before_creation(self, request):
    return check_before_member_creation(request)

  def get(self, request, *args, **kwargs):
    if (ko := self.check_before_creation(request)) is not None:
      return ko
    return render(
      request,
      self.template_name,
      {
        "form": MemberUpdateForm(),
        "title": _("Create Member"),
      },
    )

  def post(self, request, *args, **kwargs):
    if (ko := self.check_before_creation(request)) is not None:
      return ko
    form = MemberUpdateForm(request.POST, request.FILES)
    if form.is_valid():
      # atomic: a managed member is never left active without its member_manager
      with transaction.atomic():
        member = form.save()
        do_init_member(member, request.user.id)
      messages.success(request, _("Member successfully created"))
      return redirect("members:detail", username=member.username)

    return render(
      request,
      self.template_name,
      {
        "form": form,
        "title": _("Create Member"),
      },
    )


def _can_edit_member(request, member):
  if request.user.is_superuser or getattr(request.user, "is_tenant_admin", False):
    return True
  authorized_editor = member.member_manager or member
  return request.user.id == authorized_editor.id


class EditMemberView(generic.UpdateView):
  template_name = "members/members/member_upsert.html"
  title = _("Update Member Details")
  success_message = _("Member successfully updated")
  is_profile_view = False

  def get(self, request, username):
    member = get_object_or_404(Member.objects.select_related("member_manager"), username=username)
    if not _can_edit_member(request, member):
      messages.error(request, _("You do not have permission to edit this member."))
      return redirect("members:detail", username=member.username)

    return render(
      request,
      self.template_name,
      {
        "form": MemberUpdateForm(instance=member, is_profile=self.is_profile_view, user=request.user),
        "pk": username,
        "title": self.title,
        "member_manager_name": member_manager_name(member),
      },
    )

  def post(self, request, username):
    member = get_object_or_404(Member.objects.select_related("member_manager"), username=username)
    if not _can_edit_member(request, member):
      messages.error(request, _("You do not have permission to edit this member."))
      return redirect("members:detail", username=member.username)

    # create a form instance and populate it with data from the request on existing member
    form = MemberUpdateForm(
      request.POST,
      request.FILES,
      instance=member,
      is_profile=self.is_profile_view,
      user=request.user,
    )

    if form.is_valid():
      changed_email = "email" in form.changed_data
      try:
        member = form.save()
        if changed_email and member.is_active:
          # Admin/manager edits vouch for the new address (allauth EmailAddress must match).
          ensure_verified_email(member)
        messages.success(request, self.success_message)
      except PermissionError as e:
        messages.error(request, str(e))
        return render(
          request,
          self.template_name,
          {
            "form": form,
            "pk": username,
            "title": self.title,
            "member_manager_name": member_manager_name(member),
          },
        )

      return redirect("members:detail", username=member.username)

    else:
      logger.error(f"u_form error: {form.errors}")
      return render(
        request,
        self.template_name,
        {
          "form": form,
          "pk": username,
          "title": self.title,
          "member_manager_name": member_manager_name(member),
        },
      )


class EditProfileView(EditMemberView):
  """change the profile of the logged user (ie request.user.id = member.id)"""

  template_name = "members/members/member_upsert.html"
  title = _("My Profile")
  success_message = _("Profile successfully updated")
  is_profile_view = True

  def get(self, request):
    return super().get(request, request.user.username)

  def post(self, request):
    return super().post(request, request.user.username)


def delete_member(request, username):
  assert request.htmx  # nosec B101
  member = get_object_or_404(Member, username=username)
  if not _can_edit_member(request, member):
    messages.error(request, _("You do not have permission to delete this member."))
    return redirect("members:detail", username=member.username)
  if request.method == "POST":
    member.delete()
    messages.info(request, _("Member deleted"))
    return HttpResponseClientRedirect(reverse("members:members"))
  if member.id == request.user.id:
    delete_title = _("Delete my account")
    delete_msg = _("Are you sure you want to delete your account and all associated data? This is irrecoverable!")
  else:
    delete_title = _("Delete member")
    delete_msg = _("Are you sure you want to delete %(name)s's account and all associated data?") % {"name": member.full_name}
  return confirm_delete_modal(request, delete_title, delete_msg, member.full_name)


DEFAULT_SEARCH_MEMBERS_TEMPLATE = "members/members/members.html#members_content"
SEARCH_MEMBERS_TEMPLATES = {
  DEFAULT_SEARCH_MEMBERS_TEMPLATE,
  "chat/private/add-member.html#member_search_results",
  "members/members/manager_search_results.html",
}


def search_members(request):
  assert request.htmx  # nosec B101
  query = get_search_query(request)
  render_with = request.GET.get("render_with", DEFAULT_SEARCH_MEMBERS_TEMPLATE)
  if render_with not in SEARCH_MEMBERS_TEMPLATES:
    render_with = DEFAULT_SEARCH_MEMBERS_TEMPLATE
  page_num = request.GET.get("page_num", 1)
  render_empty_query = request.GET.get("render_empty_query", "true")
  logger.debug(f"search_members: query={query}, render_with={render_with}, page_num={page_num}")

  if query:
    members = Member.objects.fuzzy_search(query)[:12]
    # for m in list(members):
    #   print(m.full_name, "similarity", m.similarity)
    context = {"members": members, "page": None, "page_num": page_num}

  else:
    if render_empty_query == "true":
      try:
        page = get_members_page(request, page_num)
      except PageOutOfBounds:
        page = get_members_page(request, 1)

      context = {"members": page.object_list, "page": page, "page_num": page.number}

    else:
      context = {"members": None, "page": None, "page_num": None}

  return render(request, render_with, context)


def change_member_manager(request, username):
  """reassign an inactive member to another manager (issue 545)"""
  member = get_object_or_404(Member, username=username)
  is_admin = request.user.is_superuser or getattr(request.user, "is_tenant_admin", False)
  if not is_admin and request.user.id != getattr(member.member_manager, "id", None):
    messages.error(request, _("You do not have permission to edit this member."))
    return redirect("members:detail", username=member.username)

  if request.method == "POST":
    form = ChangeManagerForm(request.POST, member=member)
    if form.is_valid():
      member.member_manager = form.cleaned_data["new_manager"]
      member.save(update_fields=["member_manager"])
      messages.success(
        request,
        _("%(member)s is now managed by %(manager)s")
        % {"member": member.full_name, "manager": member.member_manager.full_name},
      )
      return HttpResponseClientRefresh()
    return render(request, "members/members/change_member_manager.html", {"member": member, "form": form})
  return render(
    request, "members/members/change_member_manager.html", {"member": member, "form": ChangeManagerForm(member=member)}
  )


def notify_death(request, username):
  member = get_object_or_404(Member, username=username)
  if request.method == "POST":
    deathdate = request.POST.get("deathdate")
    if not deathdate:
      messages.error(request, _("Please provide a death date."))
      return HttpResponseClientRefresh()

    message = request.POST.get("message")

    do_notify_death(member, request.user, deathdate, message)

    messages.success(request, _("The administrator has been notified."))
    return HttpResponseClientRefresh()

  return render(request, "members/members/notify_death_form.html", {"member": member})


def activate_member(request, username):
  """activate the member with username; asks for confirmation first"""
  member = get_object_or_404(Member, username=username)
  if request.method == "POST":
    (status, message) = do_activate_member(member, request)
    if status == "error":
      messages.error(request, message)
    elif status == "success":
      messages.success(request, message)
    if request.htmx:
      return HttpResponseClientRefresh()
    return redirect(reverse("members:detail", kwargs={"username": member.username}))
  if request.htmx:
    return confirm_delete_modal(
      request,
      _("Activate Account"),
      _("Are you sure you want to activate the account of %(name)s?") % {"name": member.full_name},
      button_text=_("Activate Account"),
      button_icon="activate-member",
      button_class="is-primary",
    )
  # direct navigation: never activate without confirmation
  return redirect(reverse("members:detail", kwargs={"username": member.username}))
