"""Signed media URLs for the Cloudflare Worker in front of the media store.

The Worker verifies the HMAC, fetches the storage's own URL and caches the
bytes by path, so every browser and every user share one edge copy. The token
is short-lived and covers the media path and the storage URL (tenant slug
included): the path is the cache key, the token is the access check.
"""

import hmac
import time
from hashlib import sha256
from urllib.parse import quote

from django.conf import settings


def sign_media_path(path: str, expiry: int, upstream: str, secret: str) -> str:
  """HMAC-SHA256 hex digest of ``"<path>:<expiry>:<upstream>"`` (Worker message)."""
  return hmac.new(secret.encode(), f"{path}:{expiry}:{upstream}".encode(), sha256).hexdigest()


def cdn_media_url(media, upstream: str, ttl: int | None = None) -> str | None:
  """Signed CDN URL for a media key and its storage URL, or None when unset.

  ``ttl`` overrides ``MEDIA_CDN_TTL`` for URLs embedded in a page, where a lazy
  image may be fetched long after the render.
  """
  base = getattr(settings, "MEDIA_CDN_URL", None)
  secret = getattr(settings, "MEDIA_CDN_SECRET", "")
  if not base or not secret or not upstream:
    return None
  path = str(media)
  expiry = int(time.time()) + int(ttl if ttl is not None else getattr(settings, "MEDIA_CDN_TTL", 120))
  signature = sign_media_path(path, expiry, upstream, secret)
  return f"{base.rstrip('/')}/{quote(path, safe='/')}?e={expiry}&s={signature}&u={quote(upstream, safe='')}"
