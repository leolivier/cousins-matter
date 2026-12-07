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

    with mock.patch.dict(os.environ, {"SECRET_KEY": "test-secret-key", **env_extra}):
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
