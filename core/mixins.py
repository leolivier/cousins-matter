from functools import wraps

from django.contrib.auth.decorators import login_not_required
from django.contrib.auth.mixins import PermissionRequiredMixin
from django.core.exceptions import PermissionDenied
from django.utils.translation import gettext as _

from tenants.authz import is_tenant_admin


class LoginNotRequiredMixin:
  """
  Mixin to exempt a view from the LoginRequiredMiddleware.
  """

  @classmethod
  def as_view(cls, *args, **kwargs):
    view = super().as_view(*args, **kwargs)
    return login_not_required(view)


class OnlyAdminMixin(PermissionRequiredMixin):
  """Allows platform superusers and tenant admins; denies everyone else."""

  raise_exception = True

  def has_permission(self):
    user = self.request.user
    return user.is_authenticated and (user.is_superuser or getattr(user, "is_tenant_admin", False))


def admin_required(view_func):
  """Restrict a function-based view to platform superusers and tenant admins."""

  @wraps(view_func)
  def _wrapped(request, *args, **kwargs):
    if not is_tenant_admin(request.user):
      raise PermissionDenied(_("Only family administrators can perform this action."))
    return view_func(request, *args, **kwargs)

  return _wrapped
