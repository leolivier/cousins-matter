"""
Django basic settings for cousinsmatter project.
"""

from pathlib import Path
from typing import Any
from urllib.parse import quote, urlsplit

import environ
from django.utils.csp import CSP
from django.utils.text import slugify

# Build paths inside the project like this: BASE_DIR / 'subdir'.
BASE_DIR = Path(__file__).resolve().parent.parent.parent

env = environ.Env()

# load keys from .env
# We don't use overwrite=True so that variables already set in the environment (e.g. by Docker) are preserved
environ.Env.read_env(BASE_DIR / ".env")


SECRET_KEY = env.str("SECRET_KEY")
# when rotating the secret key, you can provide the old key here to avoid breaking the site
SECRET_KEY_FALLBACKS = env.list("PREVIOUS_SECRET_KEYS", default=[])

DARK_MODE = env.bool("DARK_MODE", False)
# Deployment-wide extra CSS; families override it from their settings page.
THEME_CSS = env.str("THEME_CSS", default="")

# Static files (CSS, JavaScript, Images)
# https://docs.djangoproject.com/en/5.0/howto/static-files/
STATIC_REL = "static"
STATIC_ROOT = BASE_DIR / STATIC_REL
STATIC_URL = "static/"
# STATICFILES_DIRS = []

MEDIA_REL = Path("media")
MEDIA_ROOT = BASE_DIR / MEDIA_REL
MEDIA_URL = f"/protected_{MEDIA_REL}/"

PUBLIC_MEDIA_ROOT = MEDIA_ROOT / "public"
PUBLIC_MEDIA_URL = f"/public_{MEDIA_REL}/"

_MEDIA_STORAGE = env.str("MEDIA_STORAGE", default=None)
_MEDIA_STORAGE_OPTIONS = env.json("MEDIA_STORAGE_OPTIONS", default={})
if _MEDIA_STORAGE and "s3" in _MEDIA_STORAGE.lower():
  # Cloudflare R2 (and other S3-compatible stores) only accept SigV4. Without
  # a region, botocore signs *presigned* URLs with SigV2 even though uploads
  # use SigV4, so media reads fail with "SigV2 authorization is not supported".
  _MEDIA_STORAGE_OPTIONS.setdefault("signature_version", "s3v4")

# Optional Cloudflare Worker in front of the object store
# (scripts/cloudflare/media-worker): signed, short-lived URLs whose bytes are
# cached at the edge by path, so all browsers and users share one copy. Unset
# keeps the storage's own URL.
MEDIA_CDN_URL = env.str("MEDIA_CDN_URL", default=None)
MEDIA_CDN_SECRET = env.str("MEDIA_CDN_SECRET", default="")
MEDIA_CDN_TTL = env.int("MEDIA_CDN_TTL", default=120)

# Origins the browser loads media from: /protected_media/ redirects to the CDN
# when configured, else to the backend's own URL (presigned for S3/R2), so the
# CSP below must allow those origins in img-src/media-src or the redirected
# image/video is blocked.
_MEDIA_ORIGINS: list[str] = []
_MEDIA_CDN_ORIGIN: str | None = None
if MEDIA_CDN_URL:
  _cdn = urlsplit(MEDIA_CDN_URL)
  if _cdn.scheme and _cdn.netloc:
    _MEDIA_CDN_ORIGIN = f"{_cdn.scheme}://{_cdn.netloc}"
    _MEDIA_ORIGINS.append(_MEDIA_CDN_ORIGIN)
for _media_key in ("custom_domain", "endpoint_url"):
  _media_value = str(_MEDIA_STORAGE_OPTIONS.get(_media_key) or "")
  if not _media_value:
    continue
  if _media_key == "custom_domain":
    _origin = _media_value if "://" in _media_value else f"https://{_media_value}"
  else:
    _endpoint = urlsplit(_media_value)
    _origin = f"{_endpoint.scheme}://{_endpoint.netloc}" if _endpoint.scheme and _endpoint.netloc else ""
  if _origin and _origin not in _MEDIA_ORIGINS:
    _MEDIA_ORIGINS.append(_origin)

# Exposed to templates for <link rel="preconnect">: warm DNS/TLS to the origin
# the first thumbnail will redirect to (the CDN when configured, else the
# bucket). None for a local backend.
MEDIA_ORIGIN = _MEDIA_CDN_ORIGIN or (_MEDIA_ORIGINS[0] if _MEDIA_ORIGINS else None)

