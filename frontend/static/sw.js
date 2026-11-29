// Purpose: Cache the app shell and visited pages for basic offline viewing.
// Depends on: the browser Cache and Service Worker APIs.
// Served by: backend/main.py at /sw.js with a root scope.

const CACHE_NAME = "fwm-v22";
const STATIC_FILES = [
  "/static/manifest.json",
  "/static/icon.svg",
  "/static/css/style.css",
  "/static/bootstrap/css/bootstrap.min.css",
  "/static/bootstrap/js/bootstrap.bundle.min.js",
  "/static/bootstrap-icons/bootstrap-icons.min.css",
  "/static/bootstrap-icons/fonts/bootstrap-icons.woff2",
  "/static/htmx/htmx.min.js",
  "/static/chart.js/chart.umd.min.js",
  "/static/js/app.js",
];

// Pre-cache the sign-in shell and local browser assets during installation.
self.addEventListener("install", (event) => {
  event.waitUntil(
    caches.open(CACHE_NAME).then((cache) => cache.addAll(STATIC_FILES)),
  );
  self.skipWaiting();
});

// Remove earlier app-shell caches when a new worker takes control.
self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys().then((names) =>
      Promise.all(names.filter((name) => name !== CACHE_NAME).map((name) => caches.delete(name))),
    ),
  );
  self.clients.claim();
});

// Cache only public sign-in pages; authenticated pages may contain private account data.
self.addEventListener("fetch", (event) => {
  if (event.request.method !== "GET") {
    return;
  }
  const requestUrl = new URL(event.request.url);
  if (requestUrl.origin !== self.location.origin) {
    return;
  }
  if (requestUrl.pathname.startsWith("/static/")) {
    event.respondWith(caches.match(event.request).then((cached) => cached || fetch(event.request)));
    return;
  }
  if (event.request.mode === "navigate") {
    event.respondWith(
      fetch(event.request)
        .then((response) => {
          const isPublicPage = requestUrl.pathname === "/login" || requestUrl.pathname === "/signup";
          if (response.ok && isPublicPage) {
            const copy = response.clone();
            caches.open(CACHE_NAME).then((cache) => cache.put(event.request, copy));
          }
          return response;
        })
        .catch(async () => (await caches.match(event.request)) || caches.match("/login")),
    );
  }
});
