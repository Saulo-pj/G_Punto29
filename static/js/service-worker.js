const VERSION = '__CACHE_VERSION__';
const STATIC = `${VERSION}-static`;
const SESSION = `${VERSION}-session`;
const SESSION_KEY = '/__p29_offline_session';
const MODULES = new Set(['/dashboard', '/checklist', '/pedidos', '/arqueo']);
const CORE = [
  '/static/css/style.css', '/static/css/operational.css', '/static/css/design-system.css', '/static/css/quick-capture.css', '/static/css/pedidos.css', '/static/css/thermal-tickets.css',
  '/static/fonts/Poppins-Regular.ttf', '/static/fonts/Poppins-Medium.ttf', '/static/fonts/Poppins-SemiBold.ttf', '/static/fonts/Poppins-Bold.ttf',
  '/static/js/local-first.js', '/static/js/image-compression.js', '/static/js/image-compression-worker.js',
  '/static/js/profile.js', '/static/js/inventario.js', '/static/js/checklist.js', '/static/js/pedidos.js',
  '/static/js/action-icons.js', '/static/js/date-picker.js', '/static/img/icono.png', '/static/img/logo.png', '/static/img/LogoBlanco.png',
  '/static/img/dinero-en-efectivo.png', '/static/img/visa.png', '/static/img/logo-yape.png', '/static/img/logo-plin.png',
];
let sessionRevision = 0;
let identityChanging = 0;
let warmup;
let identityWork = Promise.resolve();
const owners = new Map();

function userCacheName(identity) {
  return `${VERSION}-user-${encodeURIComponent(identity.owner)}-${identity.date}`;
}

async function readIdentity() {
  const cache = await caches.open(SESSION);
  const response = await cache.match(SESSION_KEY);
  return response ? response.json() : null;
}

function updateIdentity(identity) {
  const revision = ++sessionRevision;
  identityWork = identityWork.catch(() => {}).then(async () => {
    if (revision !== sessionRevision) return;
    const cache = await caches.open(SESSION);
    if (identity) await cache.put(SESSION_KEY, new Response(JSON.stringify(identity)));
    else await cache.delete(SESSION_KEY);
    const retained = identity && userCacheName(identity);
    const keys = await caches.keys();
    await Promise.all(keys.filter(key => key.startsWith(`${VERSION}-user-`) && key !== retained)
      .map(key => caches.delete(key)));
  });
  return identityWork;
}

function responseIdentity(response) {
  const owner = response.headers.get('X-App-User');
  const date = response.headers.get('X-App-Date');
  return response.ok && !response.redirected && owner && /^\d{4}-\d{2}-\d{2}$/.test(date || '') ? { owner, date } : null;
}

async function savePage(request, response, identity, revision) {
  if (revision !== sessionRevision) return;
  const cache = await caches.open(userCacheName(identity));
  if (revision === sessionRevision) await cache.put(request, response);
}

