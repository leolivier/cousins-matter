import logging
import mimetypes
import os
import pathlib
import shutil
import tempfile
import zipfile

from django.conf import settings
from django.core.exceptions import SuspiciousFileOperation
from django.db import transaction
from django.db.models import Count, ObjectDoesNotExist, Prefetch
from django.forms import ValidationError
from django.http import Http404
from django.shortcuts import get_object_or_404
from django.utils.translation import gettext as _

from django_q.brokers import get_broker
from django_q.tasks import async_task

from tenants.scoping import current_or_default_tenant, get_current_tenant

from .models import Gallery, Photo
from .tasks import ZIP_IMPORT_TMP_DIR, ZipImport, cleanup_stale_zip_imports, handle_photo_file, post_create_photo

logger = logging.getLogger(__name__)


# --------------------------------------------------------------------------------------
# gallery detail / tree
# --------------------------------------------------------------------------------------


def get_galleries():
  """
  Galleries of the active tenant, falling back to the default tenant.

  Used where a gallery must be *chosen* (parent/cover pickers, zip import): writes fall
  back to the default tenant (``TenantModel.ensure_tenant()``), so the choices a platform
  superuser is offered must be the default tenant's ones, never every tenant's.
  """
  return Gallery.unscoped.filter(tenant=current_or_default_tenant())


def resolve_gallery(slug, queryset=None):
  """
  Fetch the gallery addressed by the bare ``slug`` of its URL, or raise ``Http404``.

  Regular members are scoped to their tenant by ``TenantManager``. An unscoped request
  (platform superuser, anonymous) matches the same slug in every tenant and a flat URL
  cannot target one: prefer the default tenant's gallery (the one such a user writes to),
  else accept the slug when a single tenant owns it. A slug shared by several tenants
  stays ambiguous and is reported as not found instead of raising
  ``MultipleObjectsReturned`` on ``get()``.
  """
  base = queryset if queryset is not None else Gallery.unscoped
  tenant = get_current_tenant()
  if tenant is not None:
    return get_object_or_404(base, slug=slug, tenant=tenant)
  gallery = base.filter(slug=slug, tenant=current_or_default_tenant()).first()
  if gallery is None:
    matches = list(base.filter(slug=slug)[:2])
    if len(matches) > 1:
      raise Http404(_("Several galleries share this name; open the one you want from the admin."))
    gallery = matches[0] if matches else None
  if gallery is None:
    raise Http404(_("Gallery not found"))
  return gallery


def get_gallery_detail_queryset():
  """
  Base queryset for the gallery detail view: owner/parent/cover selected, photo count
  annotated, and children prefetched with their cover. The view resolves the gallery on
  top of this with ``resolve_gallery()`` — fetching by slug is an HTTP/view concern.
  """
  return (
    Gallery.objects
    .select_related("owner", "parent", "cover")
    .annotate(photo_count=Count("photo"))
    .prefetch_related(Prefetch("children", queryset=Gallery.objects.select_related("cover")))
  )


def build_gallery_tree():
  """
  Builds the galleries tree for the tree view.

  Fetches all galleries in a single query (cover selected, photo count annotated) then
  assembles the parent→children relationships in Python onto each gallery's
  ``cached_children`` attribute, avoiding recursive N+1 queries. Returns the list of
  root galleries (each carrying its children on ``cached_children``); the view wraps
  it into the template context.
  """
  # unscoped on purpose for platform superusers: the tree lists every tenant's galleries
  all_galleries = list(Gallery.objects.select_related("cover").annotate(photo_count=Count("photo")).order_by("name"))

  by_id = {g.pk: g for g in all_galleries}
  for g in all_galleries:
    g.cached_children = []
  roots = []
  for g in all_galleries:
    if g.parent_id and g.parent_id in by_id:
      by_id[g.parent_id].cached_children.append(g)
    elif not g.parent_id:
      roots.append(g)

  return roots


# --------------------------------------------------------------------------------------
# photo navigation
# --------------------------------------------------------------------------------------


def get_next_prev_photo(pk, side):
  """
  Returns the photo neighbouring ``pk`` in its gallery (ordered by id), wrapping around
  at the edges. ``side`` is ``"prev"``, ``"next"`` or ``None`` (returns ``pk``'s photo).
  Raises ``Photo.DoesNotExist`` if ``pk`` does not exist.
  """
  # this raises an exception Photo.DoesNotExist if the photo doesn't exist
  if side is None:
    return Photo.objects.get(pk=pk)

  gallery_id = Photo.objects.only("gallery_id").get(pk=pk).gallery_id
  photos = Photo.objects.filter(gallery=gallery_id).order_by("id")

  match side:
    case "prev":
      photo = photos.filter(id__lt=pk).last()
      if not photo:
        photo = photos.last()
    case "next":
      photo = photos.filter(id__gt=pk).first()
      if not photo:
        photo = photos.first()
    case _:
      raise ValueError("Invalid side: %s" % side)

  return photo or Photo.objects.get(id=pk)


