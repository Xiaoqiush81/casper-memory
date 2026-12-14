const CACHE = "casper-memory-v58";
// CSS/JS URLs come from the page and are cached on successful fetch; do not
// maintain a second, easily stale copy of their version numbers here.
const ASSETS = ["/", "/assets/icon.svg?v=4", "/assets/icon-180.png?v=4", "/assets/manifest.webmanifest?v=4"];

self.addEventListener("install", (event) => event.waitUntil(
  caches.open(CACHE).then((cache) => cache.addAll(ASSETS)).then(() => self.skipWaiting())
));
self.addEventListener("activate", (event) => event.waitUntil(
  caches.keys()
    .then((keys) => Promise.all(keys.filter((key) => key.startsWith("casper-memory-") && key !== CACHE).map((key) => caches.delete(key))))
    .then(() => self.clients.claim())
));
self.addEventListener("fetch", (event) => {
  const url = new URL(event.request.url);
  if (event.request.method !== "GET" || url.origin !== self.location.origin || url.pathname.startsWith("/api/")) return;
  event.respondWith(fetch(event.request).then((response) => {
    const copy = response.clone();
    if (response.ok && !url.searchParams.has("chat")) event.waitUntil(caches.open(CACHE).then((cache) => cache.put(event.request, copy)));
    return response;
  }).catch(async () => (await caches.match(event.request)) || new Response("当前离线，请连接后刷新。", { status: 503 })));
});

self.addEventListener("push", event => {
  const { chat } = event.data.json();
  event.waitUntil(Promise.all([
    chat && self.clients.matchAll({ type: "window" }).then(windows => {
      for (const client of windows) client.postMessage({ updatedChat: chat });
    }),
    self.registration.showNotification("Casper 小家", {
      body: chat ? "爸爸回消息啦，点这里查看。" : "小猪，通知接通啦！",
      icon: "/assets/icon-192.png?v=4",
      data: { chat },
    }),
  ]));
});

self.addEventListener("notificationclick", event => {
  event.notification.close();
  const { chat } = event.notification.data;
  event.waitUntil((async () => {
    const windows = await self.clients.matchAll({ type: "window" });
    const client = windows.find(item => new URL(item.url).pathname === "/");
    if (client) {
      await client.focus();
      if (chat) client.postMessage({ chat });
    } else {
      await self.clients.openWindow(chat ? "/?chat=" + encodeURIComponent(chat) : "/");
    }
  })());
});