SITE_NAME = env.str("SITE_NAME", default="Cousins Matter")
SITE_DOMAIN = env.str("SITE_DOMAIN", None)
SITE_PORT = env.int("SITE_PORT", default=0 if SITE_DOMAIN else 8000)
SITE_PORTS = f":{SITE_PORT}" if SITE_PORT else ""
ALLOWED_HOSTS = env.list("ALLOWED_HOSTS", default=["127.0.0.1", "localhost"])
CORS_ALLOWED_ORIGINS = env.list(
  "CORS_ALLOWED_ORIGINS",
  default=[
    f"http://localhost{SITE_PORTS}",
    f"http://127.0.0.1{SITE_PORTS}",
  ],
)
CSRF_TRUSTED_ORIGINS = env.list(
  "CSRF_TRUSTED_ORIGINS",
  default=[
    f"http://localhost{SITE_PORTS}",
    f"http://127.0.0.1{SITE_PORTS}",
  ],
)

# --- Content Security Policy (Django 6 built-in) ---
# All third-party libraries (jQuery, htmx, hyperscript, Bulma, MDI, Summernote,
# Chart.js, Select2, d3, family-chart) are vendored locally under
# core/static/core/vendor/, so no external origin needs to be allowlisted: the
# policy is restricted to 'self' (+ a per-request nonce for inline
# <script>/<style>). See core/templates/core/base.html.
#
# The enforced policy (SECURE_CSP, which blocks violations) and the report-only
# policy (SECURE_CSP_REPORT_ONLY, which logs them to the browser console without
# blocking) share the same mapping below. Report-only is kept during the rollout
# transition so that any regression is surfaced in the console even though it is
# already blocked — drop SECURE_CSP_REPORT_ONLY once the policy has run clean in
# production for a while.

_CSP_POLICY: dict[str, list[str]] = {
  "default-src": [CSP.SELF],
  # 'unsafe-eval' is required by the JS stack: htmx trigger filters
  # (input[cond]), hyperscript, and jQuery all evaluate dynamic code. A nonce
  # cannot cover Function()/eval, so we allow it explicitly rather than rewrite
  # every trigger/handler. See memory:csp-django6-rollout for the trade-off.
  "script-src": [CSP.SELF, CSP.NONCE, CSP.UNSAFE_EVAL],
  # 'unsafe-inline' (NOT a nonce) for styles: CSP3 ignores 'unsafe-inline' when a
  # nonce is present, so we must choose one. We need 'unsafe-inline' because
  # jQuery plugins (summernote, bulma-calendar) inject style="" attrs at
  # runtime via .html()/.innerHTML — not coverable by a nonce or static hashes.
  # External sheets are still restricted to 'self'. The nonce="{{csp_nonce}}"
  # attributes left on <style> tags become no-ops but are harmless.
  "style-src": [CSP.SELF, CSP.UNSAFE_INLINE],
  "img-src": [CSP.SELF, "data:", *_MEDIA_ORIGINS],
  "font-src": [CSP.SELF],
  # <video>/<audio> (galleries, troves) redirect to the same storage origin;
  # without this directive they fall back to default-src and are blocked.
  "media-src": [CSP.SELF, *_MEDIA_ORIGINS],
  # ws/wss for the chat WebSocket (chat/consumers.py); htmx requests are
  # same-origin. The media origins allow <link rel="preconnect"> to the bucket.
  "connect-src": [CSP.SELF, "ws:", "wss:", *_MEDIA_ORIGINS],
  "frame-ancestors": [CSP.NONE],
  # troves embed external treasures: any https URL, YouTube URLs rewritten to
  # youtube-nocookie (see Trove.embed_url)
  "frame-src": [CSP.SELF, "https:"],
  "base-uri": [CSP.SELF],
  # injected/stored HTML cannot post forms to another origin
  "form-action": [CSP.SELF],
  "object-src": [CSP.NONE],
}

# Deployments that embed external widgets (Turnstile, analytics, …) extend the
# policy without editing it: CSP_EXTRA_<DIRECTIVE>=<sources>, comma-separated,
# e.g. CSP_EXTRA_SCRIPT_SRC=https://widget.example
for _directive in _CSP_POLICY:
  _csp_env = f"CSP_EXTRA_{_directive.upper().replace('-', '_')}"
  _CSP_POLICY[_directive].extend(env.list(_csp_env, default=[]))

# Enforced policy: violations are blocked by the browser.
SECURE_CSP: dict[str, list[str]] = _CSP_POLICY

# Report-only (kept during the transition; see comment above). Remove once stable.
SECURE_CSP_REPORT_ONLY: dict[str, list[str]] = _CSP_POLICY
CSP_REPORT_URL = env("CSP_REPORT_URL", default="")
if CSP_REPORT_URL:
  SECURE_CSP_REPORT_ONLY["report-uri"] = [CSP_REPORT_URL]

