/* Busca de Imoveis PWA - casca offline; API NUNCA usa cache (resultado
   velho de filtro anterior nao pode vazar para o proximo filtro) */
const CACHE = "busca-imoveis-v20";
const SHELL = ["/", "/manifest.webmanifest", "/static/icons/icon-192.png",
               "/static/icons/icon-512.png", "/static/icons/maskable-512.png"];

self.addEventListener("install", (e) => {
  e.waitUntil(caches.open(CACHE).then((c) => c.addAll(SHELL)).then(() => self.skipWaiting()));
});

self.addEventListener("activate", (e) => {
  e.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k))))
      .then(() => self.clients.claim())
  );
});

self.addEventListener("fetch", (e) => {
  const url = new URL(e.request.url);
  if (e.request.method !== "GET") return; // mutacoes sempre rede
  if (url.origin !== self.location.origin) return; // imagens/CDN: rede direta,
  // sem passar pelo SW (fetch do SW troca o Referer e CDN de foto bloqueia)
  if (url.pathname.startsWith("/api/")) {
    // API: sempre rede, sem cache de leitura nem gravacao
    e.respondWith(fetch(e.request, { cache: "no-store" }));
    return;
  }
  e.respondWith(
    (async () => {
      try {
        // sem cache HTTP: online sempre busca a versao atual do servidor
        const resp = await fetch(e.request, { cache: "no-store" });
        if (resp.ok && e.request.method === "GET" &&
            (e.request.mode === "navigate" || url.pathname.startsWith("/static/"))) {
          const copia = resp.clone();
          caches.open(CACHE).then((c) => c.put(e.request, copia));
        }
        return resp;
      } catch (err) {
        const cached = await caches.match(e.request);
        if (cached) return cached;
        if (e.request.mode === "navigate") {
          const shell = await caches.match("/");
          if (shell) return shell;
        }
        throw err;
      }
    })()
  );
});
