const CACHE_NAME = "stow-shell-v1";
const STATIC_SHELL = [
  "/",
  "/static/style.css",
  "/static/app.js",
  "/static/stow_icon.svg",
  "/static/manifest.webmanifest"
];

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches.open(CACHE_NAME).then((cache) => cache.addAll(STATIC_SHELL)).then(() => self.skipWaiting())
  );
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys().then((keys) =>
      Promise.all(keys.filter((k) => k !== CACHE_NAME).map((k) => caches.delete(k)))
    ).then(() => self.clients.claim())
  );
});

self.addEventListener("fetch", (event) => {
  const url = new URL(event.request.url);
  if (url.origin !== self.location.origin) {
    return;
  }
  // Transactional API operations strictly require live internet connectivity.
  if (url.pathname.startsWith("/api/") || url.pathname === "/health") {
    event.respondWith(
      fetch(event.request).catch(() =>
        new Response(
          JSON.stringify({ detail: "Internet connection is required for this operation." }),
          { status: 503, headers: { "Content-Type": "application/json" } }
        )
      )
    );
    return;
  }
  if (event.request.method !== "GET") {
    return;
  }
  // Network-first for HTML pages, cache-first with network fallback for static assets.
  if (url.pathname.startsWith("/static/")) {
    event.respondWith(
      caches.match(event.request).then((cached) =>
        cached || fetch(event.request).then((resp) => {
          if (resp.ok) {
            const copy = resp.clone();
            caches.open(CACHE_NAME).then((cache) => cache.put(event.request, copy));
          }
          return resp;
        })
      )
    );
  }
});
