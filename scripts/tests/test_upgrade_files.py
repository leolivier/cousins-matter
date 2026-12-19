"""Unit tests for the release-file merge used by ``manage_cousins_matter.py upgrade``."""

import tempfile
from pathlib import Path

from django.test import SimpleTestCase

from scripts import manage_cousins_matter as mcm


class MergeManagedFilesTest(SimpleTestCase):
  def setUp(self):
    self.tmp = tempfile.TemporaryDirectory()
    root = Path(self.tmp.name)
    self.deploy = root / "deploy"
    self.staged = root / "staged"
    self.deploy.mkdir()
    self.staged.mkdir()
    for rel in mcm.MANAGED_FILES:
      self.write(self.staged / rel, f"new {rel}")

  def tearDown(self):
    self.tmp.cleanup()

  def write(self, path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")

  def manifest(self) -> dict:
    """Every managed file installed pristine, release unchanged since."""
    files = {}
    for rel in mcm.MANAGED_FILES:
      self.write(self.deploy / rel, f"old {rel}")
      h = mcm.file_hash(self.deploy / rel)
      files[rel] = {"applied": h, "upstream": mcm.file_hash(self.staged / rel)}
    return {"version": 1, "files": files}

  def merge(self, manifest, **kwargs):
    return mcm.merge_managed_files(self.deploy, self.staged, manifest, **kwargs)

  def test_pristine_file_is_updated(self):
    rel = "docker-compose.yml"
    statuses = self.merge(self.manifest())
    self.assertEqual(statuses[rel], "updated")
    self.assertEqual((self.deploy / rel).read_text(encoding="utf-8"), f"new {rel}")
    self.assertFalse((self.deploy / f"{rel}.new").exists())

  def test_local_edit_is_kept_when_release_did_not_change(self):
    rel = "config/nginx/nginx.conf"
    manifest = self.manifest()
    self.write(self.deploy / rel, "my edit")
    statuses = self.merge(manifest)
    self.assertEqual(statuses[rel], "kept")
    self.assertEqual((self.deploy / rel).read_text(encoding="utf-8"), "my edit")
    self.assertFalse((self.deploy / f"{rel}.new").exists())

    # a later release changing the same file must not overwrite the local edit
    self.write(self.staged / rel, "newer release")
    statuses = self.merge(manifest)
    self.assertEqual(statuses[rel], "conflict")
    self.assertEqual((self.deploy / rel).read_text(encoding="utf-8"), "my edit")

  def test_local_edit_and_release_change_write_a_new_file(self):
    rel = "scripts/manage_cousins_matter.py"
    manifest = self.manifest()
    manifest["files"][rel]["upstream"] = "a-different-old-release"
    self.write(self.deploy / rel, "my edit")
    statuses = self.merge(manifest)
    self.assertEqual(statuses[rel], "conflict")
    self.assertEqual((self.deploy / rel).read_text(encoding="utf-8"), "my edit")
    self.assertEqual((self.deploy / f"{rel}.new").read_text(encoding="utf-8"), f"new {rel}")

  def test_local_file_already_matching_the_release_is_up_to_date(self):
    rel = "env.example"
    manifest = self.manifest()
    self.write(self.deploy / rel, f"new {rel}")
    statuses = self.merge(manifest)
    self.assertEqual(statuses[rel], "up-to-date")
    self.assertFalse((self.deploy / f"{rel}.new").exists())

  def test_deleted_file_is_not_restored_silently(self):
    rel = "config/nginx/nginx.d/errors/413.html"
    manifest = self.manifest()
    (self.deploy / rel).unlink()
    statuses = self.merge(manifest)
    self.assertEqual(statuses[rel], "missing")
    self.assertFalse((self.deploy / rel).exists())
    self.assertTrue((self.deploy / f"{rel}.new").exists())

  def test_new_managed_file_is_installed(self):
    rel = "scripts/healthcheck.py"
    manifest = self.manifest()
    del manifest["files"][rel]
    (self.deploy / rel).unlink()
    statuses = self.merge(manifest)
    self.assertEqual(statuses[rel], "updated")
    self.assertEqual((self.deploy / rel).read_text(encoding="utf-8"), f"new {rel}")

  def test_first_upgrade_without_manifest_never_overwrites(self):
    for rel in mcm.MANAGED_FILES:
      self.write(self.deploy / rel, f"old {rel}")
    statuses = self.merge({})
    self.assertEqual(set(statuses.values()), {"conflict"})
    self.assertEqual((self.deploy / "docker-compose.yml").read_text(encoding="utf-8"), "old docker-compose.yml")
    self.assertTrue((self.deploy / "docker-compose.yml.new").exists())

  def test_force_overwrites_local_edits(self):
    rel = "docker-compose.yml"
    manifest = self.manifest()
    self.write(self.deploy / rel, "my edit")
    statuses = self.merge(manifest, force=True)
    self.assertEqual(statuses[rel], "updated")
    self.assertEqual((self.deploy / rel).read_text(encoding="utf-8"), f"new {rel}")

  def test_dry_run_writes_nothing(self):
    rel = "docker-compose.yml"
    manifest = self.manifest()
    statuses = self.merge(manifest, apply=False)
    self.assertEqual(statuses[rel], "updated")
    self.assertEqual((self.deploy / rel).read_text(encoding="utf-8"), f"old {rel}")
    self.assertFalse((self.deploy / f"{rel}.new").exists())


class InstallNeededFilesTest(SimpleTestCase):
  def test_local_install_installs_every_deployment_file(self):
    with tempfile.TemporaryDirectory() as tmp:
      directory = Path(tmp)
      mcm.set_verbose(False)
      self.addCleanup(mcm.set_verbose, True)
      mcm.download_V2_needed_files(directory, "leolivier/cousins-matter", None, None, local_files=True)
      for rel in mcm.MANAGED_FILES:
        self.assertTrue((directory / rel).is_file(), rel)
