---
type: Module Reference
title: Protected Media
description: The two media URL prefixes (/protected_media/, /public_media/), the streaming download views, storage settings, and what makes public media public
tags: ["module", "media"]
status: draft
stale_after: 2028-12-25
generated: { by: claude-code/glm-5.3-flash, at: 2026-11-27T00:00:00Z }
---

# Protected Media

Member content (avatars, photos, attachments) lives under `media/` and is
**never** linked directly: both media prefixes are Django routes that
authorize the request, so authentication always applies. On a local filesystem
the route then streams the bytes through Python; on a remote backend it answers
a redirect to a signed object URL and the bytes never touch this server (see
below). This is the one rule to remember — build media URLs with the helpers,
not with `MEDIA_URL` string concatenation in templates.

## URL prefixes and routes

`config/settings/base.py`:

- `MEDIA_ROOT = BASE_DIR/media`, `MEDIA_URL = "/protected_media/"` —
  everything uploaded through the default storage;
- `PUBLIC_MEDIA_ROOT = MEDIA_ROOT/"public"`, `PUBLIC_MEDIA_URL =
  "/public_media/"` — the anonymous subset (theme stylesheet, site logo, ...).

Routes in cousinsmatter/urls.py (`name="get_protected_media"` and
`name="get_public_media"`, both `"<path:media>"` under the prefix above).
Helpers: `protected_media_url()` in core/utils.py and its
`{% value|protected_media_url %}` filter in core/templatetags/cm_tags.py.
Grids and member lists mark thumbnails `loading="lazy" decoding="async"`, and
`base.html` preconnects to `settings.MEDIA_ORIGIN` (the remote storage origin),
so the first thumbnails do not pay DNS/TLS to the bucket.

## Views (core/views/views_general.py)

Both views funnel into `_download_media`:

- answers `If-None-Match` with a quoted blake2b ETag built from
  `"<request.user.username>@<media>"` (RFC 7232 quoting; cheap per-user
  caching, `304` when unchanged — answered before the storage is opened or
  signed, so a revalidation costs no remote read) and raises `Http404` on
  missing/unreadable files;
- **local backends**: streams the file in 64 KB chunks via `default_storage.open`.
  Only plain `image/*` and `video/*` (not SVG) are served inline with their
  guessed MIME type; every other file (HTML, PDF, archives, SVG…) is sent as
  `Content-Disposition: attachment` with `application/octet-stream` and
  `X-Content-Type-Options: nosniff`, so an uploaded file can never render as
  same-origin markup. The site CSP also restricts `form-action` to `'self'`
  (config/settings/base.py);
- **remote backends**: `_direct_media_url()` asks the backend for its own URL;
  when that URL is not served by this view (an absolute URL from S3, Cloudflare
  R2, MinIO, …) the response is a `302` to it with `Cache-Control: private,
  max-age=300` — deliberately shorter than the signed URL lifetime
  (`AWS_QUERYSTRING_EXPIRE`), or the browser would cache an expired link — so
  bandwidth and egress stay off the application server. No `exists()` HEAD
  runs on this path: it cost a bucket round trip on every thumbnail's critical
  path, so a missing key is answered by the bucket's XML 404 instead.
  `FileSystemStorage` answers with a path under `MEDIA_URL` —
  the URL this very view serves — so a filesystem deployment keeps streaming
  instead of looping;
- sends `Cache-Control: private, max-age=3600` on a streamed response: the
  browser caches, but shared caches (CDN, corporate proxies) must not, because
  the cache key cannot carry the user identity outside an Enterprise CDN.
  `/public_media/` sends `public, max-age=86400` instead — it is anonymous and
  identical for every visitor, so a CDN may serve it;
- the ETag is derived from the path, so regenerated thumbnails get a
  content-digest suffix (`<stem>-<8 hex>.webp`, `core.utils.versioned_thumbnail_name`)
  and therefore a new URL — otherwise clients would keep the stale copy. When
  putting a CDN in front of the app, keep `/protected_media/*` out of its cache
  (Cloudflare: a *Bypass cache* rule) or private media leaks between users;
