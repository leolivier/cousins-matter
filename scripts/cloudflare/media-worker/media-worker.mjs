// Cloudflare Worker in front of the media store (R2, S3, any S3-compatible).
//
// Django redirects media here with a short-lived HMAC token:
//   https://media.example.com/<path>?e=<epoch>&s=<hmac>&u=<storage URL>
// The HMAC is sha256("<path>:<epoch>:<storage URL>"), so the storage URL cannot
// be swapped. The Worker verifies the token, fetches the storage URL (the
// backend's own presigned URL) and caches the bytes by path -- the token and
// the storage URL are not part of the key -- so every browser and every user
// share one edge copy. The path carries the tenant slug; Django only signs it
// after the tenant check.

const encoder = new TextEncoder();
const DEFAULT_CACHE_TTL = 3600;
const FORWARDED_HEADERS = [
  'content-type',
  'content-length',
  'content-range',
  'accept-ranges',
  'etag',
  'last-modified',
  'content-disposition',
  'content-encoding',
];

async function hmacHex(secret, message) {
  const key = await crypto.subtle.importKey(
    'raw',
    encoder.encode(secret),
    { name: 'HMAC', hash: 'SHA-256' },
    false,
    ['sign'],
  );
  const signature = await crypto.subtle.sign('HMAC', key, encoder.encode(message));
  return [...new Uint8Array(signature)].map((byte) => byte.toString(16).padStart(2, '0')).join('');
}

function equalHex(a, b) {
  if (a.length !== b.length) return false;
  let diff = 0;
  for (let i = 0; i < a.length; i += 1) diff |= a.charCodeAt(i) ^ b.charCodeAt(i);
  return diff === 0;
}

function upstreamHeaders(response) {
  const headers = new Headers();
  for (const name of FORWARDED_HEADERS) {
    const value = response.headers.get(name);
    if (value) headers.set(name, value);
  }
  headers.set('cache-control', 'private, max-age=3600');
  return headers;
}

export default {
  async fetch(request, env, ctx) {
    if (!env.MEDIA_CDN_SECRET) {
      return new Response('Worker not configured', { status: 500 });
    }
    if (request.method !== 'GET' && request.method !== 'HEAD') {
      return new Response('Method Not Allowed', { status: 405 });
    }

    const url = new URL(request.url);
    let path;
    try {
      path = decodeURIComponent(url.pathname.replace(/^\/+/, ''));
    } catch {
      return new Response('Bad Request', { status: 400 });
    }

    const expiry = Number(url.searchParams.get('e'));
    const signature = url.searchParams.get('s') || '';
    const upstream = url.searchParams.get('u') || '';
    if (!path || !upstream || !Number.isFinite(expiry) || expiry < Math.floor(Date.now() / 1000)) {
      return new Response('Forbidden', { status: 403 });
    }
    const expected = await hmacHex(env.MEDIA_CDN_SECRET, `${path}:${expiry}:${upstream}`);
    if (!equalHex(signature, expected)) {
      return new Response('Forbidden', { status: 403 });
    }

    const cache = caches.default;
    const cacheKey = new Request(`${url.origin}/${path}`, { method: 'GET' });
    const range = request.headers.get('Range');
    const cacheTtl = Number(env.MEDIA_CDN_CACHE_TTL || DEFAULT_CACHE_TTL) * 1000;

    if (!range) {
      const cached = await cache.match(cacheKey);
      if (cached) {
        const cachedAt = Date.parse(cached.headers.get('x-media-cached-at') || '');
        if (Number.isFinite(cachedAt) && Date.now() - cachedAt < cacheTtl) {
          const headers = new Headers(cached.headers);
          headers.set('cache-control', 'private, max-age=3600');
          headers.set('x-media-cache', 'HIT');
          return new Response(request.method === 'HEAD' ? null : cached.body, {
            status: cached.status,
            headers,
          });
        }
      }
    }

    const fetchHeaders = new Headers();
    if (range) fetchHeaders.set('Range', range);
    const upstreamResponse = await fetch(upstream, {
      method: request.method === 'HEAD' ? 'HEAD' : 'GET',
      headers: fetchHeaders,
    });
    if (!upstreamResponse.ok) {
      return new Response('Upstream error', { status: upstreamResponse.status === 404 ? 404 : 502 });
    }

    const headers = upstreamHeaders(upstreamResponse);
    if (range) {
      headers.set('x-media-cache', 'BYPASS');
      return new Response(request.method === 'HEAD' ? null : upstreamResponse.body, {
        status: upstreamResponse.status,
        headers,
      });
    }

    headers.set('x-media-cached-at', new Date().toISOString());
    headers.set('x-media-cache', 'MISS');
    const response = new Response(request.method === 'HEAD' ? null : upstreamResponse.body, { headers });
    if (request.method === 'GET') {
      // The Cache API silently drops a `private` response: store a public
      // clone for the edge and keep the client response private. Every hit is
      // re-checked against the HMAC before it is served.
      const cacheable = response.clone();
      cacheable.headers.set('cache-control', 'public, max-age=3600');
      ctx.waitUntil(cache.put(cacheKey, cacheable));
    }
    return response;
  },
};
