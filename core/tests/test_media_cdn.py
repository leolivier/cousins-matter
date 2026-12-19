from unittest import mock
from urllib.parse import parse_qs, urlsplit

from django.test import SimpleTestCase

from core.media_cdn import cdn_media_url, sign_media_path

UPSTREAM = "https://bucket.example/acme/galleries/a b.jpg?sig=1"


class CdnMediaUrlTest(SimpleTestCase):
  def test_no_cdn_configured_returns_none(self):
    with self.settings(MEDIA_CDN_URL=None, MEDIA_CDN_SECRET="secret"):
      self.assertIsNone(cdn_media_url("acme/galleries/photo.jpg", UPSTREAM))

  def test_missing_secret_returns_none(self):
    with self.settings(MEDIA_CDN_URL="https://media.example.com", MEDIA_CDN_SECRET=""):
      self.assertIsNone(cdn_media_url("acme/galleries/photo.jpg", UPSTREAM))

  def test_missing_upstream_returns_none(self):
    with self.settings(MEDIA_CDN_URL="https://media.example.com", MEDIA_CDN_SECRET="secret"):
      self.assertIsNone(cdn_media_url("acme/galleries/photo.jpg", ""))

  def test_signed_url_carries_a_verifiable_token(self):
    with (
      mock.patch("core.media_cdn.time.time", return_value=1000.0),
      self.settings(
        MEDIA_CDN_URL="https://media.example.com/",
        MEDIA_CDN_SECRET="s3cr3t",
        MEDIA_CDN_TTL=60,
      ),
    ):
      url = cdn_media_url("acme/galleries/a b.jpg", UPSTREAM)

    parts = urlsplit(url)
    self.assertEqual(parts.scheme, "https")
    self.assertEqual(parts.netloc, "media.example.com")
    self.assertEqual(parts.path, "/acme/galleries/a%20b.jpg")
    query = parse_qs(parts.query)
    expiry = 1000 + 60
    self.assertEqual(query["e"], [str(expiry)])
    self.assertEqual(query["u"], [UPSTREAM])
    self.assertEqual(
      query["s"],
      [sign_media_path("acme/galleries/a b.jpg", expiry, UPSTREAM, "s3cr3t")],
    )

  def test_ttl_override_is_used_for_the_expiry(self):
    with (
      mock.patch("core.media_cdn.time.time", return_value=1000.0),
      self.settings(MEDIA_CDN_URL="https://media.example.com", MEDIA_CDN_SECRET="s3cr3t", MEDIA_CDN_TTL=60),
    ):
      url = cdn_media_url("acme/a.jpg", UPSTREAM, ttl=3600)
    self.assertEqual(parse_qs(urlsplit(url).query)["e"], ["4600"])

  def test_signature_is_bound_to_the_path_and_upstream(self):
    path_signature = sign_media_path("acme/a.jpg", 1060, UPSTREAM, "s3cr3t")
    self.assertNotEqual(path_signature, sign_media_path("acme/b.jpg", 1060, UPSTREAM, "s3cr3t"))
    self.assertNotEqual(
      path_signature,
      sign_media_path("acme/a.jpg", 1060, "https://bucket.example/acme/a.jpg?sig=2", "s3cr3t"),
    )
