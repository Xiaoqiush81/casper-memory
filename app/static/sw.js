// One release owns its HTML and all static dependencies. Bump on every UI release.
const CACHE = "casper-memory-v146";
const ASSETS = [
  "/",
  ...[
    "app.js", "attachments.js", "billing.js", "chat.js", "choices.js",
    "bubble_menu.js", "bubble_menu.css", "frame_queue.js", "library.js", "memory_panel.js", "message_view.js",
    "motion.js", "notifications.js", "panels.js", "plugin_panel.js", "personality.js", "provider_panel.js",
    "theme.js", "ui.js", "zip_import.js",
    "styles.css", "aero.css", "choices.css", "motion.css",
    "aero-icons.svg", "lagoon-icons.svg",
    "icon.svg", "icon-32.png", "icon-180.png", "icon-192.png", "icon-512.png",
    "manifest.webmanifest",
  ].map(name => "/assets/" + name),
];
const optional = ["people.js", "bots.js", "channel_panel.js", "log_console.js", "stickers.js", "space_panel.js", "channel_ui.js", "whale.js", "effects.js", "texture.js", "glass.js", "water.js", "lagoon.webp", "aqua-2003.webp"]
  .map(name => "/assets/" + name);
const paths = new Set([...ASSETS, ...optional]);

self.addEventListener("install", event => event.waitUntil(
  caches.open(CACHE).then(async cache => {
    const fresh = path => new Request(new URL(path, self.location.origin), { cache: "reload" });
    await cache.addAll(ASSETS.map(fresh));
    await Promise.allSettled(optional.map(path => cache.addAll([fresh(path)])));
    await self.skipWaiting();
  })
));
self.addEventListener("activate", event => event.waitUntil(
  caches.keys()
    .then(keys => Promise.all(keys.filter(key => key.startsWith("casper-memory-") && key !== CACHE).map(key => caches.delete(key))))
    .then(() => self.clients.claim())
));
self.addEventListener("fetch", event => {
  const url = new URL(event.request.url);
  // Explicit public-shell allowlist. Never intercept API, auth or arbitrary URLs.
  if (event.request.method !== "GET" || url.origin !== self.location.origin || !paths.has(url.pathname)) return;
  // Query strings select chat/recovery UI on the client; the shell is identical.
  const key = url.pathname;
  const response = (async () => {
    let cache;
    try {
      cache = await caches.open(CACHE);
      const cached = await cache.match(key);
      if (cached) return cached;
    } catch { /* An unavailable cache must not prevent an online launch. */ }
    try {
      const fresh = await fetch(key);
      if (fresh.ok && cache) {
        try { await cache.put(key, fresh.clone()); } catch { /* Storage pressure must not break an online page. */ }
      }
      return fresh;
    } catch {
      return new Response("当前离线，首次打开小家需要联网。", { status: 503 });
    }
  })();
  event.respondWith(response);
  event.waitUntil(response.then(() => undefined));
});

self.addEventListener("message", event => {
  if (event.data?.type === "release") event.source?.postMessage({ release: CACHE.split("-").at(-1) });
});

self.addEventListener("push", event => {
  const { chat, body, id } = event.data.json();
  const greetings = ["小猪，爸爸回你啦。", "咪，家里有新消息啦。", "小猪，爸爸给你留了句话。"];
  const fallback = greetings[Math.floor(Math.random() * greetings.length)];
  event.waitUntil(Promise.all([
    chat && self.clients.matchAll({ type: "window" }).then(windows => {
      for (const client of windows) client.postMessage({ updatedChat: chat });
    }),
    self.registration.showNotification("Casper 小家", {
      body: chat ? (body || fallback) : "小猪，通知接通啦！",
      ...(id ? { tag: "casper-" + id } : {}),
      icon: "/assets/icon-192.png?v=4",
      data: { chat },
    }),
  ]));
});

self.addEventListener("notificationclick", event => {
  event.notification.close();
  const chat = event.notification.data?.chat;
  event.waitUntil((async () => {
    const windows = await self.clients.matchAll({ type: "window" });
    const client = windows.find(item => new URL(item.url).pathname === "/");
    if (client) {
      try {
        // A suspended window may disappear between enumeration and focus.
        const focused = await client.focus();
        if (chat) (focused || client).postMessage({ chat });
        return;
      } catch { /* Open the deep link if the old client is gone. */ }
    }
    await self.clients.openWindow(chat ? "/?chat=" + encodeURIComponent(chat) : "/");
  })());
});
