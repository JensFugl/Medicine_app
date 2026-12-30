"use strict";
// Newest version when online, the saved copy when offline or on a very slow connection.
const CACHE = "medicinpris-1";
const FILES = ["./", "style.css", "browser.js", "app.js", "plus.html", "waitlist.html", "manifest.json", "icon-192.png", "data.json"];

self.addEventListener("install", (event) => {
  event.waitUntil(caches.open(CACHE).then((c) => c.addAll(FILES)).then(() => self.skipWaiting()));
});
self.addEventListener("activate", (event) => event.waitUntil(self.clients.claim()));
self.addEventListener("fetch", (event) => {
  if (event.request.method !== "GET" || !event.request.url.startsWith(self.registration.scope)
    || event.request.url.endsWith(".ics")) return;
  const fresh = fetch(event.request).then(async (response) => {
    if (response.ok) await (await caches.open(CACHE)).put(event.request, response.clone());
    return response;
  });
  event.waitUntil(fresh.catch(() => {}));
  const slow = new Promise((done) => { setTimeout(done, 5000); });
  event.respondWith(Promise.race([fresh, slow]).catch(() => null).then(async (response) =>
    response || (await caches.match(event.request, { ignoreSearch: true })) || fresh));
});
