"""Unit tests for the release-file merge used by ``manage_cousins_matter.py upgrade``."""

import os
import tempfile
from pathlib import Path
from unittest.mock import patch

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


class RepoDetectionTest(SimpleTestCase):
  def test_repo_from_image(self):
    self.assertEqual(mcm.repo_from_image("ghcr.io/acme/cousins-matter:latest"), "acme/cousins-matter")
    self.assertEqual(mcm.repo_from_image("ghcr.io/acme/cousins-matter@sha256:abc"), "acme/cousins-matter")
    self.assertIsNone(mcm.repo_from_image("cmm:latest"))
    self.assertIsNone(mcm.repo_from_image(None))

  def test_explicit_repo_wins(self):
    with tempfile.TemporaryDirectory() as tmp:
      with patch.dict(os.environ, {"COUSINS_MATTER_IMAGE": "ghcr.io/acme/cousins-matter:latest"}):
        self.assertEqual(mcm.resolve_github_repo(Path(tmp), "other/repo", {}), "other/repo")

  def test_repo_from_env_image(self):
    with tempfile.TemporaryDirectory() as tmp:
      with patch.dict(os.environ, {"COUSINS_MATTER_IMAGE": "ghcr.io/acme/cousins-matter:latest"}):
        self.assertEqual(mcm.resolve_github_repo(Path(tmp), None, {}), "acme/cousins-matter")

  def test_manifest_beats_compose_default(self):
    with tempfile.TemporaryDirectory() as tmp:
      directory = Path(tmp)
      (directory / "docker-compose.yml").write_text(
        "services:\n  app:\n    image: ${COUSINS_MATTER_IMAGE:-ghcr.io/leolivier/cousins-matter:latest}\n",
        encoding="utf-8",
      )
      with (
        patch.dict(os.environ, {"COUSINS_MATTER_IMAGE": ""}),
        patch.object(mcm, "git_remote_repo", return_value=None),
      ):
        self.assertEqual(
          mcm.resolve_github_repo(directory, None, {"github_repo": "acme/cousins-matter"}), "acme/cousins-matter"
        )

  def test_compose_image_is_last_resort(self):
    with tempfile.TemporaryDirectory() as tmp:
      directory = Path(tmp)
      (directory / "docker-compose.yml").write_text(
        "services:\n  app:\n    image: ghcr.io/acme/cousins-matter:v1\n", encoding="utf-8"
      )
      with (
        patch.dict(os.environ, {"COUSINS_MATTER_IMAGE": ""}),
        patch.object(mcm, "git_remote_repo", return_value=None),
      ):
        self.assertEqual(mcm.resolve_github_repo(directory, None, {}), "acme/cousins-matter")

  def test_default_repo(self):
    with tempfile.TemporaryDirectory() as tmp:
      with (
        patch.dict(os.environ, {"COUSINS_MATTER_IMAGE": ""}),
        patch.object(mcm, "git_remote_repo", return_value=None),
      ):
        self.assertEqual(mcm.resolve_github_repo(Path(tmp), None, {}), mcm.DEFAULT_GITHUB_REPO)

  def test_git_remote_repo(self):
    class Result:
      returncode = 0
      stdout = "git@github.com:acme/cousins-matter.git\n"

    with patch.object(mcm, "run", return_value=Result()):
      self.assertEqual(mcm.git_remote_repo(Path(".")), "acme/cousins-matter")
    Result.stdout = "https://github.com/acme/cousins-matter.git\n"
    with patch.object(mcm, "run", return_value=Result()):
      self.assertEqual(mcm.git_remote_repo(Path(".")), "acme/cousins-matter")
    Result.stdout = "https://gitlab.com/foo/bar.git\n"
    with patch.object(mcm, "run", return_value=Result()):
      self.assertIsNone(mcm.git_remote_repo(Path(".")))
