from .base import *  # noqa: F403, F405
from django.core.exceptions import ImproperlyConfigured

DEBUG = False
TESTING = False
DEBUG_TOOLBAR = False
DEBUG_HTMX = False

# --- Error tracking (optional, off unless SENTRY_DSN is set) ---
SENTRY_DSN = env.str("SENTRY_DSN", default="")
if SENTRY_DSN:
  import sentry_sdk

  sentry_sdk.init(  # type: ignore[call-arg]  # sentry-sdk's stub omits its keyword-only options
    dsn=SENTRY_DSN,
    environment=env.str("SENTRY_ENVIRONMENT", default="production"),
    release=env.str("SENTRY_RELEASE", default=None),
    traces_sample_rate=env.float("SENTRY_TRACES_SAMPLE_RATE", default=0.0),
    # Family data is personal data: keep it out of Sentry. sentry-sdk 3.x
    # replaced `send_default_pii=False` with per-category `data_collection`.
    data_collection={
      "user_info": False,
      "cookies": {"mode": "off"},
      "http_headers": {"request": {"mode": "off"}},
      "http_bodies": [],
      "url_query_params": {"mode": "off"},
    },
  )

SECRET_KEY = env.str("SECRET_KEY")
# when rotating the secret key, you can provide the old key here to avoid breaking the site
SECRET_KEY_FALLBACKS = env.list("PREVIOUS_SECRET_KEYS", default=[])

WHITENOISE_MANIFEST_STRICT = True

SITE_DOMAIN = env.str("SITE_DOMAIN")
if not SITE_DOMAIN:
  raise ImproperlyConfigured("SITE_DOMAIN environment variable must be set and non-empty in production")
SITE_PORT = env.int("SITE_PORT", default=0)
SITE_PORT = f":{SITE_PORT}" if SITE_PORT else ""
ALLOWED_HOSTS = env.list("ALLOWED_HOSTS", default=[SITE_DOMAIN, *ALLOWED_HOSTS])
CORS_ALLOWED_ORIGINS = env.list(
  "CORS_ALLOWED_ORIGINS",
  default=[
    *CORS_ALLOWED_ORIGINS,
    f"https://{SITE_DOMAIN}{SITE_PORT}",
  ],
)
CSRF_TRUSTED_ORIGINS = CORS_ALLOWED_ORIGINS
SESSION_COOKIE_DOMAIN = env.str("SESSION_COOKIE_DOMAIN", None)
# Sessions are read on every request: serve the hot read from the shared Redis
# cache and write through to the database so a Redis restart keeps sessions.
SESSION_ENGINE = "django.contrib.sessions.backends.cached_db"
SECURE_SSL_REDIRECT = env.bool("SECURE_SSL_REDIRECT", default=False)
SESSION_COOKIE_SECURE = True
CSRF_COOKIE_SECURE = True
SECURE_HSTS_SECONDS = env.int("SECURE_HSTS_SECONDS", default=0)  # 0 = disabled
SECURE_HSTS_INCLUDE_SUBDOMAINS = env.bool("SECURE_HSTS_INCLUDE_SUBDOMAINS", default=False)
SECURE_HSTS_PRELOAD = env.bool("SECURE_HSTS_PRELOAD", default=False)
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")

# Share the cache across processes (daphne + qcluster): import progress,
# tenant settings and feature-flag invalidation. DB 2 keeps it clear of
# channels/django-q on DB 0.
CACHES = {
  "default": {
    "BACKEND": "django.core.cache.backends.redis.RedisCache",
    "LOCATION": f"redis://{REDIS_AUTH}{REDIS_HOST}:{REDIS_PORT}/2",  # noqa: F405
  }
}

# Production Email properties
EMAIL_BACKEND = "django.core.mail.backends.smtp.EmailBackend"
EMAIL_HOST = env.str("EMAIL_HOST")
EMAIL_PORT = env.int("EMAIL_PORT")
EMAIL_USE_TLS = env.bool("EMAIL_USE_TLS", default=True)
EMAIL_USE_SSL = env.bool("EMAIL_USE_SSL", default=False)
EMAIL_HOST_USER = env.str("EMAIL_HOST_USER")
EMAIL_HOST_PASSWORD = env.str("EMAIL_HOST_PASSWORD")
DEFAULT_FROM_EMAIL = env.str("DEFAULT_FROM_EMAIL", default="cousinsmatter@localhost")

# log levels
DJANGO_LOG_LEVEL = env.str("DJANGO_LOG_LEVEL", default="WARN")
CM_LOG_LEVEL = env.str("CM_LOG_LEVEL", default="WARN")
LOGGING["loggers"]["django"]["level"] = DJANGO_LOG_LEVEL
for app in LOCAL_APPS:
  LOGGING["loggers"][app]["level"] = CM_LOG_LEVEL

INSTALLED_APPS = [
  *INSTALLED_APPS,
  # Idempotent replacement for verify_email's LinkCounter receiver (see module).
  "core.verify_email_app.VerifyEmailConfig",
  "corsheaders",
]

# CHANNEL_LAYERS is inherited from base.py, which defines a robust dict-format
# config (socket_timeout, socket_keepalive, health_check_interval, retry_on_error).
# Do NOT override it here with a plain (host, port) tuple: that drops all connection
# options and leaves Channels vulnerable to "Timeout reading" errors when pooled
# connections go dead (same default REDIS_HOST="redis", so inheriting is equivalent).

CRISPY_FAIL_SILENTLY = True

# Django Q2 settings
Q_CLUSTER = {
  "name": slugify(SITE_NAME),
  "workers": env.int("Q_CLUSTER_WORKERS", default=4),
  # 'recycle': 500,
  "timeout": 60,
  "max_attempts": 5,
  # 'compress': False,
  # 'cpu_affinity': 1,
  # 'save_limit': 250,
  # 'queue_limit': 500,
  # 'label': 'Django Q2',
  "redis": {
    "host": env.str("REDIS_HOST", default="redis"),
    "port": env.int("REDIS_PORT", default=6379),
    "password": REDIS_PASSWORD,  # noqa: F405
    # 'db': 0,
  },
  "sync": env.bool("Q_SYNC", False),  # set to True in development
}