self.addEventListener('install', event => {
  event.waitUntil(caches.open(STATIC).then(cache => cache.addAll(CORE.map(path => new Request(path, { cache: 'reload' })))).then(() => self.skipWaiting()));
});
self.addEventListener('activate', event => {
  event.waitUntil((async () => {
    const keys = await caches.keys();
    await Promise.all(keys.filter(key => /^(p29-v|punto29-v)/.test(key) && !key.startsWith(`${VERSION}-`))
      .map(key => caches.delete(key)));
    await self.clients.claim();
  })());
});
self.addEventListener('message', event => {
  if (event.data?.type === 'SKIP_WAITING') self.skipWaiting();
  if (event.data?.type !== 'OWNER' || !event.source?.id || identityChanging) return;
  const { owner, date, urls } = event.data;
  owners.set(event.source.id, { owner, date });
  if (!Array.isArray(urls)) return;
  const identity = { owner, date };
  if (warmup?.owner === owner && warmup.date === date && Date.now() - warmup.started < 300000) {
    event.waitUntil(warmup.task);
    return;
  }
  const task = (async () => {
    const revision = sessionRevision;
    try {
      // Verify the current session before making a persistent offline snapshot.
      const bootstrap = await fetch('/api/offline/bootstrap', { cache: 'no-store' });
      const verified = responseIdentity(bootstrap);
      if (revision !== sessionRevision || verified?.owner !== owner || verified.date !== date) return;
      const catalog = await bootstrap.json();
      if (revision !== sessionRevision) return;
      const current = await readIdentity();
      if (revision !== sessionRevision) return;
      if (current?.owner !== owner || current.date !== date) await updateIdentity(identity);
      const snapshotRevision = sessionRevision;
      const paths = new Set([...catalog.modules, ...catalog.views, ...urls.slice(0, 25)]);
      await Promise.allSettled([...paths].map(async path => {
        const url = new URL(path, self.location.origin);
        if (url.origin !== self.location.origin || !catalog.modules.includes(url.pathname)) return;
        const cache = await caches.open(userCacheName(identity));
        if (await cache.match(url.href)) return;
        const response = await fetch(url.href, { cache: 'no-store' });
        const authenticated = responseIdentity(response);
        if (authenticated?.owner === owner && authenticated.date === date) {
          await savePage(url.href, response, identity, snapshotRevision);
        }
      }));
      if (snapshotRevision === sessionRevision) event.source.postMessage({ type: 'OFFLINE_CATALOG', catalog });
    } catch (_) {
      // A previously downloaded snapshot remains available.
    }
  })();
  warmup = { ...identity, task, started: Date.now() };
  event.waitUntil(task);
});
self.addEventListener('notificationclick', event => {
  event.notification.close();
  event.waitUntil(clients.matchAll({ type: 'window' }).then(list => list[0] ? list[0].focus() : clients.openWindow(event.notification.data?.url || '/arqueo')));
});
self.addEventListener('fetch', event => {
  const request = event.request;
  const url = new URL(request.url);
  if (url.origin !== self.location.origin) return;
  if (['/logout', '/login', '/api/login', '/sesion/ubicacion'].includes(url.pathname)) {
    warmup = null;
    owners.clear();
    identityChanging++;
    event.respondWith(updateIdentity(null).catch(() => {}).then(() => fetch(request))
      .finally(() => { identityChanging--; }));
    return;
  }
  if (request.method !== 'GET') return;
  if (request.mode === 'navigate' && MODULES.has(url.pathname)) {
    event.respondWith((async () => {
      const revision = sessionRevision;
      let response;
      try {
        response = await fetch(request);
      } catch (_) {
        await identityWork.catch(() => {});
        const identity = await readIdentity().catch(() => null);
        const known = owners.get(event.clientId);
        if (identity && (!known || (known.owner === identity.owner && known.date === identity.date))) {
          const cache = await caches.open(userCacheName(identity));
          const page = await cache.match(request);
          if (page) return page;
        }
        return new Response('<html lang="es"><meta name="viewport" content="width=device-width"><h1>P&aacute;gina no disponible</h1><p>Vuelve al m&oacute;dulo desde el men&uacute; o abre esta vista con conexi&oacute;n para guardarla en este dispositivo.</p></html>',
          { status: 503, headers: { 'Content-Type': 'text/html; charset=utf-8' } });
      }
      const identity = responseIdentity(response);
      if (identity && !identityChanging && revision === sessionRevision) {
        const current = await readIdentity().catch(() => null);
        if (revision === sessionRevision) {
          try {
            if (current?.owner !== identity.owner || current.date !== identity.date) await updateIdentity(identity);
            owners.set(event.resultingClientId || event.clientId, identity);
            await savePage(request, response.clone(), identity, sessionRevision);
          } catch (_) {}
        }
      } else if (response.redirected && new URL(response.url).pathname === '/login' && revision === sessionRevision) {
        owners.clear();
        await updateIdentity(null).catch(() => {});
      }
      return response;
    })());
  } else if (url.pathname.startsWith('/static/')) {
    event.respondWith((async () => {
      const cache = await caches.open(STATIC);
      if (url.pathname.endsWith('.js')) {
        try {
          const response = await fetch(request, { cache: 'no-store' });
          if (response.ok) await cache.put(request, response.clone());
          return response;
        } catch (_) {
          return (await cache.match(request, { ignoreSearch: true })) || Response.error();
        }
      }
      const cached = await cache.match(request, { ignoreSearch: true });
      if (cached) return cached;
      try {
        const response = await fetch(request);
        if (response.ok) await cache.put(request, response.clone());
        return response;
      } catch (_) {
        return (await cache.match(request, { ignoreSearch: true })) || Response.error();
      }
    })());
  }
});
