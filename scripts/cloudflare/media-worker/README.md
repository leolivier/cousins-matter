# Media CDN Worker

Optional Cloudflare Worker that puts an edge cache in front of the media
store: R2, AWS S3, MinIO, or any backend whose `url()` returns a fetchable URL.

Without it, `/protected_media/<path>` redirects to a **presigned URL** that
changes on every request, so no browser or user shares a cache: each browser
downloads every thumbnail from the bucket. The Worker fixes that by caching
the object **by path** while Django keeps signing short-lived access tokens.

## Flow

1. Django (`core/media_cdn.py`) gets the storage's own URL (`default_storage.url`,
   presigned for S3/R2) and redirects to
   `https://<cdn-host>/<path>?e=<epoch>&s=<hmac>&u=<storage URL>`.
   The HMAC is `sha256("<path>:<epoch>:<storage URL>")`, so neither the path nor
   the storage URL can be swapped.
2. The Worker verifies the HMAC (constant-time compare) and the expiry.
3. On a cache miss it fetches the storage URL and stores the bytes in the edge
   cache under the path **without the token or the storage URL**, so the next
   browser with a fresh token gets `x-media-cache: HIT`. The Cache API drops
   a `private` response, so the stored copy is marked `public` while the
   response sent to the client stays `private`; every hit is re-checked against
   the HMAC before it is served.
4. Range requests bypass the cache and forward the `Range` header.

The path carries the tenant slug, and Django only signs it after the tenant
check. The token is short-lived (`MEDIA_CDN_TTL`, 120 s by default); the cache
is shared by path, not by token. The storage URL keeps its own expiry (1 h for
an S3 presigned URL), so a cache miss after that expiry needs a fresh page load,
like today.

## Deploy

The Worker only needs the secret; no bucket binding or credentials.

```bash
cd scripts/cloudflare/media-worker
npx wrangler login                                  # once
npx wrangler secret put MEDIA_CDN_SECRET            # openssl rand -hex 32
# edit wrangler.toml: pattern = "media.example.com", custom_domain = true
npx wrangler deploy
```

With `custom_domain = true`, `wrangler deploy` creates the proxied DNS record
and certificate for `media.example.com` in the Worker's account. If the zone
lives in another account, create a proxied `CNAME media -> example.com`
(or `AAAA 100::`) manually and use a zone route instead:
`{ pattern = "media.example.com/*", zone_name = "example.com" }`.

The hostname is **not** configured in Django: it is the Worker route. The
application only needs `MEDIA_CDN_URL` to use exactly that host.

Then in the application `.env`:

```dotenv
MEDIA_CDN_URL=https://media.example.com
MEDIA_CDN_SECRET=<same value as the Worker secret>
MEDIA_CDN_TTL=120
```

Restart the app. The CDN origin is added to the CSP and used for
`<link rel="preconnect">` automatically.

## Verify

```bash
# Django redirects to the Worker, not to the bucket (GET, not HEAD)
loc=$(curl -s -o /dev/null -D - "https://app.example.com/public_media/theme.css?x=$(date +%s)" | awk 'tolower($1)=="location:"{print $2}' | tr -d '\r')
echo "$loc"

# The Worker serves the bytes; the second GET is an edge hit
curl -s -o /dev/null -D - "$loc" | grep -i x-media-cache   # MISS
curl -s -o /dev/null -D - "$loc" | grep -i x-media-cache   # HIT
```

## Automated tests (no Cloudflare account)

```bash
node --test scripts/cloudflare/media-worker/media-worker.test.mjs
```

The tests stub the Cache API and `fetch` and cover: valid token, edge hit with a
new token, stale entry, expired token, token for another path, swapped storage
URL, missing object, range request, HEAD, upstream error.

## Local end-to-end (no Cloudflare account)

Three terminals. No R2 and no app needed: the Worker fetches a local fake
storage.

```bash
# 1. fake storage (serve an existing static image)
python -m http.server 9000 --directory core/static/core/images

# 2. Worker (local mode, reads the secret from .dev.vars)
cd scripts/cloudflare/media-worker
printf 'MEDIA_CDN_SECRET=devsecret\n' > .dev.vars
npx wrangler dev --local --port 8788

# 3. signed URL, then call it twice
cd ../../..
URL=$(uv run python - <<'PY'
import time
from urllib.parse import quote
from core.media_cdn import sign_media_path

path = "favicon.jpg"                      # key the Worker caches by
upstream = "http://127.0.0.1:9000/favicon.jpg"
exp = int(time.time()) + 600
sig = sign_media_path(path, exp, upstream, "devsecret")
print(f"http://localhost:8788/{path}?e={exp}&s={sig}&u={quote(upstream, safe='')}")
PY
)

# GET, not HEAD: HEAD responses are never cached.
curl -s -o /dev/null -D - "$URL" | grep -i x-media-cache   # MISS
curl -s -o /dev/null -D - "$URL" | grep -i x-media-cache   # HIT
```

If nothing is printed, the request failed before reaching the cache: run
`curl -sS -D - "$URL"` without the grep and check the status.

```bash
echo "URL=[$URL]"                                                  # empty = token command failed
curl -s -o /dev/null -w 'worker=%{http_code}\n' http://localhost:8788/          # 403 = Worker is up
curl -s -o /dev/null -w 'storage=%{http_code}\n' http://127.0.0.1:9000/favicon.jpg  # 200 = fake storage is up
cat scripts/cloudflare/media-worker/.dev.vars                      # same secret as above
```

A 403 means a bad/expired token or a different secret; a 404 means the fake
storage path is wrong; a 502 means the Worker could not fetch the storage URL
(check the `wrangler dev` console).

`HIT` on the second call is the edge cache: a second browser would get the same
bytes without the Worker fetching the storage again. Wrangler persists the
local cache in `.wrangler/state`, so a restart keeps it. To force a `MISS`,
delete that state or use another path:

```bash
rm -rf scripts/cloudflare/media-worker/.wrangler/state
```

`.wrangler/` and `.dev.vars` are gitignored.

To test the real app instead, run it with
`MEDIA_CDN_URL=http://localhost:8788 MEDIA_CDN_SECRET=devsecret` and the same
value in `.dev.vars`; every `/protected_media/` redirect then goes through the
local Worker. The storage must be remote (R2/S3): with the filesystem backend,
`default_storage.url()` is relative and the CDN is bypassed on purpose.

## Limits

- The edge cache has a 1 h TTL (`MEDIA_CDN_CACHE_TTL`) because an object can be
  overwritten under the same key (e.g. an avatar). Versioned thumbnails are
  immutable and could use a longer TTL.
- The Worker caches per Cloudflare data centre; a cold centre fetches from the
  store once.
- The storage URL appears in the request URL (percent-encoded) and is a bearer
  for its own expiry, exactly like today's redirect. The HMAC prevents swapping
  it.
- Keep the bucket private. Public access would bypass the token.