- `download_protected_media` requires a login: it is a normal view and
  `core.middleware.LoginRequiredMiddleware` forces authentication on every
  path not listed in `LOGIN_REQUIRED_IGNORE_PATHS`
  (config/settings/base.py) — media prefixes are deliberately *not* exempted;
- in multi-tenant mode (`MULTI_TENANT_ENABLED`) the same view also checks
  that the path's first segment is `request.tenant.slug` and answers
  **404** otherwise. Platform superusers have `request.tenant = None` and
  stay unscoped (useful to inspect another family's files, and to verify a
  migration); with the flag off the check is skipped entirely because
  mono-tenant paths have no tenant segment;
- `download_public_media` is decorated `@login_not_required` and serves
  `PUBLIC_MEDIA_ROOT` only — the path it receives is re-prefixed with
  `public/` under `MEDIA_ROOT` and traversal is rejected, so nothing outside
  `media/public/` can leak through it;
- `_download_media` rejects with 404 any path containing a `..` part, an
  absolute path, or a backslash (a separator for S3-compatible storages)
  before any storage call: the tenant/public ACL must not depend on a proxy
  normalizing the URL.

Protected uploads are tenant-foldered in multi-tenant mode
(`media/<tenant slug>/…`); see [Media Storage](/specs/media-storage.md) for
the layout and `manage.py migrate_media_to_tenant_dirs` for migrating files
uploaded before the change.

## Media CDN (optional)

Setting `MEDIA_CDN_URL` and `MEDIA_CDN_SECRET` (plus `MEDIA_CDN_TTL`, 120 s by
default) puts a Cloudflare Worker in front of the object store
(`scripts/cloudflare/media-worker/`). `_direct_media_url()` then returns a
signed URL on the Worker host — the HMAC covers the media path and the expiry
(`core/media_cdn.py`) — instead of the backend's presigned URL.
`protected_media_url()` embeds that signed URL directly in the page when the
storage is remote, so the browser fetches the Worker without a
`/protected_media/` round trip per file: sync views run on a single
thread-sensitive executor under ASGI, and a page of N images would otherwise
queue on N serialized app requests. The view's redirect remains for direct
requests and for local storage. The Worker
verifies the token, fetches the storage's own URL (presigned for S3/R2), and
caches the bytes at the edge **by path** (the token and storage URL are not
part of the key), so every browser and every user share one copy;
`x-media-cache: HIT` reports it. Any backend whose `url()` is fetchable works
(R2, AWS S3, MinIO, …), not just R2. The path carries
the tenant slug and Django only signs it after the tenant check. The CDN origin
joins `img-src`/`media-src`/`connect-src` and is what `<link rel="preconnect">`
targets (`settings.MEDIA_ORIGIN`). The host is declared only in the Worker
config (`scripts/cloudflare/media-worker/wrangler.toml`, as a custom domain
that `wrangler deploy` turns into a proxied DNS record); `MEDIA_CDN_URL` must
use the same host. Without those variables the presigned redirect is unchanged.

## Storage settings

`STORAGES` (config/settings/base.py) defines one media storage, `"default"`
(rooted at `MEDIA_ROOT`, base_url `MEDIA_URL`). Setting `MEDIA_STORAGE`
(plus `MEDIA_STORAGE_OPTIONS`) replaces that alias with any Django storage
backend, e.g. S3; the download views go through `default_storage`, so they
follow. The "public" subset is the `public/` prefix inside the same backend.
Static files are separate (WhiteNoise) —
[Architecture](/architecture.md#static-and-media).

Contrast: files under `media/public/` are world-readable (no login) by
design; anything else needs an authenticated session. When you upload
something that must be reachable from unauthenticated contexts (email
images, the theme stylesheet, the site logo), put it in the public storage —
see core/tests/test_site_logo.py for the pattern.

# See also

- [Core](/apps/core.md#protected-media) — same views, core-app context.
- [Themes & Customization](/modules/themes.md) — the theme is inline CSS, not
  a public media file.
- [Architecture](/architecture.md#static-and-media) — proxies and static
  assets.
- User manual: media storage at
  <https://cousinsmatter.com/en/media-storage/>.
