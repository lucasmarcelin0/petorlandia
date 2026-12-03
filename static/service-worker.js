// Bump the cache name to force old caches to be cleared after updates
const CACHE_NAME = 'petorlandia-cache-v11';
// Casa a casa (combate à dengue): a tela de campo precisa abrir sem internet. A própria página guarda aqui a
// sua casca e os arquivos de que precisa (static/js/casa_a_casa.js); os dados ficam no segundo cache.
const CASA_A_CASA = '/sfa/entomologia/casa-a-casa';
const LIMPEZA_COMUNICAR = '/limpeza-urbana/comunicar';
const CACHE_LIMPEZA = 'petorlandia-limpeza-offline-v1';
const CACHES_CASA_A_CASA = ['petorlandia-casa-a-casa-v1', 'petorlandia-casa-a-casa-dados-v1'];
// Pages like the home page change based on login state, so we avoid
// pre-caching them. Only static assets are cached up-front.
const urlsToCache = [
  '/static/pastorgato-96.png'
  ,'/static/pastorgato-192.png'
  ,'/static/logo_pet-320.png'
  ,'/static/offline.js'
  ,'/static/bootstrap.min.css'
  ,'/static/bootstrap.bundle.min.js'
  ,'/static/offline.html'
];

// Install the service worker and take control immediately
self.addEventListener('install', event => {
  self.skipWaiting();
  event.waitUntil(
    caches.open(CACHE_NAME).then(cache => cache.addAll(urlsToCache))
  );
});

// Remove outdated caches when activating the new service worker
self.addEventListener('activate', event => {
  event.waitUntil(
    caches.keys().then(keys =>
      Promise.all(keys.filter(k => k !== CACHE_NAME && !CACHES_CASA_A_CASA.includes(k) && k !== CACHE_LIMPEZA).map(k => caches.delete(k)))
    )
  );
  self.clients.claim();
});

self.addEventListener('fetch', event => {
  // Nunca intercepte mutações ou envios de formulário. Além de não serem
  // cacheáveis, um POST local pode responder com redirect para outro domínio
  // (por exemplo, o checkout do Mercado Pago). Se o worker fizer esse fetch,
  // o redirect passa a obedecer ao connect-src do próprio worker e a
  // navegação externa é bloqueada. Deixe o navegador conduzir esses requests.
  if (event.request.method !== 'GET') {
    return;
  }

  // Requisições cross-origin (CDNs, S3, Google Fonts) — não interceptar.
  // O fetch() dentro do service worker é limitado pelo CSP do próprio worker
  // (connect-src 'self'), o que bloquearia esses recursos; deixamos o
  // navegador tratá-las diretamente, sob o CSP da página.
  if (new URL(event.request.url).origin !== self.location.origin) {
    return;
  }

  // AJAX requests (listing panels, autocomplete, etc.) — vai direto à rede,
  // sem tocar no cache. Evita retornar HTML cacheado no lugar de JSON.
  const isAjax = event.request.headers.get('X-Requested-With') === 'XMLHttpRequest'
    || event.request.headers.get('Accept') === 'application/json';
  if (isAjax) {
    event.respondWith(fetch(event.request));
    return;
  }

  // Requisições de navegação (visitar uma página) — rede primeiro, sem
  // cachear a resposta (páginas são dinâmicas e dependem de autenticação).
  if (event.request.mode === 'navigate' && new URL(event.request.url).pathname === CASA_A_CASA) {
    // Com rede, a página vem do servidor e a cópia guardada é renovada; sem rede, abre a cópia.
    // Servidor com erro (500/503, Heroku reiniciando) ou sinal que trava (nada chega em 8 s): abre a cópia
    // guardada, para o agente continuar trabalhando em vez de ficar na página de erro ou carregando sem fim.
    const guardada = () => caches.open(CACHES_CASA_A_CASA[0])
      .then(cache => cache.match(CASA_A_CASA, { ignoreSearch: true, ignoreVary: true }))
      .catch(() => null);
    const pedido = fetch(event.request).then(response => {
      const semToken = !new URL(event.request.url).search.includes('token=');
      if (response.ok && !response.redirected && semToken) {
        const copia = response.clone();
        caches.open(CACHES_CASA_A_CASA[0]).then(cache => cache.put(CASA_A_CASA, copia)).catch(() => {});
      }
      if (response.status >= 500) return guardada().then(cached => cached || response);
      return response;
    });
    const semRede = () => guardada().then(cached => cached || caches.match('/static/offline.html'));
    event.respondWith(new Promise(resolver => {
      let respondido = false;
      const responder = resposta => { if (!respondido) { respondido = true; resolver(resposta); } };
      // Passado o prazo, só troca pela cópia se houver uma; senão continua esperando a rede.
      const prazo = setTimeout(() => { guardada().then(cached => { if (cached) responder(cached); }); }, 8000);
      pedido.then(resposta => { clearTimeout(prazo); responder(resposta); },
        () => { clearTimeout(prazo); semRede().then(responder, () => responder(Response.error())); });
    }));
    return;
  }

  if (event.request.mode === 'navigate' && new URL(event.request.url).pathname === LIMPEZA_COMUNICAR) {
    event.respondWith(fetch(event.request).then(response => {
      if (response.ok && !response.redirected) {
        const copy = response.clone();
        caches.open(CACHE_LIMPEZA).then(cache => cache.put(LIMPEZA_COMUNICAR, copy)).catch(() => {});
      }
      return response;
    }).catch(() => caches.open(CACHE_LIMPEZA).then(cache => cache.match(LIMPEZA_COMUNICAR)).then(cached => cached || caches.match('/static/offline.html'))));
    return;
  }

  if (event.request.mode === 'navigate') {
    // Sem internet, a entrada da Prefeitura integrada abre a tela de comunicar guardada.
    const entradaLimpeza = ['/limpeza-urbana', '/limpeza-urbana/'].includes(new URL(event.request.url).pathname);
    event.respondWith(
      fetch(event.request).catch(() => caches.match(event.request)
        .then(cached => cached || (entradaLimpeza ? caches.open(CACHE_LIMPEZA).then(cache => cache.match(LIMPEZA_COMUNICAR)) : null))
        .then(cached => cached || caches.match('/static/offline.html')))
    );
    return;
  }

  // Assets estáticos — cache primeiro, rede como fallback.
  event.respondWith(
    caches.match(event.request).then(response => response || fetch(event.request))
  );
});


// ── Web Push ────────────────────────────────────────────────────────────────
self.addEventListener('push', event => {
  let data = {};
  try {
    data = event.data ? event.data.json() : {};
  } catch (e) {
    data = { title: 'PetOrlândia', body: event.data ? event.data.text() : '' };
  }
  const title = data.title || 'PetOrlândia';
  const options = {
    body: data.body || '',
    icon: '/static/pastorgato-192.png',
    badge: '/static/pastorgato-96.png',
    tag: data.tag || 'petorlandia',
    data: { url: data.url || '/' },
  };
  event.waitUntil(self.registration.showNotification(title, options));
});

self.addEventListener('notificationclick', event => {
  event.notification.close();
  const url = (event.notification.data && event.notification.data.url) || '/';
  event.waitUntil(
    clients.matchAll({ type: 'window', includeUncontrolled: true }).then(windowClients => {
      for (const client of windowClients) {
        if (client.url.includes(self.location.origin) && 'focus' in client) {
          client.navigate(url);
          return client.focus();
        }
      }
      return clients.openWindow(url);
    })
  );
});
