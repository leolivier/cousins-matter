import os

from allauth.account.forms import LoginForm, SignupForm
from allauth.core import context as allauth_context
from allauth.socialaccount.forms import SignupForm as SocialSignupForm
from captcha.fields import CaptchaField
from django import forms
from django.conf import settings
from django.contrib.auth.forms import UserChangeForm, UserCreationForm
from django.core.exceptions import ValidationError
from django.urls import reverse
from django.utils.safestring import mark_safe
from django.utils.translation import gettext_lazy as _

from core.utils import check_file_size, privacy_policy_url
from core.widgets import BulmaCalendar, RichTextarea
from tenants.models import Tenant
from tenants.scoping import tenant_context

from .account import clear_invitation, ensure_verified_email, get_invitation
from .models import Address, Family, Member
from .widgets import FieldLinkWrapper


class MemberFormMixin:
  def initialize_fields(self, *args, **kwargs):
    # Address/Family are tenant-scoped, but ModelForm builds FK choice querysets
    # once at class-definition time (no request tenant yet). Reset them here, per
    # instance, so the dropdowns only offer the current tenant's rows.
    self.fields["address"].queryset = Address.objects.all()
    self.fields["family"].queryset = Family.objects.all()
    can_change_family = self.instance and self.instance.family
    self.fields["family"].widget = FieldLinkWrapper(
      self.fields["family"].widget,
      can_add_related=True,
      can_change_related=can_change_family,
      add_url=reverse("members:modal_create_family"),
      change_url=reverse("members:modal_update_family", args=[self.instance.family.pk]) if can_change_family else None,
      add_title=_("New Family"),
      change_title=_("Change Family"),
    )
    can_change_address = self.instance and self.instance.address
    self.fields["address"].widget = FieldLinkWrapper(
      self.fields["address"].widget,
      can_add_related=True,
      can_change_related=can_change_address,
      add_url=reverse("members:modal_create_address"),
      change_url=reverse("members:modal_update_address", args=[self.instance.address.pk]) if can_change_address else None,
      add_title=_("New Address"),
      change_title=_("Change Address"),
    )
    # Optional on the model, required on member-facing forms.
    self.fields["first_name"].required = True
    self.fields["last_name"].required = True
    # we don't need the password field, it's useless and harmful
    # the generated code is wrong (it creates a link to f"../../{self.instance.pk}/password/")
    # which is not what we want, and furthermore we have a link to change password in the template
    # so we remove the password field
    if "password" in self.fields:
      del self.fields["password"]
    # description is a rich text field
    if "description" in self.fields:
      self.fields["description"].widget = RichTextarea()
    # remove death date field from profile page
    if isinstance(self, MemberUpdateForm) and self.is_profile_form:
      del self.fields["deathdate"]

    if "birthdate" in self.fields:
      self.fields["birthdate"].widget = BulmaCalendar()
      self.fields["birthdate"].required = True

    if "deathdate" in self.fields:
      self.fields["deathdate"].widget = BulmaCalendar()

  def clean_avatar(self):
    avatar = self.cleaned_data["avatar"]
    # print(f"Validating avatar for {self.instance.full_name} in {avatar}")
    if "avatar" not in self.changed_data:
      # print("No change in avatar, skipping validation")
      return avatar
    try:
      # issue #150: avatar can be a boolean when trying to delete it
      if type(avatar) is bool and not avatar:
        self.instance.delete_avatar()  # this will delete the avatar and the minified avatar:
        return None
      # validate file size
      if len(avatar) > settings.AVATAR_MAX_SIZE:
        nMB = settings.AVATAR_MAX_SIZE / 1024 / 1024
        raise forms.ValidationError(f"Avatar file size may not exceed {nMB} bytes.")

    except AttributeError:
      """
        Handles case when we are updating the member
        and do not supply a new avatar
        """
      pass

    return avatar

  def clean_email(self):
    """Email is the global login key: unique across tenants, and mandatory
    for active members (DB constraints member_email_uniq /
    member_active_needs_email turn violations into IntegrityError; these
    checks turn them into proper form errors)."""
    email = self.cleaned_data.get("email")
    if email:
      taken = Member.unscoped.filter(email__iexact=email).exclude(pk=self.instance.pk)
      if taken.exists():
        raise forms.ValidationError(_("A member with this email already exists."))
    elif self.instance.pk and self.instance.is_active:
      raise forms.ValidationError(_("An active member must have an email."))
    return email

  def init_privacy_field(self):
    "Initialize the privacy consent field with a link to the privacy policy and force it to be required"
    privacy_url = privacy_policy_url()
    self.fields["privacy_consent"].label = mark_safe(
      _("By checking this box, you agree to this site's <a target='blank' href='%(privacy_url)s'>privacy policy</a>")
      % {"privacy_url": privacy_url}
    )  # nosec
    self.fields["privacy_consent"].required = True