LANGUAGES = [
  ("fr", "Français"),
  ("en", "English"),
  ("es", "Español"),
  ("de", "Deutsch"),
  ("it", "Italiano"),
  ("pt", "Português"),
]
LANGUAGE_CODE = env.str("LANGUAGE_CODE", default="en")
TIME_ZONE = env.str("TIME_ZONE", default="Europe/Paris")

SITE_COPYRIGHT = env.str("SITE_COPYRIGHT", default=None)
SITE_FOOTER = env.str("SITE_FOOTER", default=None)
SITE_LOGO_DEFAULT = "core/images/cousinades.jpg"
SITE_LOGO = env.str("SITE_LOGO", default=SITE_LOGO_DEFAULT)

# Defult Email properties
DEFAULT_FROM_EMAIL = env.str("DEFAULT_FROM_EMAIL", default="cousinsmatter@localhost")

# Default log levels
DJANGO_LOG_LEVEL = env.str("DJANGO_LOG_LEVEL", default="INFO")
CM_LOG_LEVEL = env.str("CM_LOG_LEVEL", default="INFO")

STORAGES: dict[str, Any] = {
  "staticfiles": {
    "BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage",
  },
  # MEDIA_STORAGE moves ALL media (protected and public, see
  # download_public_media) to a remote backend via the "default" alias;
  # public files are read through default_storage with a "public/" prefix.
  "default": {
    "BACKEND": "django.core.files.storage.FileSystemStorage",
    "OPTIONS": {
      "location": MEDIA_ROOT,
      "base_url": MEDIA_URL,
    },
  }
  if _MEDIA_STORAGE is None
  else {
    "BACKEND": _MEDIA_STORAGE,
    "OPTIONS": _MEDIA_STORAGE_OPTIONS,
  },
}

SITE_ID = 1

# --- Multi-tenancy (shared-schema) ---
# The tenant assigned when none can be resolved (legacy data, management
# commands) and the tenant that hosts the cross-tenant platform superusers.
DEFAULT_TENANT_SLUG = env.str("DEFAULT_TENANT_SLUG", default="default")
SYSTEM_TENANT_SLUG = env.str("SYSTEM_TENANT_SLUG", default="system")
# Product feature flag: when False the deployment behaves exactly like the
# pre-multi-tenant single-family app (no /tenants/ URLs, no family signup).
MULTI_TENANT_ENABLED = env.bool("MULTI_TENANT_ENABLED", default=False)
# How long a family data export ZIP stays downloadable after it is built.
TENANT_EXPORT_TTL_DAYS = env.int("TENANT_EXPORT_TTL_DAYS", default=7)
# Dedicated non-owner PostgreSQL role for the long-running web/qcluster
# processes (RLS backstop, see tenants/rls.py). Both values are needed: without
# a password the role cannot log in, so the app keeps using POSTGRES_USER.
# These must be real Django settings: tenants/rls.py and the RLS migrations
# read them to create the role and to wire the session variables.
POSTGRES_RUNTIME_USER = env.str("POSTGRES_RUNTIME_USER", default=None)
POSTGRES_RUNTIME_PASSWORD = env.str("POSTGRES_RUNTIME_PASSWORD", default=None)
# Set by deployment init (scripts/entrypoint.py) and `make mig`: migrations and
# bootstrap must run as the table owner, which bypasses RLS and can create the
# runtime role. The server re-reads settings without it and uses the runtime role.
POSTGRES_AS_OWNER = env.bool("POSTGRES_AS_OWNER", default=False)
_USE_RUNTIME_ROLE = (
  MULTI_TENANT_ENABLED and not POSTGRES_AS_OWNER and bool(POSTGRES_RUNTIME_USER) and bool(POSTGRES_RUNTIME_PASSWORD)
)

LOCAL_APPS = [
  "core",
  "tenants",
  "members",
  "chat",
  "galleries",
  "classified_ads",
  "cousinsmatter",
  "forum",
  "genealogy",
  "pages",
  "polls",
  "troves",
]

# Application definition

INSTALLED_APPS = [
  "daphne",
  *LOCAL_APPS,
  "crispy_forms",
  "crispy_bulma",
  "django.contrib.admin",
  "django.contrib.auth",
  "django.contrib.contenttypes",
  "django.contrib.sessions",
  "django.contrib.messages",
  "django.contrib.staticfiles",
  "django.contrib.sites",
  "django.contrib.flatpages",
  "django.contrib.postgres",
  "captcha",
  "channels",
  "django_q",
  "django_htmx",
  "allauth",
  "allauth.account",
  "allauth.socialaccount",
]

