# util functions for cousinsmatter app
import logging
import math
import os
import shutil
import uuid
from contextlib import contextmanager
from datetime import datetime
from hashlib import blake2b
from io import BytesIO
from pathlib import Path
from PIL import Image, ImageOps, ImageFile
import nh3

# import pprint
import sys
import unicodedata
from urllib.parse import urlencode

from django.conf import settings
from django.core import paginator
from django.core.exceptions import PermissionDenied
from django.core.files.storage import FileSystemStorage, default_storage
from django.core.files.uploadedfile import InMemoryUploadedFile
from django.db import models
from django.db.models.fields.files import FieldFile
from django.forms import ValidationError
from django.shortcuts import render
from django.urls import reverse
from django.utils import formats
from django.utils.translation import gettext as _, get_language, gettext_lazy

from core.context_processors import override_settings
from core.media_cdn import cdn_media_url

VIDEO_EXTENSIONS = {".mp4", ".mov", ".webm", ".avi", ".mkv", ".m4v", ".ogv"}


def privacy_policy_url(language: str | None = None) -> str:
  """Platform privacy policy URL for ``language`` (default: the active one)."""
  lang = (language or get_language() or "en").split("-")[0].lower()
  return settings.PRIVACY_URL.replace("{lang}", lang)


# issue #120 try to avoid error about truncated images when creating thumbnails
ImageFile.LOAD_TRUNCATED_IMAGES = True

logger = logging.getLogger(__name__)


def get_test_absolute_url(url):
  return "http://testserver%s" % (url)


def check_file_size(file, limit):
  if file.size > limit:
    limitmb = math.floor(limit * 100 / (1024 * 1024)) / 100
    sizemb = math.floor(file.size * 100 / (1024 * 1024)) / 100
    filename = file.name
    raise ValidationError(
      _("Uploaded file %(filename)s is too big (%(sizemb)sMB), maximum is %(limitmb)sMB.")
      % {"filename": filename, "sizemb": sizemb, "limitmb": limitmb}
    )


class PageOutOfBounds(ValueError):
  def __init__(self, redirect_to):
    self.redirect_to = redirect_to


class Paginator(paginator.Paginator):
  possible_per_pages = [10, 25, 50, 100]
  max_pages = 2  # on both sides of the current page link

  @staticmethod
  def normalize_page_size(value, default_page_size):
    try:
      page_size = int(value)
    except (TypeError, ValueError):
      return default_page_size
    return page_size if page_size in Paginator.possible_per_pages else default_page_size

  def __init__(self, query_set, per_page, reverse_link=None, compute_link=None):
    # example of compute_link=lambda page: reverse('members:members_page', args=[gallery_id, page]))
    if not reverse_link and not callable(compute_link):
      raise TypeError("reverse_link not provided and compute_link is not callable")
    # if reverse_link and callable(compute_link):  # see _get_link, choice is compute_link first
    #     raise TypeError("reverse_link provided and compute_link is callable: which one to choose?")
    super().__init__(query_set, per_page)
    self.reverse_link = reverse_link
    self.compute_link = compute_link

  def _get_link(self, idx):
    return self.compute_link(idx) if self.compute_link else reverse(self.reverse_link, args=[idx])

  def get_page_data(self, page_num, group_by=None):
    page_num = min(page_num, self.num_pages)
    page = self.page(page_num)
    # compute a page range from the initial range + or -max-pages
    page.first = max(0, page_num - self.max_pages - 1)
    page.last = min(self.num_pages + 1, page_num + self.max_pages)
    if page.first == 0:
      page.last = min(self.num_pages, 2 * self.max_pages) + 1
    elif page.last == self.num_pages + 1:
      page.first = max(0, page.last - 2 * self.max_pages - 1)
    page.page_range = self.page_range[page.first : page.last]
    page.num_pages = self.num_pages
    # compute page links
    page.page_links = [self._get_link(i) for i in page.page_range]
    page.first_page_link = self._get_link(1)
    page.last_page_link = self._get_link(self.num_pages)
    page.possible_per_pages = self.possible_per_pages
    if group_by:
      grouped_object_list = {}
      for obj in page.object_list:
        if group_by not in obj.__dict__:
          raise ValueError(f"Object {obj} has no attribute {group_by}")
        group = getattr(obj, group_by)
        if group not in grouped_object_list:
          grouped_object_list[group] = []
        grouped_object_list[group].append(obj)
      page.object_list = grouped_object_list

    # pprint.pprint(vars(page))
    return page

  @staticmethod
  def get_page(
    request,
    object_list,
    page_num,
    reverse_link=None,
    compute_link=None,
    default_page_size=100,
    group_by=None,
  ):
    page_size = Paginator.normalize_page_size(request.GET.get("page_size"), default_page_size)
    ptor = Paginator(object_list, page_size, reverse_link=reverse_link, compute_link=compute_link)
    page_num = int(page_num) if page_num else ptor.num_pages
    if page_num > ptor.num_pages:
      url = ptor._get_link(ptor.num_pages)
      url += ("&" if "?" in url else "?") + urlencode({"page_size": page_size})
      raise PageOutOfBounds(url)
    return ptor.get_page_data(page_num, group_by=group_by)


