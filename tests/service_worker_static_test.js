const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

const source = fs.readFileSync('static/js/service-worker.js', 'utf8');
const listeners = {};
const stored = new Map();
const key = request => new URL(typeof request === 'string' ? request : request.url, 'https://punto29.test').href;
let offline = false;
let networkCalls = 0;
const self = {
  location: {origin: 'https://punto29.test'},
  addEventListener: (name, callback) => { listeners[name] = callback; },
  skipWaiting: () => {},
  clients: {claim: async () => {}, matchAll: async () => []}
};
const caches = {
  open: async name => {
    if (!stored.has(name)) stored.set(name, new Map());
    const cache = stored.get(name);
    return {
      addAll: async () => {},
      match: async request => cache.get(key(request))?.clone(),
      put: async (request, response) => cache.set(key(request), response),
      delete: async request => cache.delete(key(request)),
    };
  },
  keys: async () => [...stored.keys()],
  delete: async name => stored.delete(name)
};
const networkFetch = async input => {
  networkCalls += 1;
  if (offline) throw new TypeError('Offline');
  const path = new URL(key(input)).pathname;
  const headers = {'X-App-User': 'cashier', 'X-App-Date': '2026-10-15'};
  if (path === '/api/offline/bootstrap') return Response.json({
    user: {id: 'cashier'}, views: [], modules: ['/arqueo', '/pedidos', '/checklist']
  }, {headers});
  return new Response(path.startsWith('/static') ? 'cached asset' : path, {headers});
};

vm.runInNewContext(source, {
  self,
  caches,
  URL,
  Response,
  fetch: networkFetch,
  Promise,
  Map,
  encodeURIComponent
});

function browserRequest(path = '/static/js/profile.js', mode = 'cors') {
  let response;
  const event = {
    request: {
      method: 'GET',
      url: 'https://punto29.test' + path,
      mode
    },
    respondWith: promise => { response = promise; }
  };
  listeners.fetch(event);
  return response;
}

async function main() {
  assert.match(source, /__CACHE_VERSION__/);
  assert.match(source, /static\/css\/quick-capture\.css/);
  assert.match(source, /static\/css\/pedidos\.css/);
  assert.match(source, /static\/css\/thermal-tickets\.css/);
  assert.match(source, /static\/fonts\/Poppins-Regular\.ttf/);
  assert.match(source, /static\/js\/action-icons\.js/);
  assert.match(source, /static\/js\/profile\.js/);
  assert.equal(await (await browserRequest()).text(), 'cached asset');
  assert.equal(await (await browserRequest()).text(), 'cached asset');
  assert.equal(networkCalls, 1, 'Cached app assets should not be downloaded again on repeat visits');
  let preload;
  let message;
  listeners.message({
    source: {id: 'dashboard', postMessage: data => { message = data; }},
    data: {type: 'OWNER', owner: 'cashier', date: '2026-10-15', urls: []},
    waitUntil: promise => { preload = promise; },
  });
  await preload;
  assert.equal(message.type, 'OFFLINE_CATALOG');
  const afterWarmup = networkCalls;
  listeners.message({
    source: {id: 'next-page', postMessage() {}},
    data: {type: 'OWNER', owner: 'cashier', date: '2026-10-15', urls: []},
    waitUntil: promise => { preload = promise; },
  });
  await preload;
  assert.equal(networkCalls, afterWarmup, 'Navigation should reuse the recent offline warmup');
  offline = true;
  for (const path of ['/checklist', '/arqueo', '/pedidos']) {
    assert.equal(await (await browserRequest(path, 'navigate')).text(), path);
  }
  offline = false;
  await browserRequest('/logout', 'navigate');
  offline = true;
  assert.equal((await browserRequest('/arqueo', 'navigate')).status, 503);

}

main().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