MIDDLEWARE = [
  "django.middleware.security.SecurityMiddleware",
  "django.middleware.csp.ContentSecurityPolicyMiddleware",
  "whitenoise.middleware.WhiteNoiseMiddleware",
  "django.contrib.sessions.middleware.SessionMiddleware",
  "django.middleware.locale.LocaleMiddleware",
  "corsheaders.middleware.CorsMiddleware",
  "django.middleware.common.CommonMiddleware",
  "django.middleware.csrf.CsrfViewMiddleware",
  "django.contrib.auth.middleware.AuthenticationMiddleware",
  "allauth.account.middleware.AccountMiddleware",
  "django.contrib.messages.middleware.MessageMiddleware",
  "tenants.middleware.TenantMiddleware",
  "core.middleware.LoginRequiredMiddleware",
  "django.middleware.clickjacking.XFrameOptionsMiddleware",
  # scoped replacement for django.contrib.flatpages' fallback (global table leak)
  "pages.middleware.TenantFlatpageFallbackMiddleware",
  "django_htmx.middleware.HtmxMiddleware",
]

ROOT_URLCONF = "cousinsmatter.urls"

TEMPLATES = [
  {
    "BACKEND": "django.template.backends.django.DjangoTemplates",
    "DIRS": ["members/templates/allauth/"],
    "APP_DIRS": True,
    "OPTIONS": {
      "context_processors": [
        "django.template.context_processors.debug",
        "django.template.context_processors.request",
        "django.contrib.auth.context_processors.auth",
        "django.contrib.messages.context_processors.messages",
        "django.template.context_processors.media",
        "django.template.context_processors.csp",
        "core.context_processors.settings",
      ],
    },
  },
]

WSGI_APPLICATION = "cousinsmatter.wsgi.application"

ASGI_APPLICATION = "cousinsmatter.asgi.application"

# Redis endpoint, shared by the channel layer, the Django-Q broker and
# core.services.redis_client. Defaults target a docker-compose deployment
# (service name); dev_base.py retargets the default to localhost for
# host-run dev/tests.
REDIS_HOST = env.str("REDIS_HOST", default="redis")
REDIS_PORT = env.int("REDIS_PORT", default=6379)
REDIS_PASSWORD = env.str("REDIS_PASSWORD", default=None)
# userinfo fragment for redis:// URLs, percent-encoded to survive special characters
REDIS_AUTH = f":{quote(REDIS_PASSWORD, safe='')}@" if REDIS_PASSWORD else ""

# Cache shared by all processes. LocMem by default (single-process dev/tests);
# production.py switches to Redis so daphne and qcluster share state.
CACHES: dict[str, Any] = {
  "default": {
    "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
    "LOCATION": "cousins-matter",
  }
}

CHANNEL_LAYERS: dict[str, Any] = {
  "default": {
    "BACKEND": "channels_redis.core.RedisChannelLayer",
    "CONFIG": {
      "hosts": [
        {
          "address": f"redis://{REDIS_AUTH}{REDIS_HOST}:{REDIS_PORT}",
          "socket_connect_timeout": 5,
          # socket_timeout MUST be explicitly None. redis-py's DEFAULT_SOCKET_TIMEOUT
          # is 5s, which races with channels-redis' BZPOPMIN (brpop_timeout=5s) and
          # aborts every idle receive with "Timeout reading from <host>". Merely
          # omitting the key keeps the 5s default; None disables it so blocking
          # reads can wait for messages. Dead connections are still detected via
          # health_check_interval below.
          "socket_timeout": None,
          "socket_keepalive": True,
          "health_check_interval": 30,  # periodic ping to detect dead connections
          # NOTE: no retry_on_timeout — deprecated and silently ignored in
          # redis-py 8.0 (it just emits a DeprecationWarning). TimeoutError is
          # still retried via retry_on_error below.
          "retry_on_error": [ConnectionError, TimeoutError],
        }
      ],
      "capacity": 1500,
      "expiry": 10,
    },
  },
}