@contextmanager
def temporary_log_level(logger, level):
  original_level = logger.level
  logger.setLevel(level)
  try:
    yield
  finally:
    logger.setLevel(original_level)


def remove_accents(input_str):
  """remove accents from a string, including diacritical marks"""
  nfkd_form = unicodedata.normalize("NFKD", input_str)
  return "".join([c for c in nfkd_form if not unicodedata.combining(c)])


def create_image(image_file, content_type="image/jpeg"):
  """
  Create a Django InMemoryUploadedFile object from a local image file.

  Args:
      image_file: local image file
      content_type: MIME type of the image file (default: 'image/jpeg')

  Returns:
      InMemoryUploadedFile ready to be processed by Django
  """
  membuf = BytesIO()
  with Image.open(image_file) as img:
    img.save(membuf, format="JPEG", quality=90)
    membuf.seek(0)
    size = sys.getsizeof(membuf)
    return InMemoryUploadedFile(membuf, "ImageField", os.path.basename(image_file), content_type, size, None)


def test_resource_full_path(image_file_basename, file__):
  return os.path.join(os.path.dirname(file__), "resources", image_file_basename)


def create_test_image(file__, image_file_basename, content_type="image/jpeg"):
  image_file = test_resource_full_path(image_file_basename, file__)
  return create_image(image_file, content_type)


@contextmanager
def set_test_media_root(test_file):
  """
  Context manager to set the MEDIA_ROOT to a temporary directory
  within the test file's directory. This is useful for tests that
  need to write files to the media directory. The temporary
  directory is automatically deleted after the test is complete.

  Args:
      test_file: The current test file.

  Yields:
      None
  """
  test_file = os.path.relpath(test_file, settings.BASE_DIR)
  # test_media_root = os.path.join(os.path.dirname(test_file), "media")
  # os.makedirs(test_media_root, exist_ok=True)
  # Unique per test context: on a remote backend (S3/R2, CI) this value is the
  # storage location prefix, and concurrent CI runs share one bucket. With a
  # fixed prefix, one run could delete objects another run was still using.
  # Remote objects are left behind; clean the CI bucket occasionally.
  submedia_reltestdir = f"test_{uuid.uuid4().hex}"
  test_media_root = os.path.join(settings.MEDIA_REL, submedia_reltestdir)
  dst = default_storage
  # default_storage is a lazy proxy: "location" lives on the wrapped backend,
  # not in the proxy's __dict__. hasattr covers both, so remote backends are
  # isolated under the unique test prefix too.
  has_location = hasattr(dst, "location")
  old_storage_location = dst.location if has_location else None
  try:
    with override_settings(MEDIA_ROOT=test_media_root):
      if has_location:
        dst.location = test_media_root
      yield
  finally:
    if has_location:
      dst.location = old_storage_location
    if os.path.isdir(test_media_root):
      shutil.rmtree(test_media_root)


def test_media_root_decorator(test_file):
  """
  Decorator that sets the MEDIA_ROOT to a temporary directory
  within the test file's directory during the test. This is useful
  for tests that need to write files to the media directory. The
  temporary directory is automatically deleted after the test is
  complete.
  """

  def decorator(cls):
    orig_setUp = cls.setUp
    orig_tearDown = cls.tearDown

    def setUp(self, *args, **kwargs):
      self.test_media_root_context = set_test_media_root(test_file)
      self.test_media_root_context.__enter__()
      orig_setUp(self, *args, **kwargs)

    def tearDown(self, *args, **kwargs):
      orig_tearDown(self, *args, **kwargs)
      self.test_media_root_context.__exit__(None, None, None)

    cls.setUp = setUp
    cls.tearDown = tearDown
    return cls

  return decorator


