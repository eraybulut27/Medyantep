const VERSION = "medyantep-2.1";
const SHELL_CACHE = VERSION + "-shell";
const DATA_CACHE = VERSION + "-data";
const SHELL_URLS = ["./", "./index.html", "./haber.html", "./kurumsal.html"];

self.addEventListener("install", event => {
  event.waitUntil(
    caches.open(SHELL_CACHE)
      .then(cache => cache.addAll(SHELL_URLS))
      .catch(error => console.warn("Medyantep shell cache:", error))
      .then(() => self.skipWaiting())
  );
});

self.addEventListener("activate", event => {
  event.waitUntil(
    caches.keys().then(keys => Promise.all(
      keys.filter(key => key.startsWith("medyantep-") &&
        key !== SHELL_CACHE && key !== DATA_CACHE)
        .map(key => caches.delete(key))
    )).then(() => self.clients.claim())
  );
});

async function networkFirstWithCache(request, cache, cacheKey, cached, waitMs) {
  const network = fetch(request).then(response => {
    if (response && response.ok) cache.put(cacheKey, response.clone());
    return response;
  }).catch(() => cached || Response.error());

  if (!cached) return network;
  return Promise.race([
    network,
    new Promise(resolve => setTimeout(() => resolve(cached), waitMs))
  ]);
}

self.addEventListener("fetch", event => {
  const request = event.request;
  if (request.method !== "GET") return;
  const url = new URL(request.url);
  if (url.origin !== self.location.origin) return;

  if (url.pathname.includes("/data/") && url.pathname.endsWith(".json")) {
    event.respondWith((async () => {
      const cache = await caches.open(DATA_CACHE);
      const cacheKey = new Request(url.origin + url.pathname);
      const cached = await cache.match(cacheKey);
      return networkFirstWithCache(request, cache, cacheKey, cached, 1500);
    })());
    return;
  }

  if (request.mode === "navigate") {
    event.respondWith((async () => {
      const cache = await caches.open(SHELL_CACHE);
      const cacheKey = new Request(url.origin + url.pathname);
      const cached = await cache.match(cacheKey) || await cache.match("./index.html");
      return networkFirstWithCache(request, cache, cacheKey, cached, 1800);
    })());
    return;
  }

  if (url.pathname.endsWith(".css") || url.pathname.endsWith(".js") ||
      url.pathname.startsWith("/assets/")) {
    event.respondWith((async () => {
      const cache = await caches.open(SHELL_CACHE);
      const cached = await cache.match(request);
      if (cached) {
        fetch(request).then(response => {
          if (response.ok) cache.put(request, response.clone());
        }).catch(() => {});
        return cached;
      }
      const response = await fetch(request);
      if (response.ok) cache.put(request, response.clone());
      return response;
    })());
  }
});