DATABASES: dict[str, Any] = {
  "default": {
    "ENGINE": "django.db.backends.postgresql",
    # RLS hardening: when a non-owner runtime role is fully configured AND the
    # multi-tenant feature is on, the app (web + qcluster) connects with it;
    # deployment init runs as the owner (POSTGRES_AS_OWNER), which bypasses
    # row-level security by table ownership.
    "USER": POSTGRES_RUNTIME_USER if _USE_RUNTIME_ROLE else env.str("POSTGRES_USER", default="cousinsmatter"),
    "PASSWORD": POSTGRES_RUNTIME_PASSWORD if _USE_RUNTIME_ROLE else env.str("POSTGRES_PASSWORD"),
    "HOST": env.str("POSTGRES_HOST", default="postgres"),
    "PORT": env.int("POSTGRES_PORT", default=5432),
    "NAME": env.str("POSTGRES_DB", default="cousinsmatter"),
    "CONN_MAX_AGE": 0,  # not used because of below pooling
    "CONN_HEALTH_CHECKS": True,  # make sure connections are healthy before use
    "OPTIONS": {
      "connect_timeout": 10,
      "pool": {
        "min_size": 2,
        "max_size": 20,
        "timeout": 30,
        # harden connection pooling
        "max_lifetime": 300,  # close and recreate connections after 5 minutes max
        "max_idle": 60,  # close idle connections after 60s
        "reconnect_timeout": 300,  # retry connection if PostgreSQL is down for 5 minutes max
        "num_workers": 3,  # workers in the background to maintain the pool (reconnect, health checks)
      },
    },
  }
}

# Django Q2 settings
Q_CLUSTER: dict[str, Any] = {
  "name": slugify(SITE_NAME),
  "workers": env.int("Q_CLUSTER_WORKERS", default=4),
  "log_level": env.str("Q_CLUSTER_LOG_LEVEL", default="ERROR"),
  # 'recycle': 500,
  "timeout": 60,
  "max_attempts": 5,
  # 'compress': False,
  # 'cpu_affinity': 1,
  # 'save_limit': 250,
  # 'queue_limit': 500,
  # 'label': 'Django Q2',
  "redis": {
    "host": REDIS_HOST,
    "port": REDIS_PORT,
    "password": REDIS_PASSWORD,
    # 'db': 0,
  },
  "sync": env.bool("Q_SYNC", False),  # set to True in development
}

# Password validation

AUTH_PASSWORD_VALIDATORS = [
  {
    "NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator",
  },
  {
    "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
  },
  {
    "NAME": "django.contrib.auth.password_validation.CommonPasswordValidator",
  },
  {
    "NAME": "django.contrib.auth.password_validation.NumericPasswordValidator",
  },
]

USE_I18N = True

USE_L10N = True

USE_TZ = True

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

CRISPY_FAIL_SILENTLY = True
CRISPY_TEMPLATE_PACK = "bulma"
CRISPY_ALLOWED_TEMPLATE_PACKS = ("bulma",)
# crispy-bulma derives the field's CSS class from widget.__class__.__name__.
# Map our custom BulmaCalendar widget back to "dateinput input" so the JS in
# core/templates/core/common/include-bulma-calendar.html (attachCalendar('.dateinput'))
# finds the date fields and bulma-calendar attaches to them again (regression from b4b2e846).
CRISPY_CLASS_CONVERTERS = {"bulmacalendar": "dateinput input"}

LOGIN_REDIRECT_URL = "/"
LOGIN_URL = "members:login"
MAX_REGISTRATION_AGE = env.int("MAX_REGISTRATION_AGE", default=2 * 24 * 3600)

# URLs that should be accessible without authentication
LOGIN_REQUIRED_IGNORE_PATHS = [
  "/captcha/",
  # OAuth-related URLs that need to be accessible without authentication
  "/accounts/oidc/",  # OAuth provider URLs (login, callback)
  "/accounts/login/",  # Regular login (and social auth redirects)
  "/accounts/signup/",  # Signup (for social auth signup flow)
  "/accounts/password/reset/",  # Password reset request
  "/accounts/password/reset/key/",  # Password reset confirmation
  "/accounts/confirm-email/",  # Email confirmation
  "/robots.txt",
  "/jsi18n/",
  "/i18n/",  # set_language (language switcher) — must work unauthenticated, e.g. on the login page
  "/static/",
]

LOGGING: dict[str, Any] = {
  "version": 1,
  "disable_existing_loggers": False,
  "formatters": {
    "verbose": {
      "format": "{levelname} {asctime} {module} {process:d} {thread:d} {message}",
      "style": "{",
    },
    "simple": {
      "format": "{levelname} {message}",
      "style": "{",
    },
  },
  "handlers": {
    "console": {
      "class": "logging.StreamHandler",
      "formatter": "simple",
    },
    "file": {
      "class": "logging.FileHandler",
      "filename": "general.log",
      "formatter": "verbose",
    },
  },
  "root": {
    "handlers": ["console"],
    "level": "WARNING",
  },
  "loggers": {
    "django": {
      "handlers": ["console", "file"],
      "level": DJANGO_LOG_LEVEL,
      "propagate": False,
    },
    # Suppress verbose "variable does not exist" template debug messages
    "django.template": {
      "handlers": ["console", "file"],
      "level": "INFO",
      "propagate": False,
    },
    **{
      app: {
        "handlers": ["console", "file"],
        "level": CM_LOG_LEVEL,
        "propagate": False,
      }
      for app in LOCAL_APPS
    },
  },
}

