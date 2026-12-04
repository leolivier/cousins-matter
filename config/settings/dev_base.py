from .base import *  # noqa: F403, F405
from . import base

# Use a dummy secret key if none is provided in the environment/dotenv file
SECRET_KEY = env.str("SECRET_KEY", "dummy-secret-key-for-devtests")
SECRET_KEY_FALLBACKS = []

# Default domain and port for local development and testing
if getattr(base, "SITE_DOMAIN", None) is None:
  SITE_DOMAIN = "localhost"
  SITE_PORT = 8000

# Django Q2 settings: synchronous by default for easier debugging and testing
Q_CLUSTER["sync"] = env.bool("Q_SYNC", True)

# Default database host
DATABASES["default"]["HOST"] = env.str("POSTGRES_HOST", default="localhost")

# Default redis host: host-run dev/tests reach Redis through the port
# published by docker-compose on localhost (REDIS_HOST is usually unset here)
REDIS_HOST = env.str("REDIS_HOST", default="localhost")

# Default redis host: keep the robust dict-format config from base.py
# (socket_timeout, socket_keepalive, health_check_interval, retry_on_*) and only
# retarget the address. Using a plain (host, port) tuple here would drop all
# connection options and leave Channels vulnerable to "Timeout reading" errors
# when pooled connections go dead.
CHANNEL_LAYERS["default"]["CONFIG"]["hosts"][0]["address"] = f"redis://{REDIS_AUTH}{REDIS_HOST}:{REDIS_PORT}"