def allowed_date_formats():
  """
  Returns a list of date formats that are expected to be valid for the current language.
  The formats are those that are expected for DATETIME_INPUT_FORMATS in the current locale.
  Formats that include seconds or microseconds are removed from the list.
  """
  current_language = get_language()  # Retrieves the active locale, e.g. 'fr'.
  # Retrieves the list of expected date formats for the current locale
  # Ex for 'fr': ['%d/%m/%Y', '%d.%m.%Y', '%d-%m-%Y', ...]
  date_formats = formats.get_format("DATETIME_INPUT_FORMATS", lang=current_language)
  # remove formats with seconds and microseconds
  date_formats = [
    date_format for date_format in date_formats if not date_format.endswith("%f") and not date_format.endswith("%S")
  ]

  return date_formats


def parse_locale_date(date_string_to_parse):
  parsed_datetime = None
  date_formats = allowed_date_formats()

  for date_format in date_formats:
    try:
      # Try parsing the string with the current format
      parsed_datetime = datetime.strptime(date_string_to_parse, date_format)
      # If we succeed, we have our date and stop the loop.
      break
    except (ValueError, TypeError):
      # If the format doesn't match, continue with the next one
      continue

  if parsed_datetime:
    return parsed_datetime
  else:
    translated_date_formats = [translate_date_format(date_format) for date_format in date_formats]
    raise ValidationError(
      _("Date '%(date_string_to_parse)s' does not match any expected format: %(translated_date_formats)s.")
      % {
        "date_string_to_parse": date_string_to_parse,
        "translated_date_formats": translated_date_formats,
      }
    )


# Listing strftime format codes for makemessages
FORMAT_CODE_DESCRIPTIONS = {
  "%d": gettext_lazy("DD"),
  "%m": gettext_lazy("MM"),
  "%Y": gettext_lazy("YYYY"),
  "%y": gettext_lazy("YY"),
  "%H": gettext_lazy("HH"),
  "%I": gettext_lazy("hh"),
  "%p": gettext_lazy("AM/PM"),
  "%M": gettext_lazy("mm"),
  "%S": gettext_lazy("ss"),
}


def translate_date_format(format_string):
  """
  Translates a date/time format string (strftime) into a description
  in the current locale (eg: %d/%m/%Y -> JJ/MM/AAAA in French and DD/MM/YYYY in English).
  """
  translated_parts = []
  i = 0
  while i < len(format_string):
    if format_string[i] == "%":
      if i + 1 < len(format_string):
        code = format_string[i : i + 2]
        # Handle the double percentage '%%' which means a literal '%'.
        if code == "%%":
          translated_parts.append("%")
        elif code in FORMAT_CODE_DESCRIPTIONS:
          # Add translated description
          translated_parts.append(str(FORMAT_CODE_DESCRIPTIONS[code]))
        else:
          # If the code is not in our dictionary, add it as is
          translated_parts.append(code)
        i += 2
      else:
        # A single '%' at the end of the string
        translated_parts.append("%")
        i += 1
    else:
      # Add literal characters as is
      translated_parts.append(format_string[i])
      i += 1

  return "".join(translated_parts)


def is_video_file(name: str) -> bool:
  """Returns True if the given filename/path has a recognized video extension."""
  _, ext = os.path.splitext(str(name))
  return ext.lower() in VIDEO_EXTENSIONS


def versioned_thumbnail_name(file_stem: str, data: bytes) -> str:
  """Names a generated thumbnail after a digest of its content.

  Media ETags are derived from the storage path (see core.views.views_general._download_media),
  so keeping the same name when a thumbnail is regenerated would leave clients on the stale
  copy forever. A content digest makes every version a new path, hence a new URL and ETag.
  """
  return f"{file_stem}-{blake2b(data, digest_size=4).hexdigest()}.webp"