# default max upload size is 2.5MB but could be overridden.
# WARNING:THIS VARIABLE IS RECOMPUTED AT THE END OF THE FILE!
DATA_UPLOAD_MAX_MEMORY_SIZE = env.int("DATA_UPLOAD_MAX_MEMORY_SIZE", default=2.5 * 1024 * 1024)  # 2.5MB

# Number of days for birthdays
BIRTHDAY_DAYS = env.int("BIRTHDAY_DAYS", default=50)
AVATARS_DIR = "avatars"
# If you update these sizes, update them accordingly
# for .avatar and .mini-avatar CSS classes in
# core/static/core/css/core.css
AVATARS_SIZE = 300
AVATARS_MINI_SIZE = 64
AVATAR_MAX_SIZE = env.int("AVATAR_MAX_SIZE", 2 * 1024 * 1024)  # 2MB
DEFAULT_AVATAR_URL = "/static/members/default-avatar.jpg"
DEFAULT_MINI_AVATAR_URL = "/static/members/default-mini-avatar.jpg"

# Email verification (allauth account email templates)
CAPTCHA_LENGTH = 6

PDF_SIZE = env.str("PDF_SIZE", "A4")  # or 'letter'

GALLERIES_DIR = "galleries"
GALLERIES_THUMBNAIL_SIZE = 300
MAX_PHOTO_FILE_SIZE = env.int("MAX_PHOTO_FILE_SIZE", 1024 * 1024 * 5)  # 5MB
MAX_VIDEO_FILE_SIZE = env.int("MAX_VIDEO_FILE_SIZE", 1024 * 1024 * 20)  # 20MB
DEFAULT_GALLERY_COVER_URL = "/static/galleries/default-gallery-cover.jpg"
DEFAULT_GALLERY_PAGE_SIZE = env.int("DEFAULT_GALLERY_PAGE_SIZE", 25)
MAX_GALLERY_BULK_UPLOAD_SIZE = env.int("MAX_GALLERY_BULK_UPLOAD_SIZE", 20 * 1024 * 1024)  # 20MB
# zip bomb guard: cap on the summed uncompressed size of the uploaded zip entries
MAX_GALLERY_BULK_UPLOAD_UNCOMPRESSED_SIZE = env.int(
  "MAX_GALLERY_BULK_UPLOAD_UNCOMPRESSED_SIZE", 10 * MAX_GALLERY_BULK_UPLOAD_SIZE
)  # 200MB
MAX_CSV_FILE_SIZE = env.int("MAX_CSV_FILE_SIZE", 2 * 1024 * 1024)  # 2MB
SLIDESHOW_DELAY = env.int("SLIDESHOW_DELAY", default=5)

# members settings
AUTH_USER_MODEL = "members.Member"
DEFAULT_MEMBERS_PAGE_SIZE = env.int("DEFAULT_MEMBERS_PAGE_SIZE", 25)
ALLOW_MEMBERS_TO_CREATE_MEMBERS = env.bool("ALLOW_MEMBERS_TO_CREATE_MEMBERS", True)
ALLOW_MEMBERS_TO_INVITE_MEMBERS = env.bool("ALLOW_MEMBERS_TO_INVITE_MEMBERS", True)

# forum settings
DEFAULT_POSTS_PER_PAGE = env.int("DEFAULT_POSTS_PER_PAGE", 25)
# chat settings
DEFAULT_CHATMESSAGES_PER_PAGE = env.int("DEFAULT_CHATMESSAGES_PER_PAGE", 25)
DEFAULT_CHATROOMS_PER_PAGE = env.int("DEFAULT_CHATROOMS_PER_PAGE", 25)
MESSAGE_MAX_SIZE = env.int("MESSAGE_MAX_SIZE", DATA_UPLOAD_MAX_MEMORY_SIZE)
MESSAGE_COMMENTS_MAX_SIZE = env.int("MESSAGE_COMMENTS_MAX_SIZE", 400)

CONTACT_MAX_SIZE = env.int("CONTACT_MAX_SIZE", 1024 * 1024)  # 1MB

