---
type: App Reference
title: Galleries
description: Photo/video galleries — nested gallery tree, photo import (single and bulk zip via Django-Q), thumbnails, protected storage
tags: ["app", "galleries"]
status: draft
stale_after: 2029-12-27
generated: { by: claude-code/deepseek-v4.1-flash, at: 2026-12-27T12:00:00Z }
---

# Galleries

`galleries` manages photo (and video) galleries: a nested tree of
`Gallery` nodes holding `Photo` items, bulk import from a zip archive,
and automatic thumbnail generation. Both models inherit
[TenantModel](/apps/tenants.md) so every query is tenant-scoped through
`TenantManager`. Entry in the navbar is gated by the `show_galleries`
[feature flag](/apps/core.md#feature-flags-and-context-processors).

## Models (galleries/models.py)

### Gallery

- `name`, `description`, `slug` (slugified from name on `clean()`),
  `owner` (FK `members.Member`), `cover` (FK `Photo`, `SET_NULL`).
- `parent` FK to `self` builds the tree; a gallery cannot be its own
  parent. Slugs are unique per `(tenant, slug)`: gallery pages are
  addressed by the bare slug (`galleries:detail`), so a name already
  used anywhere in the tenant, whatever its parent, is refused with a
  friendly `ValidationError` (a second `get(slug=...)` match would raise
  `MultipleObjectsReturned`).
- `full_path()` joins the ancestors' slugs (`<parent path>/<slug>`);
  it is the **storage path** of the gallery (see below).
- `rec_children_list()` collects the subtree's gallery ids with a BFS
  in Python (one query + in-memory children map, no recursive SQL).
- `cover_url()` returns the protected URL of the cover's thumbnail, or
  `settings.DEFAULT_GALLERY_COVER_URL` when no cover.

### Photo

- `image` `FileField` (photos **and** videos, `is_video_file()` from
  `core.utils` decides), `thumbnail` `ImageField` (both accept paths up to
  1000 characters, covering the tenant prefix), `name`, `slug`,
  `description`, `date`, `gallery` FK (`CASCADE`),
  `uploaded_by` FK `Member`.
- **Render-time sanitization:** `Photo.description` (and
  `Gallery.description`, same rich-text widget) is rendered with
  `{% autoescape off %}` in `galleries/photo_detail.html`,
  `galleries/gallery_detail.html` and `galleries/galleries_list.html`
  and passes through the `sanitize` template filter ([core](/apps/core.md)
  — nh3 allowlist cleaner) which strips scripts, event handlers and
  non-https URLs, covering data stored before the fix.
- Upload paths (`photo_path`/`thumbnail_path`):
  `MEDIA_ROOT/[<tenant slug>/]settings.GALLERIES_DIR` (`"galleries"`,
  config/settings/base.py) **inside the gallery's `full_path()`**,
  thumbnails in a `thumbnails/` subfolder. The tenant segment is added only
  in multi-tenant mode via `tenants.storage.tenant_path`. Renaming a photo
  or moving it to another gallery rewrites the file on storage to match the
  new path (the move helper is the shared `tenants.storage.move_file`).
- Constraints/indexes: slugs unique per `(tenant, slug, gallery)`;
  indexes on `(tenant, gallery)`, `(tenant, name)`,
  `(tenant, gallery, id)`.
- `save()` runs `ensure_tenant()` + `full_clean()`, then wraps
  photo + thumbnail creation in `transaction.atomic()` so a thumbnail
  failure never leaves a photo without its thumbnail
  (issue #120). Videos get `create_video_thumbnail`, images
  `create_thumbnail` — both from [core.utils](/apps/core.md), sized by
  `settings.GALLERIES_THUMBNAIL_SIZE` (300 px).
- Files are deleted through a `post_delete` receiver wrapped in
  `transaction.on_commit()` so cascading gallery deletes only remove
  files once the rows are really gone.

`galleries/validators.py` adds `validate_zipfile_extension` (`.zip`
only) for the bulk-upload form; `check_image_size` (models.py) enforces
`MAX_PHOTO_FILE_SIZE` (5 MB) or `MAX_VIDEO_FILE_SIZE` (20 MB).

## Storage is protected

Photo files never live under `/media/public/`: they sit in
`MEDIA_ROOT/[<tenant slug>/]galleries/...` and are streamed by the
[protected media](/modules/protected-media.md) view, which checks login
and, in multi-tenant mode, that the first path segment is the caller's
tenant slug. Templates must build URLs with the `protected_media_url`
helper (`core.utils`), as `cover_url()` does.

## Views and URLs (galleries/urls.py, `app_name = "galleries"`)

- `""` — `GalleryTreeView` (tree built by `build_gallery_tree()` in
  services.py: all galleries in one query, children attached in Python
  as `cached_children`, no N+1).
- `"<slug:slug>"` (+ `/<page>`) — `GalleryDetailView` on
  `get_gallery_detail_queryset()` (owner/parent/cover selected, photo
  count annotated, children prefetched); paginated photo grid.
  `page_size` is normalized through `Paginator.normalize_page_size`
  (core.utils): invalid or out-of-list values fall back to
  `settings.DEFAULT_GALLERY_PAGE_SIZE`, so a bad query string never 500s
  or materializes every photo at once.
- Every slug-addressed view goes through `resolve_gallery()`
  (services.py): the URL carries no tenant, so an unscoped request
  (platform superuser, anonymous) prefers the default tenant's gallery,
  accepts a slug owned by a single tenant, and answers 404 when several
  tenants share it — never `MultipleObjectsReturned`. The tree itself
  stays unscoped for a superuser, who sees every family's galleries.
- `create`, `"<slug:parent_gallery>/createsub"`, `edit`, `delete`
  (`delete_gallery` uses `confirm_delete_modal` from core.utils).
- `photo/<pk>` — `PhotoDetailView`, `edit_photo`, `delete_photo`,
  `get_fullscreen_photo` (prev/next navigation via
  `get_next_prev_photo()` in services.py). The fullscreen partial
  (`photo_fullscreen.html#image`) also renders the photo `name` as a
  bottom caption, so it stays in sync when swiping or during a
  slideshow. `PhotoDetailView` and
  `PhotoEditView` build their queryset per request via `get_queryset()`
  so the photo resolves through the tenant-scoped manager — another
  tenant's photo is a 404 (a class-level `queryset` attribute would be
  frozen at import time, before any tenant is active).
- `<slug:gallery>/photos` — `PhotoAddView` (single upload).

## Bulk zip import

`BulkUploadPhotosView` (`galleries/views/views_bulk.py`,
`bulk_upload`) accepts a zip file and hands it to `handle_zip()`
(`galleries/services.py`):

1. The summed declared uncompressed size of the zip entries is checked
   against `MAX_GALLERY_BULK_UPLOAD_UNCOMPRESSED_SIZE` (200 MB default,
   zip bomb guard) before extraction; a larger archive raises
   `ValidationError`. The zip is extracted to a temp directory under
   `ZIP_IMPORT_TMP_DIR` (shared base so orphans can be swept); `ZipImport`
   (a dataclass in `galleries/tasks.py`) is created and, once every task
   is submitted, registered in the shared cache keyed by a `task_group`
   uuid (24 h TTL, so it survives a web restart and is visible to every
   process). A failed extraction removes the temp directory immediately.
2. Directory tree → gallery tree: `_get_or_create_gallery()` creates
   missing galleries recursively inside one `transaction.atomic()`
   (paths are normalized and checked for `..`, raising
   `SuspiciousFileOperation` on traversal attempts; existing galleries
   are reused untouched so hand-written descriptions survive).
   Folders without images are skipped; only their ancestor galleries
   that contain images get created, via `_get_parent_gallery()` on
   the image-bearing folders' paths.
3. One Django-Q task per image: `handle_photo_file()` →
   `create_photo()`, wrapped in `tenant_context(...)` because the
   Q worker has no request/middleware
   (see [Tenants](/apps/tenants.md)). Images are exif-transposed,
   re-encoded to JPEG (quality 90), dated from EXIF
   `DateTimeOriginal`/`DateTime`, and a photo with the same name in
   the same gallery is **overwritten**. Errors are captured and
   reported per photo instead of aborting the import.

Progress is polled by HTMX: `upload_progress/<group_id>` reads
`ZipImport.get(group)` plus Django-Q's `count_group`/`result_group`,
renders `core/common/progress-bar.html` and, when finished, cleans the
temp directory, unregisters the `ZipImport` and shows a summary
(galleries and photos created, per-photo errors). A zip with no photos
is intercepted in `BulkUploadPhotosView.post`, cleaned up and reported
as "Nothing to import" instead of rendering a division by zero. The
hourly `cleanup_stale_zip_imports` schedule (core `post_migrate`) sweeps
`ZIP_IMPORT_TMP_DIR` directories older than the 24 h cache TTL left
behind by a stopped poller or a down qcluster.

## Performance

`galleries_tags.complete_photos_data` materializes the page's photo list once and filters
boundary photos by `gallery_id`; `GalleryAdmin`/`PhotoAdmin` use `list_select_related`.

## See also

- [Core](/apps/core.md) — protected media, thumbnails helpers, feature flags
- [Tenants](/apps/tenants.md) — tenant scoping of galleries/photos, `tenant_context` in Q workers
- [Protected media](/modules/protected-media.md) — why gallery files are never public
- [Notifications](/modules/notifications.md) — not used here (galleries do not notify followers)
- [Media storage](https://cousinsmatter.com/en/media-storage/) — where media live and how they are served
