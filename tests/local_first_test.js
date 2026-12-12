const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const { randomUUID } = require('node:crypto');

const records = new Map(), applied = new Set();
let changes = 0, loseAcknowledgment = false, conflict = false, badArqueoStage = false;
const arqueoStages = [];
const checklistBatches = [];
const receiptRequests = [];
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
      if (pathname === '/api/checklist/batch') {
        const { changes: batch } = JSON.parse(init.body);
        checklistBatches.push(batch);
        assert.equal(init.headers['X-Operation-Date'], '2026-10-15');
        if (conflict) return Response.json({ applied: [], message: 'Conflicto' });
        for (const row of batch) {
          if (!applied.has(row.client_uuid)) { applied.add(row.client_uuid); changes++; }
        }
        if (loseAcknowledgment) {
          loseAcknowledgment = false;
          navigator.onLine = false;
          throw new TypeError('Connection lost after commit');
        }
        return Response.json({ applied: batch.map(row => row.client_uuid) });
      }
      if (pathname === '/api/arqueo/comprobantes') {
        receiptRequests.push(init.body);
        return Response.json({ ok: true, item: { id: 42 } });
      }
      if (pathname === '/arqueo') {
        const payload = JSON.parse(init.body);
        arqueoStages.push(payload.stage);
        if (badArqueoStage && payload.stage === 4) {
          return new Response(JSON.stringify({ message: 'La etapa confirmada está en solo lectura o no es la etapa habilitada.' }), { status: 409 });
        }
        return new Response(JSON.stringify({ ok: true, active_stage: 2 }), {
          status: 200, headers: { 'Content-Type': 'application/json' },
        });
      }
      if (conflict) return new Response(JSON.stringify({ message: 'Conflicto' }), { status: 409 });
      assert(['fresh', 'old'].includes(init.headers['X-CSRFToken']));
      assert.equal(init.headers['X-Operation-Date'], '2026-10-15');
      assert(init.headers['X-Operation-ID']);
      const id = init.headers['X-Operation-ID'];
      if (!applied.has(id)) { applied.add(id); changes++; }
      if (loseAcknowledgment) {
        loseAcknowledgment = false;
        navigator.onLine = false;
        throw new TypeError('Connection lost after commit');
      }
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
  assert.equal(pendingNotice.children[0].textContent, '2 cambios guardados localmente; se sincronizarán automáticamente.');
  assert.equal(pendingNotice.children.length, 1, 'Normal sync notices should not open a review dialog');
  assert.equal(cashier.document.body.children.length, 0);
  assert(cashier.timeoutDelays.length > 0 && cashier.timeoutDelays.every(delay => delay === 5000));
  cashier.navigator.onLine = true;
  await cashier.local.drain();
  assert.equal(pendingNotice.children[0].textContent, '2 cambios sincronizados.');
  assert.equal(cashier.document.body.children.length, 0);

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
  reopened.navigator.onLine = true;
  await reopened.local.drain();
  assert.equal(changes, 1, 'Replay carries the same operation ID');
  assert.equal((await reopened.local.rows()).length, 0);

  const online = browser('online-cashier');
  online.navigator.onLine = true;
  const onlineResponse = await online.local.save('/checklist', { body: quantity('7') });
  await online.local.save('/checklist', { body: quantity('8') });
  assert.equal(onlineResponse.status, 202);
  assert.equal((await online.local.rows()).length, 2);
  assert.equal(changes, 1, 'The user gets a local acknowledgment before the server write');
  await online.local.drain();
  assert.equal((await online.local.rows()).length, 0);
  assert.equal(checklistBatches.at(-1).length, 2, 'Consecutive marks take one request');

  const receipt = browser('expense-cashier');
  const form = new FormData();
  form.set('tipo_movimiento', 'egreso');
  form.set('importe', '25.00');
  const photo = new Blob(['test image'], { type: 'image/png' });
  const expenseResult = await receipt.local.saveExpense('/api/arqueo/comprobantes', form, photo, { importe: 25 });
  assert.equal(expenseResult.queued, true);
  assert.equal(receiptRequests.length, 0);
  receipt.navigator.onLine = true;
  await receipt.local.drain();
  for (let attempt = 0; attempt < 10 && (await receipt.local.rows()).length; attempt++) {
    await new Promise(resolve => setImmediate(resolve));
  }
  assert.equal(JSON.parse(receiptRequests[0]).fields.importe, '25.00');
  assert.equal(receiptRequests[1].get('egreso_uuid'), expenseResult.id);
  assert.equal(await receiptRequests[1].get('adjunto').text(), 'test image');
  assert.equal((await receipt.local.rows()).length, 0);

  const staleStage = browser('stale-stage-cashier');
  await staleStage.fetch('/arqueo', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ section: 'partial', stage: 4, fields: { gastos: [{ id: 'gasto-1', monto: '20' }] } }),
  });
  badArqueoStage = true;
  staleStage.navigator.onLine = true;
  await staleStage.local.drain();
  assert.deepEqual(arqueoStages.slice(-2), [4, 2], 'A known gastos stage mismatch should retry using the server-defined stage');
  assert.equal((await staleStage.local.rows()).length, 0, 'The corrected queued expense should sync without discarding it');
  badArqueoStage = false;

  reopened.navigator.onLine = false;
  await reopened.local.save('/checklist', { body: quantity('5') });
  conflict = true; reopened.navigator.onLine = true;
  await reopened.local.drain();
  assert.equal((await reopened.local.rows()).length, 1, 'Conflicting changes stay reviewable');
  assert.equal((await reopened.local.rows())[0].blocked, true, 'A permanent server rejection should not retry noisily after reload');
  const reviewNotice = reopened.toastRegion.children.find(item => item.children.length > 1);
  assert(reviewNotice, 'A conflict should offer a temporary review action');
  reviewNotice.children[1].click();
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(reopened.document.body.children[0].tagName, 'DIALOG', 'Review is shown only after an explicit click');
  const reopenedConflict = browser('chef');
  reopenedConflict.navigator.onLine = true;
  await reopenedConflict.local.drain();
  assert.equal((await reopenedConflict.local.rows())[0].blocked, true);
  assert(reopenedConflict.toastRegion.children.some(item => item.children.length > 1), 'A blocked change should show one temporary review notice after reload');
  assert.equal(changes, 3);
  console.log('Local-first: persistence, user isolation, reconnection, lost acknowledgments and conflicts passed.');
})().catch(error => { console.error(error); process.exitCode = 1; });