class MemberLoginForm(LoginForm):
  """allauth login form with the project's inactive-account message.

  Both auth backends reject inactive members inside ``authenticate()``, so
  allauth's generic invalid-credentials error would hide the inactive state.
  Reveal it only when the password matches (no account enumeration).
  """

  def clean(self):
    login = self.cleaned_data.get("login")
    password = self.cleaned_data.get("password")
    if login and password:
      for member in Member.unscoped.filter(email__iexact=login):
        if not member.is_active and member.check_password(password):
          raise ValidationError(
            _("This account is not yet active. Please use the invitation link sent to you by email."),
            code="inactive",
          )
    return super().clean()


class MemberRegistrationForm(MemberFormMixin, UserCreationForm):
  class Meta:
    model = Member
    localized_fields = "__all__"
    fields = [
      "username",
      "email",
      "password1",
      "password2",
      "first_name",
      "last_name",
      "avatar",
      "birthdate",
      "address",
      "phone",
      "description",
      "hobbies",
      "website",
      "family",
      "email_batch_frequency",
      "privacy_consent",
    ]

  def __init__(self, *args, **kwargs):
    super(UserCreationForm, self).__init__(*args, **kwargs)
    self.initialize_fields(*args, **kwargs)
    # Optional on the model, required for account creation.
    self.fields["email"].required = True
    self.init_privacy_field()


class MemberSignupForm(SignupForm, MemberFormMixin):
  """allauth signup form carrying the member profile fields and invitation binding."""

  first_name = forms.CharField(label=_("First name"), max_length=150, required=True)
  last_name = forms.CharField(label=_("Last name"), max_length=150, required=True)
  avatar = forms.ImageField(label=_("Avatar"), required=False)
  birthdate = forms.DateField(label=_("Birthdate"), required=True, widget=BulmaCalendar())
  address = forms.ModelChoiceField(queryset=Address.objects.all(), label=_("Address"), required=False)
  phone = forms.CharField(label=_("Phone"), max_length=20, required=False)
  description = forms.CharField(label=_("Description"), widget=RichTextarea(), required=False)
  hobbies = forms.CharField(label=_("Hobbies"), max_length=256, required=False)
  website = forms.URLField(label=_("Website"), required=False)
  family = forms.ModelChoiceField(queryset=Family.objects.all(), label=_("Family"), required=False)
  email_batch_frequency = forms.ChoiceField(
    label=_("Email frequency"),
    choices=Member.FREQUENCY_CHOICES,
    required=False,
    initial=Member.FREQUENCY_IMMEDIATE,
  )
  privacy_consent = forms.BooleanField(label=_("Privacy consent"), required=True)
  field_order = [
    "username",
    "email",
    "password1",
    "password2",
    "first_name",
    "last_name",
    "avatar",
    "birthdate",
    "address",
    "phone",
    "description",
    "hobbies",
    "website",
    "family",
    "email_batch_frequency",
    "privacy_consent",
  ]

  def __init__(self, *args, **kwargs):
    super().__init__(*args, **kwargs)
    request = getattr(allauth_context, "request", None)
    invitation = get_invitation(request) if request else None
    if invitation:
      self.initial.setdefault("email", invitation["email"])
      if invitation.get("name"):
        parts = invitation["name"].split(None, 1)
        self.initial.setdefault("first_name", parts[0])
        if len(parts) > 1:
          self.initial.setdefault("last_name", parts[1])
    self.instance = Member()
    # Anonymous signup: activate the invitation's tenant while field querysets
    # are built, else address/family choices would be unscoped across tenants.
    tenant = None
    if invitation:
      tenant = Tenant(pk=invitation["tenant_id"]) if invitation.get("tenant_id") else Tenant.get_default()
    with tenant_context(tenant):
      self.initialize_fields(*args, **kwargs)
    self.init_privacy_field()

  def clean_email(self):
    email = self.cleaned_data.get("email", "").lower()
    if email and Member.unscoped.filter(email__iexact=email).exists():
      raise forms.ValidationError(_("A member with this email already exists."))
    return super().clean_email()

  def save(self, request):
    user = super().save(request)
    for field in (
      "first_name",
      "last_name",
      "avatar",
      "birthdate",
      "address",
      "phone",
      "description",
      "hobbies",
      "website",
      "family",
      "privacy_consent",
    ):
      setattr(user, field, self.cleaned_data[field])
    user.email_batch_frequency = self.cleaned_data.get("email_batch_frequency") or Member.FREQUENCY_IMMEDIATE
    invitation = get_invitation(request)
    verified = bool(invitation and user.email and user.email.lower() == invitation["email"].lower())
    user.is_active = verified
    user.save()
    if verified:
      ensure_verified_email(user)
    if invitation:
      clear_invitation(request)
    return user