# page settings
PAGES_URL_PREFIX = "pages/"
# Platform privacy policy link, the only privacy-policy source: families no
# longer own an editable /about/privacy-policy/ page (removed from the
# predefined pages; existing rows are deleted by pages.0005).
# - default: the cmm-site GDPR page in the current language;
# - override: set the PRIVACY_URL env var (keep {lang} for a per-language URL)
#   and restart;
# - who: the platform operator/admin only. It is not in TENANT_SETTINGS_SPEC,
#   so a family admin can never override it.
PRIVACY_URL = env.str("PRIVACY_URL", default="https://cousinsmatter.com/{lang}/legal/privacy/")
MENU_PAGE_URL_PREFIX = "/publish"
PRIVATE_PAGE_URL_PREFIX = "/private"
ADMIN_MESSAGE_PAGE_URL_PREFIX = "/admin-message"
AUTHENTICATED_HOME_PAGE = "/home/authenticated/"
UNAUTHENTICATED_HOME_PAGE = "/home/unauthenticated/"
PAGE_MAX_SIZE = env.int("PAGE_MAX_SIZE", 10 * 1024 * 1024)  # 10MB

DATA_UPLOAD_MAX_MEMORY_SIZE = max(DATA_UPLOAD_MAX_MEMORY_SIZE, MESSAGE_MAX_SIZE, PAGE_MAX_SIZE)

# read version from release.txt
with open(BASE_DIR / "release.txt", "r") as f:
  APP_VERSION = f.read().strip()

# Troves settings
TROVE_DIRECTORY_REL = "troves"
TROVE_DIRECTORY = Path(TROVE_DIRECTORY_REL)
TROVE_PICTURE_DIRECTORY_REL = "pictures"
TROVE_THUMBNAIL_DIRECTORY_REL = "thumbnails"
TROVE_FILES_DIRECTORY_REL = "files"
TROVE_PICTURE_DIRECTORY = TROVE_DIRECTORY / TROVE_PICTURE_DIRECTORY_REL
TROVE_THUMBNAIL_DIRECTORY = TROVE_PICTURE_DIRECTORY / TROVE_THUMBNAIL_DIRECTORY_REL
TROVE_FILES_DIRECTORY = TROVE_DIRECTORY / TROVE_FILES_DIRECTORY_REL
TROVE_URL_PREFIX = f"{TROVE_DIRECTORY}/"
TROVE_PICTURE_URL_PREFIX = f"{TROVE_URL_PREFIX}{TROVE_PICTURE_DIRECTORY_REL}/"
TROVE_THUMBNAIL_URL_PREFIX = f"{TROVE_PICTURE_URL_PREFIX}{TROVE_THUMBNAIL_DIRECTORY_REL}/"
TROVE_FILE_URL_PREFIX = f"{TROVE_URL_PREFIX}{TROVE_FILES_DIRECTORY_REL}/"
TROVE_FILE_MAX_SIZE = env.int("TROVE_FILE_MAX_SIZE", 20 * 1024 * 1024)  # 20MB
TROVE_PICTURE_FILE_MAX_SIZE = env.int("TROVE_PICTURE_FILE_MAX_SIZE", MAX_PHOTO_FILE_SIZE)
TROVE_THUMBNAIL_SIZE = env.int("TROVE_THUMBNAIL_SIZE", GALLERIES_THUMBNAIL_SIZE)
DEFAULT_TROVE_PAGE_SIZE = env.int("DEFAULT_TROVE_PAGE_SIZE", 10)
TROVE_DESCRIPTION_MAX_SIZE = MESSAGE_MAX_SIZE

LOGIN_HISTORY_GEOLOCATION_PLACEHOLDER_IP = env.str("LOGIN_HISTORY_GEOLOCATION_PLACEHOLDER_IP", default=None)
LOGIN_HISTORY_PURGE_DAYS = env.int("LOGIN_HISTORY_PURGE_DAYS", 365)
LOGIN_HISTORY_GEOLOCATION_TIMEOUT = env.int("LOGIN_HISTORY_GEOLOCATION_TIMEOUT", default=5)
# Set to False to skip the external ipapi.co lookup on login (the login trace
# row is still recorded, without geolocation fields).
LOGIN_HISTORY_GEOLOCATION_ENABLED = env.bool("LOGIN_HISTORY_GEOLOCATION_ENABLED", default=True)

MAX_PHOTO_PER_AD = env.int("MAX_PHOTO_PER_AD", 10)

