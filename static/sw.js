const CACHE_NAME = "stow-shell-v6";
const STATIC_SHELL = [
  "/",
  "/install",
  "/static/theme.js",
  "/static/style.css",
  "/static/app.js",
  "/static/qr.js",
  "/static/stow_icon.svg",
  "/static/stow_icon_light.svg",
  "/static/salcom_mark.svg",
  "/static/salcom_mark_dark.svg",
  "/static/manifest.webmanifest",
  "/static/pwa-192x192.png",
  "/static/pwa-512x512.png",
  "/static/apple-touch-icon.png"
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
          JSON.stringify({ detail: "You are offline. Save a local draft and sync when internet returns." }),
          { status: 503, headers: { "Content-Type": "application/json" } }
        )
      )
    );
    return;
  }

  if (event.request.method !== "GET") {
    return;
  }

  // Cache-first with network fallback for static assets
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
    return;
  }

  // Network-first with cache fallback for HTML shell routes so installed PWA opens offline
  if (event.request.mode === "navigate" || (event.request.headers.get("accept") || "").includes("text/html")) {
    event.respondWith(
      fetch(event.request)
        .then((resp) => {
          if (resp.ok) {
            const copy = resp.clone();
            caches.open(CACHE_NAME).then((cache) => cache.put(event.request, copy));
          }
          return resp;
        })
        .catch(() => caches.match(event.request).then((cached) => cached || caches.match("/")))
    );
  }
});
