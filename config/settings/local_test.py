import random
from .dev_base import *  # noqa: F403, F405

DEBUG = env.bool("DEBUG", False)
TESTING = True
DEBUG_TOOLBAR = False
DEBUG_HTMX = False
# Pin tests to the source language regardless of the local .env: tests assert
# untranslated strings, which would fail wherever the .env sets LANGUAGE_CODE
# to something else (CI has no .env and already gets the "en" default).
LANGUAGE_CODE = "en"
# Tests must run WITHOUT collectstatic. Django's test runner forces DEBUG=False
# (DiscoverRunner -> setup_test_environment(debug=False)), which disables
# HashedFilesMixin._url's DEBUG shortcut. With CompressedManifestStaticFilesStorage
# every {% static %} call then hits stored_name() -> either "Missing staticfiles
# manifest entry" (no collectstatic) or hashed URLs that StaticLiveServerTestCase
# can't serve (404 -> 'htmx is not defined'). Use the plain storage so URLs stay
# unhashed and StaticLiveServerTestCase serves them from source files via the
# staticfiles finders. (The production storage is still exercised by the
# collectstatic CI job.)
STORAGES["staticfiles"]["BACKEND"] = "django.contrib.staticfiles.storage.StaticFilesStorage"
# Email in memory
EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"
# Always run queued tasks inline, regardless of the developer's .env: tests
# assert on the locmem outbox and must never enqueue to a real Redis/qcluster.
Q_CLUSTER["sync"] = True
# Login geolocation calls ipapi.co over the network; tests must stay hermetic.
LOGIN_HISTORY_GEOLOCATION_ENABLED = False

# allauth ships a default "login: 30/m/ip" rate limit. The UI suite performs
# ~190 logins from localhost, which trips it (HTTP 429) and makes tests flaky
# in CI. Disable allauth rate limiting entirely in tests.
ACCOUNT_RATE_LIMITS = False

# OAuth UI tests (e.g. members registration vs create view gating) need a
# registered provider. allauth's provider registry and URL patterns are built
# once at boot from INSTALLED_APPS, so the provider must be installed here in
# settings — a per-test modify_settings cannot add it after the fact. CI has
# no OAUTH_PROVIDERS env vars, so add google with a dummy app when missing
# (locally the .env already configures it through base.py).
if "allauth.socialaccount.providers.google" not in INSTALLED_APPS:
  INSTALLED_APPS.append("allauth.socialaccount.providers.google")
SOCIALACCOUNT_PROVIDERS.setdefault("google", {"APPS": [{"client_id": "dummy", "secret": "dummy", "key": ""}]})  # nosec B105 - dummy test credentials

# Additional test middleware
# MIDDLEWARE.append("core.htmlvalidator.HtmlValidatorMiddleware")

# Database
# The test runner creates and migrates its throwaway database; the DML-only
# runtime role cannot do that. Tests connect as the owner (RLS bypassed).
DATABASES["default"]["USER"] = env.str("POSTGRES_USER", default="cousinsmatter")
DATABASES["default"]["PASSWORD"] = env.str("POSTGRES_PASSWORD")
# allow 20 test runs in parallel
_test_db_num = random.randint(0, 20)  # nosec B311
DATABASES["default"]["TEST"] = {
  "NAME": f"test_cousinsmatter_{_test_db_num}",
  "MIRROR": None,
  "CHARSET": None,
}
DATABASES["default"]["OPTIONS"].pop("pool", None)
