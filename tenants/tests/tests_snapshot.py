"""Integration tests for the portable tenant snapshot exporter."""

import csv
import io
import json
import tarfile
import tempfile
from pathlib import Path
from unittest.mock import patch

from django.core.files.storage import FileSystemStorage
from django.core.management import call_command
from django.test import TestCase, override_settings

from members.models import Member
from tenants.models import Tenant
from tenants.scoping import tenant_context


class SnapshotTenantsMixin:
  @classmethod
  def setUpTestData(cls):
    cls.demo = Tenant.objects.create(name="Demo", slug="demo")
    cls.other = Tenant.objects.create(name="Other", slug="other")
    with tenant_context(cls.demo):
      cls.member = Member.objects.create_member("demo-user", "demo@example.com", "x", "Demo", "User", birthdate="2000-01-01")
      # update() stores the path without opening a file or generating a thumbnail
      Member.unscoped.filter(pk=cls.member.pk).update(avatar="avatars/demo.jpg")
      cls.member.refresh_from_db()


class ExportTenantSnapshotTest(SnapshotTenantsMixin, TestCase):
  def test_export_scopes_the_rls_session_to_the_source_tenant(self):
    with tempfile.TemporaryDirectory() as tmp:
      out = Path(tmp) / "snapshot.tar.gz"
      with (
        patch("tenants.rls.get_rls_state", return_value=None),
        patch("tenants.rls.set_rls_tenant") as set_tenant,
        patch("tenants.rls.restore_rls_state"),
      ):
        call_command("export_tenant_snapshot", tenant="demo", out=str(out))
    set_tenant.assert_called_once_with(self.demo.pk)

  def test_exports_the_tenant_with_real_ids(self):
    with tempfile.TemporaryDirectory() as tmp:
      out = Path(tmp) / "snapshot.tar.gz"
      call_command("export_tenant_snapshot", tenant="demo", out=str(out))
      with tarfile.open(out) as tar:
        manifest = json.load(tar.extractfile("manifest.json"))
        names = {entry["name"] for entry in manifest["tables"]}
        self.assertIn("members_member", names)
        self.assertNotIn("tenants_tenantexport", names)
        member_entry = next(entry for entry in manifest["tables"] if entry["name"] == "members_member")
        self.assertEqual(member_entry["file_columns"], ["avatar"])
        rows = list(csv.DictReader(io.TextIOWrapper(tar.extractfile("data/members_member.csv"), encoding="utf-8")))
        pages = list(csv.DictReader(io.TextIOWrapper(tar.extractfile("data/pages_flatpage.csv"), encoding="utf-8")))
        flatpages = list(csv.DictReader(io.TextIOWrapper(tar.extractfile("data/django_flatpage.csv"), encoding="utf-8")))
    demos = [row for row in rows if row["username"] == "demo-user"]
    self.assertEqual(len(demos), 1)
    self.assertEqual(int(demos[0]["id"]), self.member.id)
    self.assertEqual(demos[0]["avatar"], "avatars/demo.jpg")
    self.assertEqual({int(row["id"]) for row in flatpages}, {int(row["flatpage_ptr_id"]) for row in pages})
    self.member.refresh_from_db()
    self.assertEqual(self.member.id, int(demos[0]["id"]))

  def test_exports_emails_unchanged(self):
    original = f"demo+demo{self.demo.id}@example.com"
    Member.unscoped.filter(pk=self.member.pk).update(email=original)
    with tempfile.TemporaryDirectory() as tmp:
      out = Path(tmp) / "snapshot.tar.gz"
      call_command("export_tenant_snapshot", tenant="demo", out=str(out))
      with tarfile.open(out) as tar:
        rows = list(csv.DictReader(io.TextIOWrapper(tar.extractfile("data/members_member.csv"), encoding="utf-8")))
    demo = next(row for row in rows if row["username"] == "demo-user")
    self.assertEqual(demo["email"], original)
    self.assertEqual(Member.unscoped.get(pk=self.member.pk).email, original)

  def test_exports_media_from_the_configured_storage(self):
    with tempfile.TemporaryDirectory() as tmp:
      root = Path(tmp) / "storage"
      for rel in (
        "demo/avatars/a.jpg",
        "demo/galleries/family/photo.jpg",
        "demo/troves/pictures/heirloom.jpg",
        "demo/exports/old.zip",
        "other/avatars/b.jpg",
        "public/logos/demo.png",
        "public/logos/other.png",
        "public/theme.css",
      ):
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"file")
      storage = FileSystemStorage(location=str(root))
      out = Path(tmp) / "snapshot.tar.gz"
      with (
        override_settings(MULTI_TENANT_ENABLED=True),
        patch("tenants.tasks.default_storage", storage),
        patch("tenants.snapshot.default_storage", storage),
      ):
        call_command("export_tenant_snapshot", tenant="demo", out=str(out))
      with tarfile.open(out) as tar:
        names = set(tar.getnames())
      self.assertIn("media/avatars/a.jpg", names)
      self.assertIn("media/galleries/family/photo.jpg", names)
      self.assertIn("media/troves/pictures/heirloom.jpg", names)
      self.assertIn("media/public/logos/demo.png", names)
      self.assertNotIn("media/exports/old.zip", names)
      self.assertNotIn("media/avatars/b.jpg", names)
      self.assertNotIn("media/public/logos/other.png", names)
      self.assertNotIn("media/public/theme.css", names)

  def test_exports_unprefixed_media_in_mono_tenant_mode(self):
    with tempfile.TemporaryDirectory() as tmp:
      root = Path(tmp) / "storage"
      for rel in ("avatars/a.jpg", "galleries/photo.jpg", "public/logos/demo.png"):
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"file")
      storage = FileSystemStorage(location=str(root))
      out = Path(tmp) / "snapshot.tar.gz"
      with (
        override_settings(MULTI_TENANT_ENABLED=False),
        patch("tenants.tasks.default_storage", storage),
        patch("tenants.snapshot.default_storage", storage),
      ):
        call_command("export_tenant_snapshot", tenant="demo", out=str(out))
      with tarfile.open(out) as tar:
        names = set(tar.getnames())
      self.assertIn("media/avatars/a.jpg", names)
      self.assertIn("media/galleries/photo.jpg", names)
      self.assertIn("media/public/logos/demo.png", names)
