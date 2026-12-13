/* Minimal FOIR service worker enabling Home Screen PWA install while keeping API & auth live.
 *
 * - Shell icons/manifest are precached for offline install.
 * - Vite's content-hashed bundles under /static/dist/assets/ are cached at
 *   runtime with a cache-first strategy (safe: their filenames change on every
 *   build), so the app keeps working offline without serving stale JS.
 * - API, pairing, admin, and the HTML entry points always hit the network.
 */
const CACHE = "foir-shell-v29";
const SHELL = [
  "/static/favicon.png?v=2",
  "/static/logo-mark.png?v=2",
  "/static/icon-192.png",
  "/manifest.json",
];
const HASHED_ASSET_PREFIX = "/static/dist/assets/";

self.addEventListener("install", (event) => {
  event.waitUntil(caches.open(CACHE).then((c) => c.addAll(SHELL)).then(() => self.skipWaiting()));
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches
      .keys()
      .then((keys) => Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k))))
      .then(() => self.clients.claim())
  );
});

self.addEventListener("fetch", (event) => {
  const url = new URL(event.request.url);
  if (
    event.request.method !== "GET" ||
    url.origin !== self.location.origin ||
    url.pathname.startsWith("/api/") ||
    url.pathname === "/pair" ||
    url.pathname === "/admin" ||
    url.pathname === "/"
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