class MemberSocialSignupForm(MemberFormMixin, SocialSignupForm):
  first_name = forms.CharField(label=_("First name"), max_length=150, required=True)
  last_name = forms.CharField(label=_("Last name"), max_length=150, required=True)
  avatar = forms.ImageField(label=_("Avatar"), required=False)
  birthdate = forms.DateField(label=_("Birthdate"), required=True, widget=BulmaCalendar())
  address = forms.ModelChoiceField(queryset=Address.objects.all(), label=_("Address"), required=False)
  phone = forms.CharField(label=_("Phone"), max_length=20, required=False)
  description = forms.CharField(label=_("Description"), widget=RichTextarea(), required=False)
  hobbies = forms.CharField(label=_("Hobbies"), max_length=1024, required=False)
  website = forms.URLField(label=_("Website"), required=False)
  family = forms.ModelChoiceField(queryset=Family.objects.all(), label=_("Family"), required=False)
  email_batch_frequency = forms.ChoiceField(
    label=_("Email frequency"),
    choices=Member.FREQUENCY_CHOICES,
    required=False,
    initial=Member.FREQUENCY_IMMEDIATE,
  )
  privacy_consent = forms.BooleanField(label=_("Privacy consent"), required=True)

  def __init__(self, *args, **kwargs):
    super().__init__(*args, **kwargs)
    # Pre-fill from social login
    user = self.sociallogin.user
    if user:
      if not self.initial.get("first_name"):
        self.initial["first_name"] = getattr(user, "first_name", "")
      if not self.initial.get("last_name"):
        self.initial["last_name"] = getattr(user, "last_name", "")

    # For MemberFormMixin.initialize_fields
    self.instance = self.sociallogin.user
    self.initialize_fields(*args, **kwargs)
    self.init_privacy_field()

  def save(self, request):
    user = super().save(request)
    # Update user with extra fields
    user.first_name = self.cleaned_data["first_name"]
    user.last_name = self.cleaned_data["last_name"]
    user.avatar = self.cleaned_data["avatar"]
    user.birthdate = self.cleaned_data["birthdate"]
    user.address = self.cleaned_data["address"]
    user.phone = self.cleaned_data["phone"]
    user.description = self.cleaned_data["description"]
    user.hobbies = self.cleaned_data["hobbies"]
    user.website = self.cleaned_data["website"]
    user.family = self.cleaned_data["family"]
    user.email_batch_frequency = self.cleaned_data.get("email_batch_frequency") or Member.FREQUENCY_IMMEDIATE
    user.privacy_consent = self.cleaned_data["privacy_consent"]
    invitation = get_invitation(request)
    verified = bool(invitation and user.email and user.email.lower() == invitation["email"].lower())
    user.is_active = verified
    user.save()
    if verified:
      ensure_verified_email(user)
    if invitation:
      clear_invitation(request)
    return user