def create_video_thumbnail(video_field: FieldFile, size: int) -> InMemoryUploadedFile:
  """
  Extracts the first frame from a video file and returns it as a WEBP thumbnail.

  :param video_field: The video FileField instance.
  :param size: The maximum size (width or height) of the thumbnail.
  :return: An InMemoryUploadedFile representing the thumbnail.
  """
  import av
  from tempfile import NamedTemporaryFile

  name = video_field.name or ""
  filename = os.path.basename(name)
  file_stem, file_extension = os.path.splitext(filename)
  file_extension = file_extension.lower()
  if file_extension not in VIDEO_EXTENSIONS:
    # Fallback to a safe default extension for the temporary video file
    file_extension = ".mp4"
  # Write the video to a named temp file so PyAV can open it
  with NamedTemporaryFile(suffix=file_extension, delete=False) as tmp:
    tmp_path = tmp.name
    if video_field.file.closed:
      video_field.file = default_storage.open(name, "rb")
    tmp.write(video_field.file.read())

  try:
    with av.open(tmp_path) as container:
      stream = container.streams.video[0]
      for frame in container.decode(stream):
        img = frame.to_image()
        break
      else:
        raise ValueError("Could not read a frame from the video.")

    img.thumbnail((size, size))

    output_thumb = BytesIO()
    img.save(output_thumb, format="WEBP", quality=90)
    data = output_thumb.getvalue()
    thumb_size = sys.getsizeof(output_thumb)
    logger.debug(f"Extracted video thumbnail for {video_field.name}, size={thumb_size}")
    return InMemoryUploadedFile(
      BytesIO(data), "ImageField", versioned_thumbnail_name(file_stem, data), "image/webp", thumb_size, None
    )
  finally:
    os.unlink(tmp_path)


def create_thumbnail(image: FieldFile, size: int) -> InMemoryUploadedFile | FieldFile:
  """
  Creates a thumbnail for an image file.

  If the image is larger than settings.GALLERIES_THUMBNAIL_SIZE, it is resized
  to that size and saved as a new file. Otherwise, the original image is used
  as the thumbnail.

  :param image: The FileField holding the image to create a thumbnail for.
  :param size: The requested size of the thumbnail. If the image is larger
      than this, it is resized.
  :return: An InMemoryUploadedFile representing the thumbnail.
  """
  name = image.name or ""
  if not image.storage.exists(name):
    logger.warning(f"create_thumbnail: file '{name}' not found in storage, skipping thumbnail generation")
    return image
  if image.file.closed:
    image.file = default_storage.open(name, "rb")
  with Image.open(image.file) as imgf:
    img_width, img_height = imgf.size
    if img_height <= size or img_width <= size:
      return image
    imgf.thumbnail((size, size))
    img = ImageOps.exif_transpose(imgf)  # avoid image rotating
    output_thumb = BytesIO()
    # use WEBP format for thumbnails instead of JPEG to avoid loss of transparency
    img.save(output_thumb, format="WEBP", quality=90)
    data = output_thumb.getvalue()
    filename = name.split("/")[-1]
    file_stem, _ = os.path.splitext(filename)
    thumb_size = sys.getsizeof(output_thumb)
    thumbnail = InMemoryUploadedFile(
      BytesIO(data), "ImageField", versioned_thumbnail_name(file_stem, data), "image/webp", thumb_size, None
    )
    logger.debug(f"Resized and saved thumbnail for {name}, size={thumb_size}")
    return thumbnail


def protected_media_url(media):
  media = str(media)
  # print("media=", media, "settings.MEDIA_ROOT=", settings.MEDIA_ROOT)
  if media.startswith(str(settings.MEDIA_ROOT)):
    media = media[len(str(settings.MEDIA_ROOT)) + 1 :]
  else:
    # for a file in base_dir/media when MEDIA_ROOT has been changed
    p = str(settings.BASE_DIR / settings.MEDIA_REL)
    if media.startswith(p):
      media = media[len(p) + 1 :]
  # With the CDN, sign here instead of redirecting: sync views run on one
  # thread under ASGI, so a page full of images would queue on /protected_media.
  if getattr(settings, "MEDIA_CDN_URL", None) and getattr(settings, "MEDIA_CDN_SECRET", ""):
    try:
      upstream = default_storage.url(media)
    except Exception:  # signing or unsafe name: keep the authenticated view
      upstream = None
    if upstream and not upstream.startswith(str(settings.MEDIA_URL)):
      # Lazy images may be fetched minutes after the render; the Worker URL's
      # upstream (the presigned storage URL) lives one hour anyway.
      signed = cdn_media_url(media, upstream, ttl=max(int(getattr(settings, "MEDIA_CDN_TTL", 120)), 3600))
      if signed:
        return signed
  return reverse("get_protected_media", args=[media])


