/* WikiPin service worker: offline app shell, localized page cache and sync wakeups. */
const SHELL_CACHE = "wikipin-shell-v1";
const PAGES_CACHE = "wikipin-pages-v1";
const SHELL_ASSETS = [
  "/",
  "/static/style.css",
  "/static/i18n.js",
  "/static/category-typeahead.js",
  "/static/offline.js",
  "/static/photo-exif.js",
  "/static/app.js",
  "/static/manifest.webmanifest",
  "/static/icon.svg",
  "/static/icon-192.png",
  "/static/icon-512.png",
  "/static/icon-maskable-192.png",
  "/static/icon-maskable-512.png",
  "/static/apple-touch-icon.png"
];

self.addEventListener("install", (event) => {
  event.waitUntil((async () => {
    const cache = await caches.open(SHELL_CACHE);
    await Promise.all(SHELL_ASSETS.map(async (asset) => {
      try {
        const response = await fetch(new Request(asset, {
          credentials: "same-origin",
          cache: "reload"
        }));
        if (response && response.ok) {
          await cache.put(asset, response.clone());
        }
      } catch (_) {
        // A single unavailable asset must not block the worker install.
      }
    }));
    await self.skipWaiting();
  })());
});

self.addEventListener("activate", (event) => {
  event.waitUntil((async () => {
    const keys = await caches.keys();
    await Promise.all(
      keys
        .filter((key) => key !== SHELL_CACHE && key !== PAGES_CACHE)
        .map((key) => caches.delete(key))
    );
    await self.clients.claim();
  })());
});

async function handleNavigation(request) {
  try {
    const response = await fetch(request);
    if (response && response.ok && response.type === "basic") {
      const cache = await caches.open(PAGES_CACHE);
      cache.put(request, response.clone()).catch(() => {});
    }
    return response;
  } catch (_) {
    const pages = await caches.open(PAGES_CACHE);
    let cached = await pages.match(request);
    if (!cached) cached = await pages.match(request, { ignoreSearch: true });
    if (!cached) {
      const shell = await caches.open(SHELL_CACHE);
      cached = await shell.match(request, { ignoreSearch: true });
      if (!cached) cached = await shell.match("/");
    }
    if (cached) return cached;
    return new Response("Offline", {
      status: 503,
      headers: { "Content-Type": "text/plain; charset=utf-8" }
    });
  }
}

async function handleStatic(request) {
  const cached = await caches.match(request);
  if (cached) {
    fetch(request).then(async (response) => {
      if (response && response.ok) {
        const cache = await caches.open(SHELL_CACHE);
        await cache.put(request, response.clone());
      }
    }).catch(() => {});
    return cached;
  }
  try {
    const response = await fetch(request);
    if (response && response.ok) {
      const cache = await caches.open(SHELL_CACHE);
      cache.put(request, response.clone()).catch(() => {});
    }
    return response;
  } catch (_) {
    return new Response("", { status: 504, statusText: "Offline" });
  }
}

self.addEventListener("fetch", (event) => {
  const request = event.request;
  if (request.method !== "GET") return;
  const url = new URL(request.url);
  if (url.origin !== self.location.origin) return;
  if (
    url.pathname.startsWith("/api/") ||
    url.pathname === "/sw.js" ||
    url.pathname === "/login" ||
    url.pathname === "/logout" ||
    url.pathname === "/language"
  ) {
    return;
  }
  const acceptsHtml = (request.headers.get("accept") || "").includes("text/html");
  if (request.mode === "navigate" || acceptsHtml) {
    event.respondWith(handleNavigation(request));
    return;
  }
  if (url.pathname.startsWith("/static/")) {
    event.respondWith(handleStatic(request));
  }
});

self.addEventListener("message", (event) => {
  const data = event.data || {};
  if (data.type === "CACHE_PAGES" && event.source) {
    try {
      event.source.postMessage({ type: "CACHE_PAGES_READY" });
    } catch (_) {}
  } else if (data.type === "SKIP_WAITING") {
    self.skipWaiting();
  }
});

self.addEventListener("sync", (event) => {
  if (event.tag !== "wikipin-pending-uploads") return;
  event.waitUntil((async () => {
    const clients = await self.clients.matchAll({ type: "window", includeUncontrolled: true });
    clients.forEach((client) => {
      try {
        client.postMessage({ type: "WIKIPIN_SYNC" });
      } catch (_) {}
    });
  })());
});
