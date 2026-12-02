const CACHE = "ruju-app-gh-v5-payments-mode";
const PRECACHE = ["./", "./index.html", "./app.css", "./app.js", "./plans.json", "./manifest.json", "./icon.svg"];

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches.open(CACHE).then((cache) => cache.addAll(PRECACHE)).then(() => self.skipWaiting())
  );
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys().then((keys) =>
      Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k)))
    ).then(() => self.clients.claim())
  );
});

self.addEventListener("fetch", (event) => {
  const { request } = event;
  if (request.method !== "GET") return;
  const url = new URL(request.url);
  // Never cache API (Render)
  if (url.hostname.includes("onrender.com") || url.pathname.includes("/api/")) {
    event.respondWith(fetch(request));
    return;
  }
  // Network-first for app shell + JSON catalogs so Admin publishes show up quickly.
  const networkFirst =
    url.pathname.endsWith("/app.js") ||
    url.pathname.endsWith("/app.css") ||
    url.pathname.endsWith("/plans.json") ||
    url.pathname.endsWith("/index.html") ||
    url.pathname.endsWith("/app/") ||
    url.pathname.endsWith("/app");
  if (networkFirst) {
    event.respondWith(
      fetch(request)
        .then((res) => {
          if (res.ok) {
            const copy = res.clone();
            caches.open(CACHE).then((c) => c.put(request, copy));
          }
          return res;
        })
        .catch(() => caches.match(request))
    );
    return;
  }
  event.respondWith(
    caches.match(request).then((cached) =>
      cached ||
      fetch(request).then((res) => {
        if (res.ok && url.origin === self.location.origin) {
          const copy = res.clone();
          caches.open(CACHE).then((c) => c.put(request, copy));
        }
        return res;
      }).catch(() => cached)
    )
  );
});
