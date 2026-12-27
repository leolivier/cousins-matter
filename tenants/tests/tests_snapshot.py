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
from django.core.management.base import CommandError
from django.db import connection
from django.test import TestCase, override_settings

from members.models import Member
from tenants.models import Tenant
from tenants.scoping import tenant_context
from tenants.snapshot import ID_GAP, TenantSnapshotExporter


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
  def test_exports_the_tenant_and_rolls_back_ids(self):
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
    self.assertEqual(int(demos[0]["id"]), ID_GAP + 1)
    self.assertEqual(demos[0]["avatar"], "avatars/demo.jpg")
    self.assertEqual({int(row["id"]) for row in flatpages}, {int(row["flatpage_ptr_id"]) for row in pages})
    self.assertGreater(min(int(row["id"]) for row in flatpages), ID_GAP)
    self.member.refresh_from_db()
    self.assertLess(self.member.id, ID_GAP)

  def test_exports_emails_without_collision_suffixes(self):
    demo_suffix = f"+demo{self.demo.id}"
    tenant_suffix = f"+tenant{self.demo.id}"
    original = f"demo{demo_suffix}+demo99+tenant42{tenant_suffix}@example.com"
    Member.unscoped.filter(pk=self.member.pk).update(email=original)
    with tempfile.TemporaryDirectory() as tmp:
      out = Path(tmp) / "snapshot.tar.gz"
      call_command("export_tenant_snapshot", tenant="demo", out=str(out))
      with tarfile.open(out) as tar:
        rows = list(csv.DictReader(io.TextIOWrapper(tar.extractfile("data/members_member.csv"), encoding="utf-8")))
    demo = next(row for row in rows if row["username"] == "demo-user")
    self.assertEqual(demo["email"], "demo@example.com")
    self.assertEqual(Member.unscoped.get(pk=self.member.pk).email, original)

  def test_compacts_already_shifted_ids_without_growing_on_repeated_exports(self):
    Member.unscoped.filter(pk=self.member.pk).update(id=2_000_000_000)
    with tempfile.TemporaryDirectory() as tmp:
      first = Path(tmp) / "first.tar.gz"
      call_command("export_tenant_snapshot", tenant="demo", out=str(first))
      with tarfile.open(first) as tar:
        rows = list(csv.DictReader(io.TextIOWrapper(tar.extractfile("data/members_member.csv"), encoding="utf-8")))
      first_id = int(next(row for row in rows if row["username"] == "demo-user")["id"])
      self.assertEqual(first_id, ID_GAP + 1)
      # Simulate loading that snapshot back into demo, then exporting again.
      Member.unscoped.filter(pk=2_000_000_000).update(id=first_id)
      second = Path(tmp) / "second.tar.gz"
      call_command("export_tenant_snapshot", tenant="demo", out=str(second))
      with tarfile.open(second) as tar:
        rows = list(csv.DictReader(io.TextIOWrapper(tar.extractfile("data/members_member.csv"), encoding="utf-8")))
    second_id = int(next(row for row in rows if row["username"] == "demo-user")["id"])
    self.assertEqual(second_id, first_id)

  def test_shift_ids_only_touches_exported_rows(self):
    with tenant_context(self.other):
      other_member = Member.objects.create_member(
        "other-user", "other@example.com", "x", "Other", "User", birthdate="2000-01-01"
      )
    other_id = other_member.id
    exporter = TenantSnapshotExporter(self.demo)
    with connection.cursor() as cursor:
      exporter._shift_ids(cursor, exporter._collect_tables())
    other_member.refresh_from_db()
    self.assertGreater(Member.unscoped.get(username="demo-user").id, ID_GAP)
    self.assertEqual(other_member.id, other_id)

  def test_rejects_renumbering_past_the_int4_limit(self):
    with connection.cursor() as cursor:
      for flatpage_id, url in ((2_000_000_000, "/exported/"), (2_147_483_640, "/retained/")):
        cursor.execute(
          'INSERT INTO "django_flatpage" '
          '("id", "url", "title", "content", "enable_comments", "template_name", "registration_required") '
          "VALUES (%s, %s, %s, %s, false, '', false)",
          [flatpage_id, url, "Page", ""],
        )
      tables = {"django_flatpage": {"pk": "id", "kind": "parent", "filter": ('"id" = %s', [2_000_000_000])}}
      with self.assertRaisesMessage(CommandError, "Cannot renumber"):
        TenantSnapshotExporter(self.demo)._shift_ids(cursor, tables)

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