FEATURES_FLAGS = env.dict(
  "FEATURES_FLAGS",
  cast={"value": bool},
  default={
    "show_birthdays_in_homepage": True,
    "show_galleries": True,
    "show_forums": True,
    "show_public_chats": True,
    "show_private_chats": True,
    "show_classified_ads": True,
    "show_polls": True,
    "show_event_planners": True,
    "show_pages": True,
    "show_treasures": True,
    "show_site_stats": True,
    "show_export_members": True,
    "show_change_language": True,
    "show_genealogy": True,
  },
)

# GENEALOGY
# Number of generations to show in the family chart
FAMILY_CHART_GENERATIONS = env.int("FAMILY_CHART_GENERATIONS", default=4)
# Default root person ID to show in the family chart if none is specified
FAMILY_CHART_ROOT_PERSON_ID = env.int("FAMILY_CHART_ROOT_PERSON_ID", default=None)
GEDCOM_FILE = env.str("GEDCOM_FILE", default="genealogy.ged")

# --- Allauth Configuration ---
AUTHENTICATION_BACKENDS = [
  # email-only login: the stock ModelBackend authenticates via username,
  # which is only unique per tenant and thus not a reliable identifier.
  "members.auth_backends.EmailModelBackend",
  # allauth wrapped so its async aauthenticate (inherited from ModelBackend,
  # username-based and tenant-unscoped) goes through its sync email-only
  # authenticate() instead.
  "members.auth_backends.AllauthEmailBackend",
]

SOCIALACCOUNT_AUTO_SIGNUP = env.bool("SOCIALACCOUNT_AUTO_SIGNUP", False)
# allauth owns signup and email verification; the account adapter only opens
# signup for a validated invitation in session and keeps pending accounts
# inactive until the email is confirmed.
ACCOUNT_EMAIL_VERIFICATION = "mandatory"
ACCOUNT_EMAIL_VERIFICATION_SUPPORTS_RESEND = 2
ACCOUNT_CONFIRM_EMAIL_ON_GET = True
ACCOUNT_SESSION_REMEMBER = False
ACCOUNT_AUTHENTICATED_LOGIN_REDIRECTS = False
ACCOUNT_EMAIL_SUBJECT_PREFIX = ""
ACCOUNT_CHANGE_EMAIL = True
ACCOUNT_ADAPTER = "members.adapter.CustomAccountAdapter"
ACCOUNT_FORMS = {
  "signup": "members.forms.MemberSignupForm",
  "login": "members.forms.MemberLoginForm",
}
# Login by email only: username uniqueness is now (tenant, username), so a
# username is not a globally unique login key.
ACCOUNT_LOGIN_METHODS = {"email"}

# auth.W004 expects USERNAME_FIELD to be globally unique; we intentionally use
# (tenant, username) uniqueness with login-by-email, so silence it.
SILENCED_SYSTEM_CHECKS = ["auth.W004"]
ACCOUNT_SIGNUP_FIELDS = ["email*", "username*", "password1*", "password2*"]
SOCIALACCOUNT_ADAPTER = "members.adapter.CustomSocialAccountAdapter"
SOCIALACCOUNT_FORMS = {"signup": "members.forms.MemberSocialSignupForm"}


OAUTH_PROVIDERS_CONFIG = env.list("OAUTH_PROVIDERS", default=[])

SOCIALACCOUNT_PROVIDERS: dict[str, dict[str, list[dict[str, str]]]] = {}

for provider in OAUTH_PROVIDERS_CONFIG:
  provider_prefix = provider.upper()
  if provider == "pocketid":
    app = "openid_connect"
    provider_name = "PocketID"
  else:
    app = provider
    provider_name = provider.capitalize()

  provider_app_path = f"allauth.socialaccount.providers.{app}"
  if provider_app_path not in INSTALLED_APPS:
    INSTALLED_APPS.append(provider_app_path)

  # Initialize or update the provider configuration
  if app not in SOCIALACCOUNT_PROVIDERS:
    SOCIALACCOUNT_PROVIDERS[app] = {"APPS": []}

  app_config = {
    "client_id": env.str(f"{provider_prefix}_OAUTH_CLIENT_ID"),
    "secret": env.str(f"{provider_prefix}_OAUTH_CLIENT_SECRET"),
    "key": "",
  }

  if app == "openid_connect":
    app_config.update({
      "settings": {
        "server_url": env.str(f"{provider_prefix}_SERVER_URL"),
        "token_auth_method": "client_secret_post",  # nosec
        "issuer": env.str(f"{provider_prefix}_SERVER_URL"),
        "oauth_pkce_enabled": True,
      },
      "provider_id": provider,
      "name": provider_name,
    })

  SOCIALACCOUNT_PROVIDERS[app]["APPS"].append(app_config)


# Re-use existing LOGIN_REDIRECT_URL and others
