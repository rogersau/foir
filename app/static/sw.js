/* Minimal FOIR service worker enabling Home Screen PWA install while keeping API & auth live. */
const CACHE = "foir-shell-v28";
const SHELL = [
  "/static/styles.css?v=22",
  "/static/app.js?v=22",
  "/static/favicon.png?v=2",
  "/static/logo-mark.png?v=2",
  "/static/manifest.json",
];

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
    url.pathname.startsWith("/api/") ||
    url.pathname === "/pair" ||
    url.pathname === "/"
  ) {
    return;
  }
  event.respondWith(
    fetch(event.request).catch(() => caches.match(event.request))
  );
});
