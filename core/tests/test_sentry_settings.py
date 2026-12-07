"""The production Sentry init must use the sentry-sdk 3.x options.

sentry-sdk 3 removed ``send_default_pii``; the PII opt-out is now expressed
through the per-category ``data_collection`` mapping.
"""

import os
import sys
from unittest import mock

from django.test import SimpleTestCase


class SentrySettingsTest(SimpleTestCase):
  def test_init_uses_sdk_3_data_collection(self):
    env = {
      "SENTRY_DSN": "https://public@sentry.example/1",
      "SITE_DOMAIN": "example.com",
      "SECRET_KEY": "test-secret-key",
      "EMAIL_HOST": "smtp.example.com",
      "EMAIL_PORT": "587",
      "EMAIL_HOST_USER": "user",
      "EMAIL_HOST_PASSWORD": "password",
    }
    # Import the production module fresh under the patched env so its top-level
    # sentry_sdk.init() runs exactly once, against the mock.
    sys.modules.pop("config.settings.production", None)
    with mock.patch.dict(os.environ, env), mock.patch("sentry_sdk.init") as init:
      from config.settings import production  # noqa: F401

    init.assert_called_once()
    options = init.call_args.kwargs
    self.assertNotIn("send_default_pii", options)
    self.assertFalse(options["data_collection"]["user_info"])
    self.assertEqual(options["data_collection"]["cookies"], {"mode": "off"})
