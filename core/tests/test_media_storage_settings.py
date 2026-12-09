import importlib
import os
from unittest import mock

from django.core.files.storage import FileSystemStorage
from django.test import SimpleTestCase
from django.utils.module_loading import import_string
from storages.backends.s3 import S3Storage

from config.settings import base


def default_backend():
  """Resolve the configured media backend class.

  Asserting on the class (rather than the exact BACKEND string) lets a
  deployment wrap the backend without breaking the settings regression test.
  """
  return import_string(base.STORAGES["default"]["BACKEND"])


class MediaStorageSettingsTest(SimpleTestCase):
  """Regression test for issue #465: MEDIA_STORAGE must configure the
  "default" STORAGES alias (the one all uploads and media downloads use),
  not the unused "public" alias."""

  def test_default_is_local_filesystem_when_media_storage_unset(self):
    # base.py runs environ.Env.read_env(BASE_DIR / ".env") at import, which
    # re-injects .env values (e.g. MEDIA_STORAGE in the S3-mode CI image) into
    # os.environ on every reload. Stub read_env out so the tests control the
    # environment entirely; mock.patch.dict restores os.environ afterwards.
    with mock.patch.dict(os.environ), mock.patch.object(base.environ.Env, "read_env"):
      os.environ.pop("MEDIA_STORAGE", None)
      os.environ.pop("MEDIA_STORAGE_OPTIONS", None)
      try:
        importlib.reload(base)
        self.assertTrue(issubclass(default_backend(), FileSystemStorage))
        self.assertEqual(base.STORAGES["default"]["OPTIONS"]["location"], base.MEDIA_ROOT)
      finally:
        importlib.reload(base)

  def test_media_storage_configures_default_backend(self):
    env = {
      "MEDIA_STORAGE": "storages.backends.s3.S3Storage",
      "MEDIA_STORAGE_OPTIONS": '{"bucket_name": "test-bucket"}',
    }
    with mock.patch.dict(os.environ, env), mock.patch.object(base.environ.Env, "read_env"):
      importlib.reload(base)
      try:
        self.assertTrue(issubclass(default_backend(), S3Storage))
        # R2 and friends reject SigV2 presigned URLs; the default is SigV4
        self.assertEqual(
          base.STORAGES["default"]["OPTIONS"],
          {"bucket_name": "test-bucket", "signature_version": "s3v4"},
        )
      finally:
        importlib.reload(base)

  def test_explicit_s3_signature_version_is_preserved(self):
    env = {
      "MEDIA_STORAGE": "storages.backends.s3.S3Storage",
      "MEDIA_STORAGE_OPTIONS": '{"bucket_name": "test-bucket", "signature_version": "s3"}',
    }
    with mock.patch.dict(os.environ, env), mock.patch.object(base.environ.Env, "read_env"):
      importlib.reload(base)
      try:
        self.assertEqual(base.STORAGES["default"]["OPTIONS"]["signature_version"], "s3")
      finally:
        importlib.reload(base)
