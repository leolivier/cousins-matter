from django.test import TestCase
from core.context_processors import override_settings
from django.urls import reverse
from django.db.utils import DatabaseError
from unittest.mock import patch
import redis
from members.tests.tests_member_base import MemberTestCase
from core.forms import PasswordResetForm


class GeneralViewsTestCase(MemberTestCase):
  def _media(self, filename):
    """A protected media name under the caller's tenant slug (multi-tenant ACL)."""
    return f"{self.member.tenant.slug}/{filename}"

  def test_home_view(self):
    """Test that HomeView returns 200 and uses the correct template."""
    response = self.client.get(reverse("core:Home"))
    self.assertEqual(response.status_code, 200)
    self.assertTemplateUsed(response, "core/base.html")

  def test_password_reset_view(self):
    """Test that PasswordResetView uses the custom form."""
    response = self.client.get(reverse("reset_password"))
    self.assertEqual(response.status_code, 200)
    self.assertIsInstance(response.context["form"], PasswordResetForm)
    self.assertTemplateUsed(response, "members/login/password_reset.html")

  def test_password_reset_post(self):
    """Test that PasswordResetForm.save is called and works."""
    # We need to test the save method which is called during POST
    response = self.client.post(reverse("reset_password"), {"email": self.member.email}, follow=True)
    self.assertEqual(response.status_code, 200)
    self.assertTemplateUsed(response, "members/login/password_reset_done.html")

  def test_download_protected_media_not_found(self):
    """A missing file is a 404 on the local backend (a remote one redirects)."""
    with patch("core.views.views_general._direct_media_url", return_value=None):
      response = self.client.get(reverse("get_protected_media", args=[self._media("non_existent_file.jpg")]))
    self.assertEqual(response.status_code, 404)

  def test_download_protected_media_not_modified(self):
    """Test that download_protected_media returns 304 if ETag matches."""
    # Line 58
    from hashlib import blake2b

    media = self._media("test_file.jpg")
    hasher = blake2b()
    tbh = bytes(f"{self.member.username}@{media}", "utf-8")
    hasher.update(tbh)
    media_etag = f'"{hasher.hexdigest()}"'  # ETags are quoted, per RFC 7232

    response = self.client.get(reverse("get_protected_media", args=[media]), HTTP_IF_NONE_MATCH=media_etag)
    self.assertEqual(response.status_code, 304)

  @patch("core.views.views_general.default_storage.open")
  def test_download_protected_media_error(self, mock_open):
    """A local-backend storage error is a 404 (a remote one redirects)."""
    mock_open.side_effect = Exception("General Error")
    with patch("core.views.views_general._direct_media_url", return_value=None):
      response = self.client.get(reverse("get_protected_media", args=[self._media("some_file.jpg")]))
    self.assertEqual(response.status_code, 404)


class HealthCheckTestCase(TestCase):
  def test_health_ok(self):
    """Test health view returns 200 status when everything is OK."""
    with patch("core.services.redis_client") as mock_redis:
      mock_redis.ping.return_value = True
      response = self.client.get(reverse("health"))
      self.assertEqual(response.status_code, 200)
      self.assertEqual(response.json(), {"status": "ok"})
      self.assertEqual(self.client.get("/health").status_code, 200)

  def test_health_db_error(self):
    """Test health view returns 503 status when database is down."""
    with patch("django.db.backends.utils.CursorWrapper.execute") as mock_execute:
      mock_execute.side_effect = DatabaseError("DB Down")
      response = self.client.get(reverse("health"))
      self.assertEqual(response.status_code, 503)
      self.assertEqual(response.json()["status"], "db_error")

  def test_health_redis_error(self):
    """Test health view returns 503 status when redis is down."""
    with patch("core.services.redis_client") as mock_redis:
      mock_redis.ping.side_effect = redis.exceptions.ConnectionError("Redis Down")
      response = self.client.get(reverse("health"))
      self.assertEqual(response.status_code, 503)
      self.assertEqual(response.json()["status"], "redis_error")
      # /health is anonymous: the message must stay generic (no internal host/port)
      self.assertEqual(response.json()["msg"], "redis error, see logs")


class QHealthCheckTestCase(TestCase):
  @patch("core.views.views_general.async_task")
  @patch("core.views.views_general.result")
  def test_qhealth_ok(self, mock_result, mock_async_task):
    """Test qhealth view returns 200 status when everything is OK."""
    mock_async_task.return_value = "task_id"
    mock_result.return_value = {"status": "ok"}
    response = self.client.get(reverse("qhealth"))
    self.assertEqual(response.status_code, 200)
    self.assertEqual(response.json(), {"status": "ok"})
    self.assertEqual(self.client.get("/qhealth").status_code, 200)

  @patch("core.views.views_general.async_task")
  @patch("core.views.views_general.result")
  def test_qhealth_error(self, mock_result, mock_async_task):
    """Test qhealth view returns 503 status when task fails or returns error."""
    mock_async_task.return_value = "task_id"
    mock_result.return_value = {"status": "db_error"}
    response = self.client.get(reverse("qhealth"))
    self.assertEqual(response.status_code, 503)
    self.assertEqual(response.json()["status"], "db_error")

    mock_result.return_value = None
    response = self.client.get(reverse("qhealth"))
    self.assertEqual(response.status_code, 503)


class TestJsCatalogMinLength(MemberTestCase):
  """The JS gettext catalogs ship the search min-length hint used by core.js."""

  @override_settings(LANGUAGE_CODE="fr")
  def test_min_length_message_translated(self):
    # the URL token is a cache buster only; the catalog follows the active language
    response = self.client.get("/jsi18n/core/fr")
    self.assertEqual(response.status_code, 200)
    self.assertContains(response, "Saisissez au moins")
    # the JS catalog escapes non-ASCII as è
    self.assertContains(response, " caract\\u00e8res")


class SuperuserTenantWarningTest(MemberTestCase):
  """In multi-tenant mode a platform superuser sees every family's data: say so."""

  TEXT = "Platform administrator: this session sees the data of every family."

  @override_settings(MULTI_TENANT_ENABLED=True)
  def test_warning_shown_to_superusers_only(self):
    self.assertNotContains(self.client.get(reverse("core:Home")), self.TEXT)  # regular member
    self.client.logout()
    self.client.login(username=self.superuser.email, password=self.superuser.password)
    response = self.client.get(reverse("core:Home"))
    self.assertContains(response, 'class="notification is-warning superuser-warning"')
    self.assertContains(response, self.TEXT)
