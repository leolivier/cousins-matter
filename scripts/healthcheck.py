import logging
import os
import sys
import urllib.request
from pathlib import Path

logger = logging.getLogger(__name__)


def env_value(name: str) -> str:
  """Read a setting from the environment or the deployment .env file."""
  if value := os.getenv(name):
    return value
  try:
    lines = (Path(__file__).resolve().parent.parent / ".env").read_text(encoding="utf-8").splitlines()
  except OSError:
    return ""
  for line in lines:
    line = line.strip()
    if line.startswith("export "):
      line = line[len("export ") :]
    key, sep, raw = line.partition("=")
    if sep and key.strip() == name:
      return raw.strip().strip("'\"")
  return ""


def main() -> int:
  # The probe targets loopback in HTTP inside the container, while production
  # rejects unknown Host headers (ALLOWED_HOSTS) and redirects non-HTTPS requests
  # (SECURE_SSL_REDIRECT, trusting X-Forwarded-Proto from the reverse proxy).
  port = os.getenv("PORT", 9001)
  site_domain = env_value("SITE_DOMAIN").split("://", 1)[-1].split("/", 1)[0]
  headers = {"Host": site_domain or "127.0.0.1", "X-Forwarded-Proto": "https"}

  for path in ["health", "qhealth"]:
    url = f"http://127.0.0.1:{port}/{path}/"
    logger.info(f"url = {url}")
    # test the health check
    request = urllib.request.Request(url, headers=headers)
    r = urllib.request.urlopen(request, timeout=5)  # nosec
    if r.getcode() != 200:
      logger.error(f"url= {url} code= {r.getcode()} msg= {r.read().decode('utf-8')}")
      return 1
  return 0


if __name__ == "__main__":
  sys.exit(main())
