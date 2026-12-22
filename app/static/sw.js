/* FOIR service worker enabling Home Screen PWA install & offline EPUB reading
 * while keeping live API mutations and authentication fresh.
 *
 * - Shell icons/manifest are precached for offline install.
 * - Vite's content-hashed bundles under /static/dist/assets/ are cached at
 *   runtime with a cache-first strategy (safe: their filenames change on every
 *   build), so the app shell keeps loading cleanly while offline.
 * - The root reader shell (`/`) and sanitized EPUB reader packages
 *   (`/api/books/<id>/reader/package`) use network-first with cache fallback so
 *   opened books remain readable even when completely offline (alongside the
 *   IndexedDB reader store).
 * - Other API routes, pairing, and admin always hit the network.
 */
const CACHE = "foir-shell-v29";
const READER_CACHE = "foir-reader-offline-v1";
const SHELL = [
  "/static/favicon.png?v=2",
  "/static/logo-mark.png?v=2",
  "/static/icon-192.png",
  "/manifest.json",
];
const HASHED_ASSET_PREFIX = "/static/dist/assets/";
const READER_PACKAGE_RE = /^\/api\/books\/\d+\/reader\/package$/;

self.addEventListener("install", (event) => {
  event.waitUntil(caches.open(CACHE).then((c) => c.addAll(SHELL)).then(() => self.skipWaiting()));
});

self.addEventListener("activate", (event) => {
  const keep = new Set([CACHE, READER_CACHE]);
  event.waitUntil(
    caches
      .keys()
      .then((keys) => Promise.all(keys.filter((k) => !keep.has(k)).map((k) => caches.delete(k))))
      .then(() => self.clients.claim())
  );
});

self.addEventListener("fetch", (event) => {
  const url = new URL(event.request.url);
  if (event.request.method !== "GET" || url.origin !== self.location.origin) {
    return;
  }

  /* Network-first with offline fallback for the reader app shell (`/`) and
     sanitized EPUB reader packages so downloaded books stay readable offline. */
  if (url.pathname === "/" || READER_PACKAGE_RE.test(url.pathname)) {
    event.respondWith(
      caches.open(READER_CACHE).then(async (cache) => {
        try {
          const response = await fetch(event.request);
          if (response.ok) {
            await cache.put(event.request, response.clone());
          }
          return response;
        } catch {
          const cached = await cache.match(event.request);
          if (cached) return cached;
          throw new Error("Offline and no cached reader payload available.");
        }
      })
    );
    return;
  }

  if (
    url.pathname.startsWith("/api/") ||
    url.pathname === "/pair" ||
    url.pathname === "/admin"
  ) {
    return;
  }

  /* Hashed build output is immutable: serve the cached copy, fetch and store
     on the first request, and fall back to network only when it is missing. */
  if (url.pathname.startsWith(HASHED_ASSET_PREFIX)) {
    event.respondWith(
      caches.open(CACHE).then(async (cache) => {
        const cached = await cache.match(event.request);
        if (cached) return cached;
        const response = await fetch(event.request);
        if (response.ok) await cache.put(event.request, response.clone());
        return response;
      })
    );
    return;
  }

  event.respondWith(fetch(event.request).catch(() => caches.match(event.request)));
});
