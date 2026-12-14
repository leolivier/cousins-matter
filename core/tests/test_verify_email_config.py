"""Member creation must never 500 on a leftover verify-email counter.

django-verify-email's default receiver creates a ``LinkCounter`` row
unconditionally; a row left behind by a deleted member whose id PostgreSQL
reuses makes that ``create()`` violate the ``requester_id`` unique constraint.
core.verify_email_app replaces the receiver with an idempotent one.
"""

import os
import sys
import types
from unittest import mock

from django.test import SimpleTestCase

from core.verify_email_app import ensure_link_counter


class EnsureLinkCounterTest(SimpleTestCase):
  def call(self, created):
    link_counter = mock.Mock()
    fake = types.ModuleType("verify_email.models")
    fake.LinkCounter = link_counter
    with mock.patch.dict(sys.modules, {"verify_email.models": fake}):
      ensure_link_counter(None, instance="member", created=created)
    return link_counter

  def test_created_member_adopts_a_leftover_counter(self):
    link_counter = self.call(created=True)
    link_counter.objects.update_or_create.assert_called_once_with(requester="member", defaults={"sent_count": 1})

  def test_saving_an_existing_member_does_nothing(self):
    link_counter = self.call(created=False)
    link_counter.objects.update_or_create.assert_not_called()


class ProductionVerifyEmailConfigTest(SimpleTestCase):
  def test_production_uses_the_idempotent_app_config(self):
    env = {
      "SENTRY_DSN": "",
      "SITE_DOMAIN": "example.com",
      "SECRET_KEY": "test-secret-key",
      "EMAIL_HOST": "smtp.example.com",
      "EMAIL_PORT": "587",
      "EMAIL_HOST_USER": "user",
      "EMAIL_HOST_PASSWORD": "password",
    }
    sys.modules.pop("config.settings.production", None)
    with mock.patch.dict(os.environ, env):
      from config.settings import production

    self.assertIn("core.verify_email_app.VerifyEmailConfig", production.INSTALLED_APPS)
    self.assertNotIn("verify_email", production.INSTALLED_APPS)
