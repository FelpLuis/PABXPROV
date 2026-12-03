// Service worker mínimo: torna o webphone instalável como app. Não guarda cache (sempre a versão do servidor).
self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", (e) => e.waitUntil(self.clients.claim()));
self.addEventListener("fetch", () => {});
