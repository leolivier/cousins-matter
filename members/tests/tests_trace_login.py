from unittest.mock import MagicMock, patch

import requests
from django.core.cache import cache
from django.test import RequestFactory, override_settings

from members.models import LoginTrace
from members.tests.tests_member_base import MemberTestCase
from members.trace_login import (
  GEOLOCATION_CACHE_TTL,
  get_geolocation_data,
  post_login,
  update_login_trace_geolocation,
)


class TestLoginTraceGeolocation(MemberTestCase):
  def setUp(self):
    super().setUp()
    LoginTrace.objects.all().delete()
    cache.clear()

  def _request(self, ip="8.8.8.8", user_agent="pytest"):
    return RequestFactory().get("/", REMOTE_ADDR=ip, HTTP_USER_AGENT=user_agent)

  @override_settings(LOGIN_HISTORY_GEOLOCATION_ENABLED=False)
  @patch("members.trace_login.async_task")
  @patch("members.trace_login.get_default_geolocation_data")
  @patch("members.trace_login.get_geolocation_data")
  def test_geolocation_disabled_skips_ipapi(self, mock_geo, mock_default, mock_async):
    post_login(sender=None, user=self.member, request=self._request())

    mock_geo.assert_not_called()
    mock_default.assert_not_called()
    mock_async.assert_not_called()
    trace = LoginTrace.objects.get()
    self.assertEqual(trace.ip, "8.8.8.8")
    self.assertEqual(trace.user_agent, "pytest")
    self.assertEqual(trace.ip_info, {})

  @override_settings(LOGIN_HISTORY_GEOLOCATION_ENABLED=True)
  @patch("members.trace_login.async_task")
  def test_geolocation_enabled_schedules_task(self, mock_async):
    post_login(sender=None, user=self.member, request=self._request())

    trace = LoginTrace.objects.get()
    mock_async.assert_called_once_with(update_login_trace_geolocation, trace.pk, "8.8.8.8", True)

  @patch(
    "members.trace_login.get_geolocation_data",
    return_value={"country_code": "FR", "city": "Paris"},
  )
  def test_task_updates_trace_from_geolocation(self, mock_geo):
    trace = LoginTrace.objects.create(user=self.member, ip="8.8.8.8", user_agent="pytest")

    update_login_trace_geolocation(trace.pk, "8.8.8.8", True)

    trace.refresh_from_db()
    self.assertEqual(trace.country_code, "FR")
    self.assertEqual(trace.ip_info, {"country_code": "FR", "city": "Paris"})
    mock_geo.assert_called_once_with("8.8.8.8")

  @patch("members.trace_login.get_geolocation_data")
  def test_task_ignores_missing_trace(self, mock_geo):
    self.assertEqual(update_login_trace_geolocation(999999, "8.8.8.8", True), 0)
    mock_geo.assert_not_called()

  def test_geolocation_data_cached_in_shared_cache(self):
    response = MagicMock()
    response.json.return_value = {"country_code": "FR"}
    with patch("members.trace_login.requests.get", return_value=response) as mock_get:
      self.assertEqual(get_geolocation_data("8.8.8.8"), {"country_code": "FR"})
      self.assertEqual(get_geolocation_data("8.8.8.8"), {"country_code": "FR"})
      mock_get.assert_called_once()
      self.assertEqual(cache.get("login_geo:8.8.8.8"), {"country_code": "FR"})
      self.assertGreater(GEOLOCATION_CACHE_TTL, 0)

  def test_geolocation_error_cached_briefly(self):
    with patch(
      "members.trace_login.requests.get",
      side_effect=requests.exceptions.ConnectionError("ipapi down"),
    ) as mock_get:
      first = get_geolocation_data("8.8.4.4")
      second = get_geolocation_data("8.8.4.4")
      self.assertTrue(first["error"])
      self.assertEqual(second, first)
      mock_get.assert_called_once()
