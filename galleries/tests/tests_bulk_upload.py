import io
import os
import tempfile
import time
import zipfile
from unittest.mock import patch

from django.contrib.messages import get_messages
from django.core.exceptions import ValidationError
from django.test import override_settings
from django.urls import reverse
from django.core.files.uploadedfile import SimpleUploadedFile
from core.tests.test_django_q import django_q_sync_class
from core.utils import test_resource_full_path
from django_htmx.http import HttpResponseClientRefresh
from ..models import Gallery, Photo
from ..services import handle_zip
from ..tasks import ZipImport, cleanup_stale_zip_imports
from ..views import views_bulk
from .tests_utils import GalleryBaseTestCase


def _zip_bytes(files: dict[str, bytes]) -> bytes:
  buf = io.BytesIO()
  with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
    for name, content in files.items():
      zf.writestr(name, content)
  return buf.getvalue()


@django_q_sync_class
class TestBulkUpload(GalleryBaseTestCase):
  def test_bulk_upload_invalid_form_reports_field_errors(self):
    """An invalid form must flash its field errors, not raise (issue: ": ".join(code, error))."""
    response = self.client.post(reverse("galleries:bulk_upload"), {})
    self.assertEqual(response.status_code, 200)
    self.assertEqual(response["HX-Refresh"], "true")
    messages = [str(m) for m in get_messages(response.wsgi_request)]
    self.assertTrue(any(m.startswith("zipfile:") for m in messages), messages)

  def test_handle_zip_registers_populated_counts(self):
    """The cached snapshot must be taken after the task-count loop (regression)."""
    target = Gallery.objects.create(name="ordering-target", owner=self.member)
    zipfile = test_resource_full_path("test_bulk_import_flat.zip", __file__)
    group = "ordering-group"
    with open(zipfile, "rb") as f:
      zimport = handle_zip(
        SimpleUploadedFile("flat.zip", f.read(), content_type="application/zip"),
        group,
        self.member.id,
        target,
      )
    try:
      cached = ZipImport.get(group)
      self.assertIsNotNone(cached)
      self.assertEqual(cached.nbPhotos, zimport.nbPhotos)
      self.assertGreater(cached.nbPhotos, 0)
    finally:
      zimport.unregister()

  def test_handle_zip_rejects_zip_bomb(self):
    """Declared uncompressed size above the cap is refused before extraction."""
    data = _zip_bytes({"photo.jpg": b"\0" * (1024 * 1024)})
    with tempfile.TemporaryDirectory() as tmpbase, patch("galleries.services.ZIP_IMPORT_TMP_DIR", tmpbase):
      with override_settings(MAX_GALLERY_BULK_UPLOAD_UNCOMPRESSED_SIZE=1024 * 1024 - 1):
        with self.assertRaises(ValidationError):
          handle_zip(SimpleUploadedFile("bomb.zip", data, content_type="application/zip"), "bomb-group", self.member.id)
      self.assertEqual(os.listdir(tmpbase), [])

  def test_handle_zip_cleans_tmpdir_on_failure(self):
    data = _zip_bytes({"photo.jpg": b"not really a photo"})
    with tempfile.TemporaryDirectory() as tmpbase, patch("galleries.services.ZIP_IMPORT_TMP_DIR", tmpbase):
      with patch("zipfile.ZipFile.extractall", side_effect=OSError("disk full")):
        with self.assertRaises(OSError):
          handle_zip(SimpleUploadedFile("fail.zip", data, content_type="application/zip"), "fail-group", self.member.id)
      self.assertEqual(os.listdir(tmpbase), [])

  def test_cleanup_stale_zip_imports_removes_only_old_dirs(self):
    with tempfile.TemporaryDirectory() as tmpbase:
      old = os.path.join(tmpbase, "old")
      recent = os.path.join(tmpbase, "recent")
      os.mkdir(old)
      os.mkdir(recent)
      os.utime(old, (time.time() - 120, time.time() - 120))
      with patch("galleries.tasks.ZIP_IMPORT_TMP_DIR", tmpbase):
        cleanup_stale_zip_imports(max_age=60)
      self.assertFalse(os.path.exists(old))
      self.assertTrue(os.path.exists(recent))

  def test_bulk_upload_zip_without_photos_reports_nothing_to_import(self):
    data = _zip_bytes({"readme.txt": b"no photos here"})
    with tempfile.TemporaryDirectory() as tmpbase, patch("galleries.services.ZIP_IMPORT_TMP_DIR", tmpbase):
      response = self.client.post(
        reverse("galleries:bulk_upload"),
        {"zipfile": SimpleUploadedFile("empty.zip", data, content_type="application/zip")},
        follow=True,
      )
      self.assertEqual(response.status_code, 200)
      messages = [str(m) for m in get_messages(response.wsgi_request)]
      self.assertTrue(any("Nothing to import" in m for m in messages), messages)
      self.assertEqual(os.listdir(tmpbase), [])

  def test_bulk_folder_upload_no_target(self):
    """Tests bulk uploading photos from a zip file containing folders without a target gallery."""
    response = self.client.get(reverse("galleries:bulk_upload"))
    self.assertEqual(response.status_code, 200)
    self.assertIs(response.resolver_match.func.view_class, views_bulk.BulkUploadPhotosView)
    self.assertTemplateUsed(response, "galleries/bulk_upload.html")

    zipfile = test_resource_full_path("test_bulk_import.zip", __file__)
    # print("zipfile:", zipfile)
    response = self.client.post(
      reverse("galleries:bulk_upload"),
      {
        "zipfile": SimpleUploadedFile(
          "test_bulk_import.zip",
          open(zipfile, "rb").read(),
          content_type="application/zip",
        )
      },
      follow=True,
    )
    # self.print_response(response)
    self.assertEqual(response.status_code, 200)
    self.assertEqual(Gallery.objects.count(), 3)
    self.assertEqual(Photo.objects.count(), 16)
    g = Gallery.objects.get(name="root-gallery")
    self.assertEqual(g.photo_set.count(), 7)
    g = Gallery.objects.get(name="sub gallery")
    self.assertEqual(g.photo_set.count(), 6)
    g = Gallery.objects.get(name="sub gallery #2")
    self.assertEqual(g.photo_set.count(), 3)

  def test_bulk_flat_upload_no_target(self):
    """Tests bulk uploading photos from zip file without folders without a target gallery."""
    response = self.client.get(reverse("galleries:bulk_upload"))
    self.assertEqual(response.status_code, 200)
    self.assertIs(response.resolver_match.func.view_class, views_bulk.BulkUploadPhotosView)
    self.assertTemplateUsed(response, "galleries/bulk_upload.html")

    zipfile = test_resource_full_path("test_bulk_import_flat.zip", __file__)
    # print("zipfile:", zipfile)
    response = self.client.post(
      reverse("galleries:bulk_upload"),
      {
        "zipfile": SimpleUploadedFile(
          "test_bulk_import_flat.zip",
          open(zipfile, "rb").read(),
          content_type="application/zip",
        )
      },
      follow=True,
    )
    self.assertEqual(response.status_code, 200)
    self.assertEqual(response.content, b"")
    self.assertEqual(type(response), HttpResponseClientRefresh)

  def test_bulk_flat_upload_with_target(self):
    """Tests bulk uploading flat photos into a specific gallery."""
    target_gallery = Gallery.objects.create(name="target", owner=self.member)
    zipfile = test_resource_full_path("test_bulk_import_flat.zip", __file__)
    response = self.client.post(
      reverse("galleries:bulk_upload"),
      {
        "zipfile": SimpleUploadedFile(
          "test_bulk_import_flat.zip",
          open(zipfile, "rb").read(),
          content_type="application/zip",
        ),
        "gallery": target_gallery.id,
      },
      follow=True,
    )
    self.assertEqual(response.status_code, 200)

    # Check that the import gallery contains the imported photos
    self.assertEqual(target_gallery.photo_set.count(), 12)