def check_edit_permission(request, owner):
  # Ownerless rows (admin/ORM-created) are managed by tenant admins only.
  is_admin = request.user.is_superuser or request.user.is_tenant_admin
  if is_admin or (owner is not None and owner.id == request.user.id):
    return True
  raise PermissionDenied(_("You do not have permission to edit/delete this object."))


# Tags/attributes accepted from rich-text (summernote) content; everything else,
# in particular scripts, event handlers (on*) and javascript: URLs, is stripped.
_RICH_HTML_TAGS = {
  "a",
  "b",
  "blockquote",
  "br",
  "caption",
  "code",
  "col",
  "colgroup",
  "div",
  "em",
  "figure",
  "figcaption",
  "h1",
  "h2",
  "h3",
  "h4",
  "h5",
  "h6",
  "hr",
  "i",
  "img",
  "li",
  "ol",
  "p",
  "pre",
  "s",
  "small",
  "span",
  "strike",
  "strong",
  "sub",
  "sup",
  "table",
  "tbody",
  "td",
  "tfoot",
  "th",
  "thead",
  "tr",
  "u",
  "ul",
}


def sanitize_rich_html(html: str) -> str:
  """
  Sanitize rich-text HTML produced by summernote (or pasted by users).

  Use at render time for fields whose templates render with autoescape off; it
  also cleans up data saved before sanitizing was introduced.
  """

  return nh3.clean(
    html,
    tags=_RICH_HTML_TAGS,
    attributes={
      "a": {"href", "title"},
      "img": {"src", "alt", "width", "height"},
      "*": {"class"},
    },
    url_schemes={"http", "https", "mailto"},
    link_rel="noopener noreferrer",
  )


def _fs_rmtree(storage, prefix):
  if isinstance(storage, FileSystemStorage):  # special case for FileSystemstorage1
    path = Path(settings.MEDIA_ROOT) / prefix
    if os.path.isdir(path):
      shutil.rmtree(path)
    return True
  return False


def _rm_emty_folders(storage, folder_stack):
  # delete empty folders
  while folder_stack:
    path = folder_stack.pop()
    try:
      storage.delete(path)
    except Exception:
      pass  # nosec B110


def _recursive_rmtree(storage, prefix):
  stack = [prefix]
  dstack = [prefix]
  while stack:
    path = stack.pop()
    try:
      dirs, files = storage.listdir(path)
    except NotImplementedError:
      break
    # delete files
    for f in files:
      name = f"{path}/{f}"
      try:
        storage.delete(name)
      except Exception:
        pass  # nosec B110
    # stack subfolders
    for d in dirs:
      stack.append(f"{path}/{d}")
      dstack.append(f"{path}/{d}")

  _rm_emty_folders(storage, dstack)
  return


def storage_rmtree(storage, prefix):
  """
  Tries to delete all objects under `prefix` as well as `prefix` itself for a given Storage. prefix is a posix path
  - storage: an instance of Storage (or subclass)
  - prefix: path related to MEDIA_ROOT without leading slash (e.g. "clients/client_42")
  """
  if not prefix or str(prefix).strip("/") == "":
    logger.warning("Attempted to delete MEDIA_ROOT via storage_rmtree with empty prefix. Aborting.")
    return

  if _fs_rmtree(storage, prefix):
    return

  prefix = str(prefix).strip("/")
  # Generic attempt: list recursively via listdir if available
  if hasattr(storage, "listdir"):
    _recursive_rmtree(storage, prefix)
    return

  # If listdir not available (e.g. some backends), try direct deletion of prefix
  logger.warning(f"listdir not available for {storage} - trying to delete {prefix} directly")
  storage.delete(f"{prefix}/")


def confirm_delete_modal(
  request, title, msg, expected_value=None, hx_params=None, button_text=None, button_icon=None, button_class=None
):
  return render(
    request,
    "core/common/confirm-delete-modal.html",
    {
      "ays_title": title,
      "ays_msg": msg,
      "expected_value": expected_value,
      "hx_params": hx_params,
      "button_text": button_text,
      "button_icon": button_icon,
      "button_class": button_class,
    },
  )


# MakeDate not available in Django ?
class MakeDate(models.Func):
  function = "MAKE_DATE"
  output_field = models.DateField()
