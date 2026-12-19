"""
URL configuration for cousinsmatter project.

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/5.0/topics/http/urls/
Examples:
Function views
    1. Add an import:  from my_app import views
    2. Add a URL to urlpatterns:  path('', views.home, name='home')
Class-based views
    1. Add an import:  from other_app.views import Home
    2. Add a URL to urlpatterns:  path('', Home.as_view(), name='home')
Including another URLconf
    1. Import the include() function: from django.urls import include, path
    2. Add a URL to urlpatterns:  path('blog/', include('blog.urls'))
"""

from django.contrib import admin
from django.urls import include, path
from django.conf import settings
from django.conf.urls.static import static
from django.contrib.auth import views as auth_views
from django.views.generic.base import TemplateView
from core.views.views_general import download_protected_media, download_public_media, health, qhealth
from pages.views import flatpage as tenant_flatpage
from core.views.views_general import PasswordResetView
from members.views import views_registration
from tenants.views import views_home

# from django.utils.translation import gettext_lazy as _

# admin.site.index_title = _('My Index Title')
# admin.site.site_header = _('My Site Administration')
# admin.site.site_title = _('My Site Management')

urlpatterns = (
  [
    path("", include("core.urls")),
    path("members/", include("members.urls")),
    path("posts/", include("forum.urls")),
    path("chat/", include("chat.urls")),
    path("galleries/", include("galleries.urls")),
    path("polls/", include("polls.urls")),
    path("genealogy/", include("genealogy.urls")),
    path("admin/", admin.site.urls),
    path(
      "password/change/",
      auth_views.PasswordChangeView.as_view(template_name="members/login/password_change.html"),
      name="change_password",
    ),
    path(
      "password-reset/<uidb64>/<token>/",
      auth_views.PasswordResetConfirmView.as_view(template_name="members/login/password_reset_confirm.html"),
      name="password_reset_confirm",
    ),
    path(
      "password/reset",
      # auth_views.PasswordResetView.as_view(template_name='members/login/password_reset.html',
      # Use self defined view which only redefines the form.
      PasswordResetView.as_view(
        template_name="members/login/password_reset.html",
        html_email_template_name="members/email/password_reset_email.html",
      ),
      name="reset_password",
    ),
    path(
      "password-reset/done/",
      auth_views.PasswordResetDoneView.as_view(template_name="members/login/password_reset_done.html"),
      name="password_reset_done",
    ),
    path(
      "password-reset/completed/",
      auth_views.PasswordResetCompleteView.as_view(template_name="members/login/password_reset_complete.html"),
      name="password_reset_complete",
    ),
    # Must precede the package include: a second click on a valid link raises
    # UserAlreadyActive, which the package view does not handle (500).
    path(
      "verification/user/verify-email/<useremail>/<usertoken>/",
      views_registration.verify_email_link,
      name="verify-email",
    ),
    path("verification/", include("verify_email.urls")),
    path(
      "robots.txt",
      TemplateView.as_view(template_name="core/robots.txt", content_type="text/plain"),
    ),
    path("captcha/", include("captcha.urls")),
    path(
      f"{settings.MEDIA_URL[1:]}<path:media>",
      download_protected_media,
      name="get_protected_media",
    ),
    path(
      f"{settings.PUBLIC_MEDIA_URL[1:]}<path:media>",
      download_public_media,
      name="get_public_media",
    ),
    # tenant-aware flatpage view — never include django.contrib.flatpages.urls,
    # its fallback queries the global (unscoped) django_flatpage table
    path(
      f"{settings.PAGES_URL_PREFIX}<path:url>",
      tenant_flatpage,
      name="django.contrib.flatpages.views.flatpage",
    ),
    path("pages-edit/", include("pages.urls")),
    path("troves/", include("troves.urls")),
    path("classified-ads/", include("classified_ads.urls")),
    path("i18n/", include("django.conf.urls.i18n")),
    path("accounts/", include("allauth.urls")),
    # uptime monitors probe these without a trailing slash and do not follow the 301
    path("health/", health, name="health"),
    path("health", health),
    path("qhealth/", qhealth, name="qhealth"),
    path("qhealth", qhealth),
  ]
  # Multi-tenancy is an opt-in product feature: the whole /tenants/ surface
  # (family signup + management UI) 404s at URL resolution when the flag is off.
  + ([path("tenants/", include("tenants.urls"))] if settings.MULTI_TENANT_ENABLED else [])
  # Tenant-scoped anonymous surfaces (family home + join request). Always
  # mounted: without multi-tenancy the views resolve the default tenant.
  # Kept last — tenant-home is a catch-all.
  + [
    path(
      "<slug:slug>/join/",
      views_registration.TenantJoinRequestView.as_view(),
      name="tenant-join",
    ),
    path("<slug:slug>/", views_home.TenantHomeView.as_view(), name="tenant-home"),
  ]
  + static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
  + static(settings.PUBLIC_MEDIA_URL, document_root=settings.MEDIA_ROOT)
)

if settings.DEBUG_TOOLBAR:
  from debug_toolbar.toolbar import debug_toolbar_urls

  urlpatterns = [
    *urlpatterns,
  ] + debug_toolbar_urls()
