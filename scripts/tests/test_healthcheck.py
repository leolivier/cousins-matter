from unittest.mock import patch

from django.test import SimpleTestCase

from scripts import healthcheck


class HealthcheckTest(SimpleTestCase):
  def test_probe_sends_allowed_host_and_https_scheme(self):
    calls = []

    def fake_urlopen(request, timeout):
      calls.append(request)
      response = type("Response", (), {"getcode": lambda self: 200})()
      return response

    with (
      patch.dict("os.environ", {"PORT": "9001", "SITE_DOMAIN": "example.com"}),
      patch("urllib.request.urlopen", side_effect=fake_urlopen),
    ):
      self.assertEqual(healthcheck.main(), 0)

    self.assertEqual(
      [req.full_url for req in calls],
      ["http://127.0.0.1:9001/health/", "http://127.0.0.1:9001/qhealth/"],
    )
    for req in calls:
      headers = {key.lower(): value for key, value in req.header_items()}
      self.assertEqual(headers["host"], "example.com")
      self.assertEqual(headers["x-forwarded-proto"], "https")
