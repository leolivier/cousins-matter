import logging
import os
import shutil
import sys
import tempfile
import time

# import time
from dataclasses import dataclass, field
from datetime import datetime
from django.core.cache import cache
from django.core.files.uploadedfile import InMemoryUploadedFile
from PIL import Image, ImageOps
from io import BytesIO
from django.forms import ValidationError
from django.utils.translation import gettext as _, gettext_lazy
from django_q.tasks import Task

from .models import Gallery, Photo
from tenants.models import Tenant
from tenants.scoping import tenant_context

logger = logging.getLogger(__name__)


@dataclass
class ZipImport:
  # temp directory where the zip is extracted
  root: str = ""
  # member id of the member who imports the photos
  owner_id: str = ""
  # galleries cache, contains both created and pre-existing galleries
  galleries: dict[str, Gallery] = field(default_factory=dict)
  # number of tasks created for importing photos
  nbPhotos: int = 0
  nbGalleries: int = 0
  root_gallery: Gallery | None = None
  group: str = ""  # group of tasks
  # photos and errors are sets to avoid duplicates, they are filled in upload_progress (so, after tasks are finished)
  photos: set[str] = field(default_factory=set)
  errors: set[str] = field(default_factory=set)

  def register(self):
    cache.set(_ZIP_IMPORT_KEY.format(self.group), self, _ZIP_IMPORT_TTL)

  def unregister(self):
    cache.delete(_ZIP_IMPORT_KEY.format(self.group))

  @classmethod
  def get(cls, group: str):
    return cache.get(_ZIP_IMPORT_KEY.format(group))


# Import progress lives in the cache so it survives a web restart and is
# visible to every process. The TTL bounds orphaned entries.
_ZIP_IMPORT_KEY = "galleries:zip_import:{}"
_ZIP_IMPORT_TTL = 24 * 60 * 60

# All bulk-import extractions live under one base directory so orphaned ones
# (browser stopped polling, qcluster down) can be swept without a registry.
ZIP_IMPORT_TMP_DIR = os.path.join(tempfile.gettempdir(), "cmm-zip-imports")


def cleanup_stale_zip_imports(max_age: int = _ZIP_IMPORT_TTL):
  """Remove zip import temp dirs older than max_age."""
  if not os.path.isdir(ZIP_IMPORT_TMP_DIR):
    return
  cutoff = time.time() - max_age
  for entry in os.scandir(ZIP_IMPORT_TMP_DIR):
    try:
      if entry.is_dir() and entry.stat().st_mtime < cutoff:
        shutil.rmtree(entry.path, ignore_errors=True)
    except OSError:
      logger.warning(f"Could not clean stale zip import directory {entry.path}", exc_info=True)


def create_photo(filename, filepath, zimport: ZipImport, gallery_id: str):
  """
  creates a photo object based on the filename and the content of the
  temporary file given by filepath (so filename should describe an image)
  Photos are named by the file name. All folders in the path are transformed
  into embedded Galleries.
  Photos date is computed from the exif data of the image.
  WARNING: if a Photo with the same name already exist in the same gallery, we override it
  with the new image and date.
  """
  # compute all needed fields
  filename_wo_ext, _ = os.path.splitext(filename)
  description = gettext_lazy("Imported from zipfile directory %(path)s") % {"path": filename}

  # create photo using an in memory buffer (BytesIO)
  membuffer = BytesIO()
  with Image.open(filepath) as imgf:
    img = ImageOps.exif_transpose(imgf)  # avoid image rotating
    img.save(membuffer, format="JPEG", quality=90)  # save the img in mem buffer
    exifdata = img.getexif()  # get exif data for the image date

  # reset buffer to beginning
  membuffer.seek(0)
  size = sys.getsizeof(membuffer)

  # compute exif date
  DateTimeOriginalKey = 36867
  DateTimeKey = 306
  date = exifdata.get(DateTimeOriginalKey) or exifdata.get(DateTimeKey)
  date = datetime.today() if date is None or date.startswith("0000") else datetime.strptime(date, "%Y:%m:%d %H:%M:%S").date()
  # create image from in memory buffer
  image = InMemoryUploadedFile(membuffer, "ImageField", f"{filename_wo_ext}.jpg", "image/jpeg", size, None)
  # create or update photo object in database
  # WARNING: if an image with the same name already exist in the gallery, we override it
  photo = Photo.objects.filter(name=filename, gallery__id=gallery_id).first()
  if photo:
    photo.image = image
    photo.date = date
    photo.save()
  else:
    photo = Photo.objects.create(
      name=filename, description=description, image=image, date=date, gallery_id=gallery_id, uploaded_by_id=zimport.owner_id
    )

  return os.path.relpath(filepath, zimport.root)


def handle_photo_file(zimport: ZipImport, dir: str, image: str, gallery_id: str, tenant_id=None):
  errors = []
  filepath = os.path.join(dir, image)
  photo_path = None
  try:
    # time.sleep(4)  # artificially slow down fo testing
    # The Q worker has no request/middleware, so activate the importer's tenant
    # for the tenant-scoped Photo/Gallery queries inside create_photo().
    with tenant_context(Tenant(pk=tenant_id) if tenant_id else None):
      photo_path = create_photo(image, filepath, zimport, gallery_id)
  except OSError as oserror:
    # print an error but continue with next photo
    error_msg = _("Unable to import photo '%(path)s', it was ignored") % {"path": os.path.relpath(filepath, zimport.root)}
    errors.append(f"""{error_msg}: {oserror.strerror}""")
    logger.exception(f"Error while importing photo {filepath}", exc_info=True)
  except ValidationError as verr:
    errors.extend(verr.messages)
    logger.exception(f"Error while importing photo {filepath}", exc_info=True)
  except Exception as e:
    errors.append(str(e))
    logger.exception(f"Error while importing photo {filepath}", exc_info=True)

  return photo_path, errors


def post_create_photo(task: Task):
  logger.info(f"create photo {task.args} status: {task.success} result: {task.result} group: {task.group}")
