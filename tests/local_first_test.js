const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const { randomUUID } = require('node:crypto');

const records = new Map(), applied = new Set();
let changes = 0, loseAcknowledgment = false, conflict = false;
const database = {
  transaction() {
    const tx = { objectStore: () => ({
      getAll: () => ({ result: structuredClone([...records.values()]) }),
      put: row => { records.set(row.id, structuredClone(row)); return {}; },
      delete: id => { records.delete(id); return {}; },
    }) };
    queueMicrotask(() => tx.oncomplete?.());
    return tx;
  },
};
function element(tag) {
  const listeners = {};
  const node = {
    tagName: tag.toUpperCase(), children: [], parentNode: null, attributes: {}, _textContent: '',
    set textContent(value) {
      this.children.forEach(child => { child.parentNode = null; });
      this.children = [];
      this._textContent = String(value);
    },
    get textContent() { return this._textContent + this.children.map(child => child.textContent).join(''); },
    append(...children) { children.forEach(child => { child.parentNode = this; this.children.push(child); }); },
    appendChild(child) { this.append(child); return child; },
    addEventListener(name, callback) { listeners[name] = callback; },
    setAttribute(name, value) { this.attributes[name] = value; },
    click() { listeners.click?.(); this.onclick?.(); },
    remove() {
      if (!this.parentNode) return;
      this.parentNode.children = this.parentNode.children.filter(child => child !== this);
      this.parentNode = null;
    },
    showModal() { this.open = true; },
    close() { this.open = false; listeners.close?.(); },
  };
  return node;
}
function browser(owner) {
  const navigator = { onLine: false };
  const toastRegion = element('div');
  const timeoutDelays = [];
  const document = {
    body: element('body'),
    getElementById: id => id === 'toast-region' ? toastRegion : null,
    createElement: element,
    querySelectorAll: () => [],
    addEventListener() {},
  };
  const window = { CURRENT_USER: owner, OPERATION_DATE: '2026-10-15', CSRF_TOKEN: 'old',
    addEventListener() {}, dispatchEvent() {},
    fetch: async (url, init) => {
      const pathname = new URL(url, 'https://example.test').pathname;
      if (pathname === '/api/session/csrf') return { ok: true, redirected: false, json: async () => ({ token: 'fresh', user: owner }) };
      if (pathname === '/arqueo') return new Response(JSON.stringify({ ok: true, active_stage: 2 }), {
        status: 200, headers: { 'Content-Type': 'application/json' },
      });
      if (conflict) return new Response(JSON.stringify({ message: 'Conflicto' }), { status: 409 });
      assert.equal(init.headers['X-CSRFToken'], 'fresh');
      assert.equal(init.headers['X-Operation-Date'], '2026-10-15');
      const id = init.headers['X-Operation-ID'];
      if (!applied.has(id)) { applied.add(id); changes++; }
      if (loseAcknowledgment) { loseAcknowledgment = false; throw new TypeError('Connection lost after commit'); }
      return new Response(null, { status: 204 });
    },
  };
  const context = vm.createContext({ window, document, navigator, URL, Headers, Request, Response, FormData,
    crypto: { randomUUID }, location: { href: 'https://example.test/checklist', origin: 'https://example.test' },
    indexedDB: { open: () => { const request = { result: database }; queueMicrotask(() => request.onsuccess()); return request; } },
    setTimeout: (_, delay) => { timeoutDelays.push(delay); return timeoutDelays.length; },
    clearTimeout() {}, setInterval() {}, CustomEvent: class {}, console });
  vm.runInContext(fs.readFileSync('static/js/local-first.js', 'utf8'), context);
  return { local: window.LocalFirst, navigator, fetch: window.fetch, toastRegion, document, timeoutDelays };
}
function quantity(value) { const form = new FormData(); form.set('action','qty_set'); form.set('cantidad_pedida',value); return form; }

(async () => {
  const cashier = browser('cashier');
  const opening = await cashier.fetch('/arqueo', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ section: 'apertura', stage: 1, fields: { monto_inicial: 0 } }),
  });
  assert.equal(typeof opening.json, 'function', 'Opening confirmation must receive an HTTP Response');
  assert.equal((await opening.json()).active_stage, 2);
  assert.equal((await cashier.local.rows()).length, 0, 'Opening confirmation must not be queued as a draft');
  const draft = await cashier.fetch('/arqueo', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ section: 'partial', stage: 1, fields: { monto_inicial: 0 } }),
  });
  assert.equal(draft.queued, true, 'Partial saves should remain locally queueable');
  await cashier.fetch('/arqueo', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ section: 'partial', stage: 2, fields: { efectivo: 20 } }),
  });
  assert.equal((await cashier.local.rows()).length, 2);
  assert.equal(cashier.toastRegion.children.length, 1, 'Queued changes should share one notification');
  const pendingNotice = cashier.toastRegion.children[0];
  assert.equal(pendingNotice.children[0].textContent, '2 cambios guardados localmente · pendientes de sincronización');
  assert.equal(pendingNotice.children[1].textContent, 'Ver más');
  pendingNotice.children[1].click();
  const detailsDialog = cashier.document.body.children[0];
  assert.equal(detailsDialog.tagName, 'DIALOG');
  assert.equal(detailsDialog.children[1].children.length, 2, 'Details should list each queued change');
  assert.match(detailsDialog.children[1].children[0].children[0].textContent, /Monto de apertura/);
  detailsDialog.children[2].click();
  assert(cashier.timeoutDelays.length > 0 && cashier.timeoutDelays.every(delay => delay === 5000));
  cashier.navigator.onLine = true;
  await cashier.local.drain();
  assert.equal(pendingNotice.children[0].textContent, 'Se realizaron 2 cambios');
  pendingNotice.children[1].click();
  const syncedDetails = cashier.document.body.children[0];
  assert.equal(syncedDetails.children[1].children.length, 2);
  assert(syncedDetails.children[1].children.every(item => item.children[1].textContent.endsWith('Sincronizado')));
  syncedDetails.children[2].click();

  const first = browser('chef');
  const result = await first.local.save('/checklist', { body: quantity('3') });
  assert.equal(result.queued, true);
  assert.equal(changes, 0);
  assert.equal((await first.local.rows()).length, 1);
  const other = browser('other-user');
  assert.equal((await other.local.rows()).length, 0, 'User isolation');
  const reopened = browser('chef');
  assert.equal((await reopened.local.rows()).length, 1, 'Survives page reload');
  reopened.navigator.onLine = true;
  loseAcknowledgment = true;
  await reopened.local.drain();
  assert.equal(changes, 1);
  assert.equal((await reopened.local.rows()).length, 1, 'Lost acknowledgment stays queued');
  await reopened.local.drain();
  assert.equal(changes, 1, 'Replay carries the same operation ID');
  assert.equal((await reopened.local.rows()).length, 0);
  reopened.navigator.onLine = false;
  await reopened.local.save('/checklist', { body: quantity('5') });
  conflict = true; reopened.navigator.onLine = true;
  await reopened.local.drain();
  assert.equal((await reopened.local.rows()).length, 1, 'Conflicting changes stay reviewable');
  assert.equal(changes, 1);
  console.log('Local-first: persistence, user isolation, reconnection, lost acknowledgments and conflicts passed.');
})().catch(error => { console.error(error); process.exitCode = 1; });
