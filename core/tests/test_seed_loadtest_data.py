from io import StringIO
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.core.files.storage import default_storage
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase, override_settings

from chat.models import ChatMessage, ChatRoom, PrivateChatRoom
from classified_ads.models import AdPhoto, ClassifiedAd
from core.loadtest_data import upgrade_tenant_plan
from core.models import NotificationEvent
from forum.models import Message, Post
from galleries.models import Gallery, Photo
from members.models import Family, LoginTrace, Member
from polls.models import Poll, PollAnswer, Question
from tenants.models import Tenant
from troves.models import Trove


class SeedLoadtestDataTests(TestCase):
  def setUp(self):
    self.tmpdir = tempfile.TemporaryDirectory()
    self.addCleanup(self.tmpdir.cleanup)
    self.media_override = override_settings(
      STORAGES={
        "default": {
          "BACKEND": "django.core.files.storage.FileSystemStorage",
          "OPTIONS": {"location": self.tmpdir.name, "base_url": "/protected_media/"},
        },
        "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
      }
    )
    self.media_override.enable()
    self.addCleanup(self.media_override.disable)
    self.users_file = Path(self.tmpdir.name) / "users.csv"

  def _seed(self, **overrides):
    options = {
      "tenant": "lt-test",
      "tenant_name": "Load Test Family",
      "members": 8,
      "galleries": 1,
      "photos_per_gallery": 2,
      "threads": 1,
      "chat_rooms": 1,
      "messages_per_room": 3,
      "polls": 1,
      "ads": 1,
      "troves": 1,
      "logins": 2,
      "notifications": 2,
      "seed": 7,
      "password": "LoadTest!pw",
      "users_file": str(self.users_file),
    }
    options.update(overrides)
    call_command("seed_loadtest_data", stdout=StringIO(), **options)

  def test_seeds_realistic_content(self):
    self._seed()

    tenant = Tenant.objects.get(slug="lt-test")
    members = list(Member.unscoped.filter(tenant=tenant).order_by("pk"))
    self.assertEqual(len(members), 8)
    self.assertTrue(any(m.role == Member.Role.ADMIN for m in members))
    self.assertTrue(all(m.is_active and m.privacy_consent for m in members))
    self.assertEqual(len({m.email for m in members}), 8)
    self.assertTrue(members[0].check_password("LoadTest!pw"))
    self.assertTrue(members[0].avatar)
    self.assertTrue(default_storage.exists(members[0].avatar.name))
    self.assertEqual(Family.unscoped.filter(tenant=tenant).count(), 1)  # ceil(8/10) families? see generator
    lines = self.users_file.read_text().strip().splitlines()
    self.assertEqual(lines[0], "email,password")
    self.assertEqual(len(lines), 9)

    galleries = list(Gallery.unscoped.filter(tenant=tenant))
    self.assertEqual(len(galleries), 1)
    photos = list(Photo.unscoped.filter(tenant=tenant))
    self.assertEqual(len(photos), 2)
    self.assertEqual(galleries[0].cover_id, photos[0].pk)
    for photo in photos:
      self.assertTrue(default_storage.exists(photo.image.name))
      self.assertTrue(photo.thumbnail and default_storage.exists(photo.thumbnail.name))

    posts = list(Post.unscoped.filter(tenant=tenant))
    self.assertEqual(len(posts), 1)
    self.assertGreaterEqual(Message.unscoped.filter(tenant=tenant, post=posts[0]).count(), 2)
    self.assertIsNotNone(posts[0].first_message)

    self.assertEqual(ChatRoom.objects.filter(tenant=tenant).count(), 2)
    self.assertEqual(PrivateChatRoom.objects.filter(tenant=tenant).count(), 1)
    self.assertGreaterEqual(ChatMessage.objects.filter(tenant=tenant).count(), 6)

    self.assertEqual(Poll.objects.filter(tenant=tenant).count(), 1)
    self.assertGreaterEqual(Question.objects.filter(tenant=tenant).count(), 1)
    self.assertGreater(PollAnswer.objects.filter(tenant=tenant).count(), 0)

    self.assertEqual(ClassifiedAd.objects.filter(tenant=tenant).count(), 1)
    self.assertGreaterEqual(AdPhoto.objects.filter(tenant=tenant).count(), 1)

    self.assertEqual(Trove.objects.filter(tenant=tenant).count(), 1)
    trove = Trove.objects.get(tenant=tenant)
    self.assertTrue(default_storage.exists(trove.picture.name))
    self.assertTrue(trove.thumbnail and default_storage.exists(trove.thumbnail.name))

    self.assertGreaterEqual(LoginTrace.objects.filter(user__in=members).count(), 2)
    self.assertEqual(NotificationEvent.objects.filter(author__in=members).count(), 2)

    # A seeded member can actually log in with the exported credentials.
    self.assertTrue(self.client.login(username=members[1].email, password="LoadTest!pw"))

  def test_refuses_existing_tenant_without_reset(self):
    self._seed()
    with self.assertRaises(CommandError):
      self._seed()

  def test_reset_recreates_tenant(self):
    self._seed()
    old_pk = Tenant.objects.get(slug="lt-test").pk
    self._seed(reset=True, members=4, galleries=1, photos_per_gallery=1)
    tenant = Tenant.objects.get(slug="lt-test")
    self.assertNotEqual(tenant.pk, old_pk)
    self.assertEqual(Member.unscoped.filter(tenant=tenant).count(), 4)
    self.assertEqual(Photo.unscoped.filter(tenant=tenant).count(), 1)

  def test_refuses_reserved_tenant_slug(self):
    with self.assertRaises(CommandError):
      self._seed(tenant="default")

  def test_upgrade_tenant_plan_picks_highest_level(self):
    tenant = Tenant.objects.create(name="Plan Test", slug="lt-plan")
    top_plan = SimpleNamespace(level=3)
    plan_manager = MagicMock()
    plan_manager.order_by.return_value.first.return_value = top_plan
    subscription_manager = MagicMock()
    fake_models = SimpleNamespace(
      Plan=SimpleNamespace(objects=plan_manager),
      TenantSubscription=SimpleNamespace(objects=subscription_manager),
    )
    with (
      patch("core.loadtest_data.apps.is_installed", return_value=True),
      patch.dict(sys.modules, {"saas": MagicMock(), "saas.models": fake_models}),
    ):
      self.assertIs(upgrade_tenant_plan(tenant), top_plan)
    plan_manager.order_by.assert_called_once_with("-level")
    subscription_manager.update_or_create.assert_called_once_with(tenant=tenant, defaults={"plan": top_plan})
