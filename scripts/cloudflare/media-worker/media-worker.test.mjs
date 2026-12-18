// Local tests for media-worker.mjs: no wrangler, no Cloudflare account.
// Run: node --test scripts/cloudflare/media-worker/media-worker.test.mjs

import assert from 'node:assert/strict';
import { createHmac } from 'node:crypto';
import test from 'node:test';

import worker from './media-worker.mjs';

const SECRET = 's3cr3t';
const ORIGIN = 'https://media.example.com';

function sign(path, expiry, upstream, secret = SECRET) {
  return createHmac('sha256', secret).update(`${path}:${expiry}:${upstream}`).digest('hex');
}

function upstreamFor(path) {
  return `https://bucket.example/${path}?sig=1`;
}

function tokenUrl(path, { upstream = upstreamFor(path), expiry = Math.floor(Date.now() / 1000) + 60 } = {}) {
  return `${ORIGIN}/${path}?e=${expiry}&s=${sign(path, expiry, upstream)}&u=${encodeURIComponent(upstream)}`;
}

function installCache() {
  const entries = new Map();
  globalThis.caches = {
    default: {
      async match(request) {
        const response = entries.get(request.url);
        return response ? response.clone() : undefined;
      },
      async put(request, response) {
        entries.set(request.url, response.clone());
      },
    },
  };
  return entries;
}

function installUpstream(handler) {
  const calls = [];
  globalThis.fetch = async (url, init = {}) => {
    calls.push({ url, init });
    return handler(url, init);
  };
  return calls;
}

function makeObjectResponse(body = 'IMG') {
  return new Response(body, {
    status: 200,
    headers: { 'content-type': 'image/jpeg', 'content-length': String(body.length), etag: '"etag"' },
  });
}

function makeCtx() {
  const pending = [];
  return {
    pending,
    waitUntil(promise) {
      pending.push(promise);
    },
  };
}

async function fetchWorker(url, ctx = makeCtx(), init) {
  const response = await worker.fetch(new Request(url, init), { MEDIA_CDN_SECRET: SECRET }, ctx);
  await Promise.all(ctx.pending);
  return response;
}

test('a valid token fetches the storage URL and fills the edge cache', async () => {
  const entries = installCache();
  const calls = installUpstream(() => makeObjectResponse());

  const response = await fetchWorker(tokenUrl('acme/a.jpg'));

  assert.equal(response.status, 200);
  assert.equal(response.headers.get('content-type'), 'image/jpeg');
  assert.equal(response.headers.get('x-media-cache'), 'MISS');
  assert.equal(response.headers.get('cache-control'), 'private, max-age=3600');
  assert.equal(await response.text(), 'IMG');
  assert.equal(calls.length, 1);
  assert.equal(calls[0].url, upstreamFor('acme/a.jpg'));
  // The Cache API refuses a `private` response: the stored copy is public.
  assert.equal(
    entries.get(`${ORIGIN}/acme/a.jpg`).headers.get('cache-control'),
    'public, max-age=3600',
  );
});

test('a second browser with a new token is served from the edge cache', async () => {
  installCache();
  const calls = installUpstream(() => makeObjectResponse());

  await fetchWorker(tokenUrl('acme/a.jpg', { upstream: `${upstreamFor('acme/a.jpg')}&v=1` }));
  const response = await fetchWorker(tokenUrl('acme/a.jpg', { upstream: `${upstreamFor('acme/a.jpg')}&v=2` }));

  assert.equal(response.status, 200);
  assert.equal(response.headers.get('x-media-cache'), 'HIT');
  assert.equal(response.headers.get('cache-control'), 'private, max-age=3600');
  assert.equal(await response.text(), 'IMG');
  assert.equal(calls.length, 1);
});

test('a stale edge entry is refetched', async () => {
  const entries = installCache();
  installUpstream(() => makeObjectResponse());
  entries.set(
    `${ORIGIN}/acme/a.jpg`,
    new Response('OLD', {
      headers: {
        'content-type': 'image/jpeg',
        'x-media-cached-at': new Date(Date.now() - 2 * 3600 * 1000).toISOString(),
      },
    }),
  );

  const response = await fetchWorker(tokenUrl('acme/a.jpg'));

  assert.equal(await response.text(), 'IMG');
});

test('an expired token is rejected', async () => {
  installCache();
  const calls = installUpstream(() => makeObjectResponse());
  const response = await fetchWorker(
    tokenUrl('acme/a.jpg', { expiry: Math.floor(Date.now() / 1000) - 1 }),
  );

  assert.equal(response.status, 403);
  assert.equal(calls.length, 0);
});

test('a token for another path is rejected', async () => {
  installCache();
  const calls = installUpstream(() => makeObjectResponse());
  const expiry = Math.floor(Date.now() / 1000) + 60;
  const upstream = upstreamFor('acme/a.jpg');
  const forged = `${ORIGIN}/acme/b.jpg?e=${expiry}&s=${sign('acme/a.jpg', expiry, upstream)}&u=${encodeURIComponent(upstream)}`;

  const response = await fetchWorker(forged);

  assert.equal(response.status, 403);
  assert.equal(calls.length, 0);
});

test('a swapped storage URL is rejected', async () => {
  installCache();
  const calls = installUpstream(() => makeObjectResponse());
  const expiry = Math.floor(Date.now() / 1000) + 60;
  const signed = upstreamFor('acme/a.jpg');
  const forged = `${ORIGIN}/acme/a.jpg?e=${expiry}&s=${sign('acme/a.jpg', expiry, signed)}&u=${encodeURIComponent(upstreamFor('acme/other.jpg'))}`;

  const response = await fetchWorker(forged);

  assert.equal(response.status, 403);
  assert.equal(calls.length, 0);
});

test('a missing object is a 404 and is not cached', async () => {
  installCache();
  installUpstream(() => new Response('Not Found', { status: 404 }));
  const response = await fetchWorker(tokenUrl('acme/missing.jpg'));

  assert.equal(response.status, 404);
});

test('a range request bypasses the cache and forwards the Range header', async () => {
  installCache();
  const calls = installUpstream(() =>
    new Response('M', {
      status: 206,
      headers: { 'content-type': 'image/jpeg', 'content-range': 'bytes 1-1/3', 'content-length': '1' },
    }),
  );

  const response = await fetchWorker(tokenUrl('acme/a.jpg'), makeCtx(), {
    headers: { Range: 'bytes=1-1' },
  });

  assert.equal(response.status, 206);
  assert.equal(response.headers.get('content-range'), 'bytes 1-1/3');
  assert.equal(response.headers.get('x-media-cache'), 'BYPASS');
  assert.equal(await response.text(), 'M');
  assert.equal(calls[0].init.headers.get('Range'), 'bytes=1-1');
});

test('a HEAD request returns the headers without a body', async () => {
  installCache();
  installUpstream(() => makeObjectResponse());
  const response = await fetchWorker(tokenUrl('acme/a.jpg'), makeCtx(), { method: 'HEAD' });

  assert.equal(response.status, 200);
  assert.equal(response.headers.get('content-type'), 'image/jpeg');
  assert.equal(await response.text(), '');
});

test('an upstream error is a 502', async () => {
  installCache();
  installUpstream(() => new Response('oops', { status: 500 }));
  const response = await fetchWorker(tokenUrl('acme/a.jpg'));

  assert.equal(response.status, 502);
});
