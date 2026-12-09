const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

const source = fs.readFileSync('static/js/service-worker.js', 'utf8');
const listeners = {};
const stored = new Map();
let networkCalls = 0;
const cache = {
  addAll: async () => {},
  match: async request => stored.get(typeof request === 'string' ? request : request.url),
  put: async (request, response) => stored.set(request.url, response)
};
const self = {
  location: {origin: 'https://punto29.test'},
  addEventListener: (name, callback) => { listeners[name] = callback; },
  skipWaiting: () => {},
  clients: {claim: async () => {}, matchAll: async () => []}
};
const caches = {
  open: async () => cache,
  keys: async () => [],
  delete: async () => true
};
const networkFetch = async () => {
  networkCalls += 1;
  return new Response('cached asset', {status: 200});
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

function staticRequest() {
  let response;
  const event = {
    request: {
      method: 'GET',
      url: 'https://punto29.test/static/js/profile.js',
      mode: 'cors'
    },
    respondWith: promise => { response = promise; }
  };
  listeners.fetch(event);
  return response;
}

async function main() {
  assert.match(source, /p29-v11/);
  assert.match(source, /static\/css\/quick-capture\.css/);
  assert.match(source, /static\/js\/profile\.js/);
  assert.equal(await (await staticRequest()).text(), 'cached asset');
  assert.equal(await (await staticRequest()).text(), 'cached asset');
  assert.equal(networkCalls, 1, 'Cached app assets should not be downloaded again on repeat visits');
}

main().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