class MemberUpdateForm(MemberFormMixin, UserChangeForm):
  class Meta:
    model = Member
    localized_fields = "__all__"
    fields = [
      "username",
      "email",
      "first_name",
      "last_name",
      "avatar",
      "birthdate",
      "address",
      "phone",
      "description",
      "hobbies",
      "website",
      "family",
      "deathdate",
      "email_batch_frequency",
      "privacy_consent",
    ]
    exclude = ["password"]

  def __init__(self, *args, **kwargs):
    self.user = kwargs.pop("user", None)
    self.is_profile_form = kwargs.pop("is_profile", False)
    super().__init__(*args, **kwargs)
    self.initialize_fields(*args, **kwargs)
    # privacy consent belongs to the member themself: only ask on profile forms (own account),
    # never when an admin creates or edits another member
    if self.is_profile_form:
      # Email changes go through allauth's /accounts/email/ flow.
      self.fields.pop("email", None)
      self.init_privacy_field()
    else:
      del self.fields["privacy_consent"]
    # restrict deathdate to admins (platform superuser or tenant admin)
    if self.user and self.instance.is_active and not (self.user.is_superuser or getattr(self.user, "is_tenant_admin", False)):
      if "deathdate" in self.fields:
        del self.fields["deathdate"]
      if "is_dead" in self.fields:
        del self.fields["is_dead"]


class AddressUpdateForm(forms.ModelForm):
  class Meta:
    model = Address
    fields = "__all__"
    localized_fields = "__all__"
    exclude: list[str] = []


class FamilyUpdateForm(forms.ModelForm):
  class Meta:
    model = Family
    fields = "__all__"
    localized_fields = "__all__"
    exclude: list[str] = []

  def __init__(self, *args, **kwargs):
    super().__init__(*args, **kwargs)
    # Same class-definition-time queryset trap as the member form: scope the
    # parent choices to the current tenant per instance.
    self.fields["parent"].queryset = Family.objects.all()
    can_change_parent = self.instance and self.instance.parent
    self.fields["parent"].widget = FieldLinkWrapper(
      self.fields["parent"].widget,
      can_add_related=True,
      can_change_related=can_change_parent,
      name="parent-family",
      add_url=reverse("members:modal_create_family"),
      change_url=reverse("members:modal_update_family", args=[self.instance.parent.pk]) if can_change_parent else None,
      add_title=_("New Family"),
      change_title=_("Change Family"),
    )

  def clean_name(self):
    name = self.cleaned_data["name"].strip()
    if not name:
      raise forms.ValidationError(_("Family name cannot be empty"), code="empty")
    return name


class MemberInvitationForm(forms.Form):
  invited = forms.CharField(
    label=_("Name of the invited person (will appear in the received email)"),
    max_length=75,
  )
  email = forms.EmailField(label=_("Email to send invitation"), max_length=254)


class RegistrationRequestForm(forms.Form):
  name = forms.CharField(label=_("Your name"), max_length=254)
  email = forms.EmailField(label=_("Email where you will receive the link"), max_length=254)
  message = forms.CharField(label=_("Message to the administrator"), widget=forms.Textarea, max_length=2000)
  captcha = CaptchaField(label=_("Captcha (click on the image to refresh if you can't read it)"))


def validate_csv_extension(value):
  from django.core.exceptions import ValidationError

  ext = os.path.splitext(value.name)[1]
  if ext.lower() != ".csv":
    raise ValidationError("File must be a csv file")


def check_csv_file_size(file):
  return check_file_size(file, settings.MAX_CSV_FILE_SIZE)


class CSVImportMembersForm(forms.Form):
  csv_file = forms.FileField(
    label=_("CSV file"),
    help_text=_("The CSV file containing the members to import."),
    validators=[validate_csv_extension, check_csv_file_size],
    widget=forms.FileInput(attrs={"accept": ".csv"}),
  )
  activate_users = forms.BooleanField(label=_("Automatically activate imported users"), required=False)


class NotifyDeathForm(forms.Form):
  deathdate = forms.DateField(widget=BulmaCalendar(), label=_("Date of Death"), required=True)
  message = forms.CharField(
    widget=forms.Textarea(attrs={"rows": 4, "cols": 50, "placeholder": _("Any additional information...")}),
    label=_("Message (Optional)"),
    required=False,
  )


class ChangeManagerForm(forms.Form):
  """reassign an inactive member to another (active) manager"""

  new_manager = forms.ModelChoiceField(queryset=Member.objects.none(), label=_("Member manager"))

  def __init__(self, *args, member: Member, **kwargs):
    super().__init__(*args, **kwargs)
    field = self.fields["new_manager"]
    assert isinstance(field, forms.ModelChoiceField)  # nosec B101
    field.queryset = (
      Member.objects.filter(is_active=True, is_dead=False).exclude(pk=member.pk).order_by("last_name", "first_name")
    )