# --------------------------------------------------------------------------------------
# bulk zip import
# --------------------------------------------------------------------------------------


def _get_parent_gallery(path: str, zimport: ZipImport):  # path should be directory
  """
  Returns the gallery inside which the gallery denoted by path is to be created.
  args: "path" should be one of a folder
  """
  parent_dir = os.path.dirname(os.path.normpath(path))
  return _get_or_create_gallery(parent_dir, zimport) if parent_dir != "" else zimport.root_gallery


def _get_or_create_gallery(path: str, zimport: ZipImport):
  """
  Creates a Gallery object based on the path. The path should denote a folder.
  If the path is made of several embedded folders, all Galleries are created
  recursively and the parent relationship between galleries is built based on
  that. Paths are cleaned and checked before creating galleries.
  Throws SuspiciousFileOperation if a path traversal attempt is detected.
  If gallery with the same name and same parent already exists, it is simply
  returned and not updated to avoid overwriting handwritten description
  """
  # remove leading './', trailing slash and dots inside the path
  path = path.rstrip("/").removeprefix("./").replace("/./", "/")

  # check possible path traversal attempt (code from django internals)
  if ".." in pathlib.PurePath(path).parts:
    raise SuspiciousFileOperation(_("Detected path traversal attempt, '..' is not allowed in paths inside the zip file"))

  if path == ".":
    if zimport.root_gallery is None:
      raise ValidationError(_("Root gallery not found. Please select a root gallery. Create it first if necessary."))
    return zimport.root_gallery

  if path in zimport.galleries:  # gallery in cache
    return zimport.galleries[path]

  name = os.path.basename(os.path.normpath(path))
  description = _("Imported from zipfile directory %(path)s") % {"path": path}
  # Create the gallery and its not-yet-existing ancestors in a single transaction, so a
  # failure mid-chain never leaves a half-built gallery tree behind.
  with transaction.atomic():
    parent = _get_parent_gallery(path, zimport)

    # Create gallery if it does not already exists.
    # Don't update it otherwise as we might overwrite handwritten description.
    try:
      gallery = get_galleries().get(name=name, parent=parent)
    except ObjectDoesNotExist:
      gallery = Gallery.objects.create(name=name, parent=parent, description=description, owner_id=zimport.owner_id)
      zimport.nbGalleries += 1
  # store gallery in the cache
  zimport.galleries[path] = gallery
  return gallery


def _check_zip_size(zip_ref):
  """Refuse archives whose declared uncompressed size exceeds the configured cap (zip bomb)."""
  limit = settings.MAX_GALLERY_BULK_UPLOAD_UNCOMPRESSED_SIZE
  total = sum(info.file_size for info in zip_ref.infolist())
  if total > limit:
    raise ValidationError(
      _("The zip file expands to %(size)dMB, maximum allowed is %(limit)dMB.")
      % {"size": total // (1024 * 1024), "limit": limit // (1024 * 1024)}
    )


def handle_zip(zip_file, task_group, owner_id, root_gallery=None, tenant_id=None):
  """
  reads a zip file and creates galleries for each folder
  and create tasks to create photos inside these galleries for each image in the folder.
  Galleries are named by the folder names and photos by the image file names.
  Files which are not photos are simply ignored.

  ``tenant_id`` activates the importer's tenant for the galleries created here
  and for the per-photo Q-worker tasks (which run with no request/middleware).
  """
  if not zipfile.is_zipfile(zip_file):
    raise zipfile.BadZipFile(f"{zip_file} is not a zip file")

  cleanup_stale_zip_imports()
  # extract the zip file to a temporary directory
  with zipfile.ZipFile(zip_file, "r") as zip_ref:
    _check_zip_size(zip_ref)
    os.makedirs(ZIP_IMPORT_TMP_DIR, exist_ok=True)
    tmpdir = tempfile.mkdtemp(dir=ZIP_IMPORT_TMP_DIR)
    zimport = ZipImport(owner_id=owner_id, root=tmpdir, group=task_group, root_gallery=root_gallery)
    broker = get_broker()
    try:
      zip_ref.extractall(tmpdir)
      for dir, subdirs, files in os.walk(tmpdir):
        images = [file for file in files if mimetypes.guess_type(file)[0].startswith("image/")]
        if len(images) == 0:  # create galleries only if there are photos inside
          continue
        gallery_path = os.path.relpath(dir, tmpdir)  # get relative path from temp to see the galleries path
        gallery = _get_or_create_gallery(gallery_path, zimport)
        for image in images:
          async_task(
            handle_photo_file,
            zimport,
            dir,
            image,
            gallery.id,
            tenant_id,
            group=task_group,
            cached=False,
            hook=post_create_photo,
            broker=broker,
          )
          zimport.nbPhotos += 1
          logger.debug(f"created task for {image} group: {task_group}")

      # register only once nbPhotos/nbGalleries are populated: the cached snapshot
      # is what the progress poll reads.
      zimport.register()
    except Exception:
      shutil.rmtree(tmpdir, ignore_errors=True)
      zimport.unregister()
      raise
  return zimport
