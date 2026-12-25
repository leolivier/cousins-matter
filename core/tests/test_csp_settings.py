"""The CSP allows deployments to extend any directive through CSP_EXTRA_* env.

The settings module is reloaded under a patched environment, like
test_sentry_settings does for the production module.
"""

import importlib
import os
from unittest import mock

from django.test import SimpleTestCase


class CspExtraSourcesTest(SimpleTestCase):
  def _policy(self, **env_extra):
    from config.settings import base

    # Stub read_env so the developer's .env cannot re-inject MEDIA_STORAGE or
    # CSP_EXTRA_* values while the settings module is reloaded.
    with (
      mock.patch.dict(os.environ, {"SECRET_KEY": "test-secret-key", **env_extra}),
      mock.patch.object(base.environ.Env, "read_env"),
    ):
      # A deployment image may export the media env: drop it unless this test
      # sets it, or the "no remote storage" assertions would see the origin.
      for key in (
        "MEDIA_STORAGE",
        "MEDIA_STORAGE_OPTIONS",
        "MEDIA_CDN_URL",
        "MEDIA_CDN_SECRET",
        "MEDIA_CDN_TTL",
      ):
        if key not in env_extra:
          os.environ.pop(key, None)
      return importlib.reload(base)

  def test_env_variables_extend_the_matching_directive(self):
    base = self._policy(
      CSP_EXTRA_SCRIPT_SRC="https://widget.example,https://second.example",
      CSP_EXTRA_CONNECT_SRC="https://api.example",
    )

    self.assertEqual(base.SECURE_CSP["script-src"][-2:], ["https://widget.example", "https://second.example"])
    self.assertEqual(base.SECURE_CSP["connect-src"][-1], "https://api.example")
    # the enforced and report-only policies share the same mapping
    self.assertIn("https://widget.example", base.SECURE_CSP_REPORT_ONLY["script-src"])

  def test_without_env_the_policy_is_unchanged(self):
    base = self._policy()

    self.assertNotIn("https://widget.example", base.SECURE_CSP["script-src"])
    self.assertEqual(base.SECURE_CSP["default-src"], ["'self'"])
    self.assertEqual(base.SECURE_CSP["media-src"], ["'self'"])
    self.assertEqual(base.SECURE_CSP["form-action"], ["'self'"])

  def test_remote_media_endpoint_is_allowed(self):
    base = self._policy(
      MEDIA_STORAGE="storages.backends.s3.S3Storage",
      MEDIA_STORAGE_OPTIONS='{"bucket_name": "b", "endpoint_url": "https://acct.r2.cloudflarestorage.com"}',
    )

    self.assertIn("https://acct.r2.cloudflarestorage.com", base.SECURE_CSP["img-src"])
    self.assertIn("https://acct.r2.cloudflarestorage.com", base.SECURE_CSP["media-src"])
    # the enforced and report-only policies share the same mapping
    self.assertIn("https://acct.r2.cloudflarestorage.com", base.SECURE_CSP_REPORT_ONLY["img-src"])

  def test_media_custom_domain_is_allowed(self):
    base = self._policy(
      MEDIA_STORAGE="storages.backends.s3.S3Storage",
      MEDIA_STORAGE_OPTIONS='{"bucket_name": "b", "custom_domain": "cdn.example.com"}',
    )

    self.assertIn("https://cdn.example.com", base.SECURE_CSP["img-src"])
    self.assertIn("https://cdn.example.com", base.SECURE_CSP["media-src"])

  def test_media_src_can_be_extended(self):
    base = self._policy(CSP_EXTRA_MEDIA_SRC="https://media.example")

    self.assertIn("https://media.example", base.SECURE_CSP["media-src"])

  def test_media_cdn_origin_is_allowed(self):
    base = self._policy(MEDIA_CDN_URL="https://media.example.com/path")

    self.assertIn("https://media.example.com", base.SECURE_CSP["img-src"])
    self.assertIn("https://media.example.com", base.SECURE_CSP["media-src"])
    self.assertIn("https://media.example.com", base.SECURE_CSP["connect-src"])
    self.assertEqual(base.MEDIA_ORIGIN, "https://media.example.com")
