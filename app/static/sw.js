const CACHE = "casper-memory-v27";
// CSS/JS URLs come from the page and are cached on successful fetch; do not
// maintain a second, easily stale copy of their version numbers here.
const ASSETS = ["/", "/assets/icon.svg", "/assets/manifest.webmanifest"];

self.addEventListener("install", (event) => event.waitUntil(
  caches.open(CACHE).then((cache) => cache.addAll(ASSETS)).then(() => self.skipWaiting())
));
self.addEventListener("activate", (event) => event.waitUntil(
  caches.keys()
    .then((keys) => Promise.all(keys.filter((key) => key !== CACHE).map((key) => caches.delete(key))))
    .then(() => self.clients.claim())
));
self.addEventListener("fetch", (event) => {
  const url = new URL(event.request.url);
  if (event.request.method !== "GET" || url.origin !== self.location.origin || url.pathname.startsWith("/api/")) return;
  event.respondWith(fetch(event.request).then((response) => {
    const copy = response.clone();
    if (response.ok) event.waitUntil(caches.open(CACHE).then((cache) => cache.put(event.request, copy)));
    return response;
  }).catch(async () => (await caches.match(event.request)) || new Response("当前离线，请连接后刷新。", { status: 503 })));
});
