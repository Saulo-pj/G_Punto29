const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const { randomUUID } = require('node:crypto');

const records = new Map(), applied = new Set();
let changes = 0, loseAcknowledgment = false, conflict = false, badArqueoStage = false;
let checklistNetworkDown = false;
let onlineStatus = 204;
const arqueoStages = [];
const checklistBatches = [];
const receiptRequests = [];
let receiptRequestsInFlight = 0, maxReceiptRequestsInFlight = 0;
const database = {
  transaction() {
    const tx = { objectStore: () => ({
      getAll: () => {
        const request = { result: structuredClone([...records.values()]) };
        queueMicrotask(() => request.onsuccess?.());
        return request;
      },
      put: row => { records.set(row.id, structuredClone(row)); return {}; },
      delete: id => { records.delete(id); return {}; },
    }) };
    queueMicrotask(() => queueMicrotask(() => tx.oncomplete?.()));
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
    prepend(child) { child.parentNode = this; this.children.unshift(child); },
    replaceChildren() { this.textContent = ''; },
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
    getElementById: id => id === 'toast-region' ? toastRegion : document.body.children.find(child => child.id === id),
    createElement: element,
    querySelectorAll: () => [],
    addEventListener() {},
  };
  const window = { CURRENT_USER: owner, CURRENT_SITE: 2, CURRENT_SHIFT: 'NOCHE', OPERATION_DATE: '2026-10-15', CSRF_TOKEN: 'old',
    addEventListener() {}, dispatchEvent() {},
    fetch: async (url, init) => {
      const pathname = new URL(url, 'https://example.test').pathname;
      if (pathname === '/api/session/csrf') return { ok: true, redirected: false, json: async () => ({ token: 'fresh', user: owner }) };
      if (pathname === '/api/checklist/batch') {
        if (checklistNetworkDown) throw new TypeError('Network unavailable');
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
        receiptRequestsInFlight++;
        maxReceiptRequestsInFlight = Math.max(maxReceiptRequestsInFlight, receiptRequestsInFlight);
        receiptRequests.push(init.body);
        await new Promise(resolve => setImmediate(resolve));
        receiptRequestsInFlight--;
        return Response.json({ ok: true, item: { id: 42 } });
      }
      if (pathname === '/arqueo') {
        const payload = JSON.parse(init.body);
        arqueoStages.push(payload.stage);
        if (badArqueoStage && payload.stage === 4) {
          return new Response(JSON.stringify({ message: 'La etapa solicitada no está habilitada para los campos enviados.' }), { status: 409 });
        }
        return new Response(JSON.stringify({ ok: true, active_stage: 2 }), {
          status: 200, headers: { 'Content-Type': 'application/json' },
        });
      }
      if (conflict) return new Response(JSON.stringify({ message: 'Conflicto' }), { status: 409 });
      assert(['fresh', 'old'].includes(init.headers['X-CSRFToken']));
      assert.equal(init.headers['X-Operation-Date'], '2026-10-15');
      assert(init.headers['X-Operation-ID']);
      if (onlineStatus !== 204) return Response.json({message: 'Invalid request'}, {status: onlineStatus});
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
  assert.equal(cashier.toastRegion.children.length, 0, 'Local saves must not create floating notifications');
  cashier.navigator.onLine = true;
  await cashier.local.drain();
  assert.equal(cashier.toastRegion.children.length, 0);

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
  assert.equal(onlineResponse.status, 204);
  assert.equal((await online.local.rows()).length, 0, 'Online checklist saves wait for a server acknowledgment');
  assert.equal(changes, 3);
  await online.local.drain();
  assert.equal((await online.local.rows()).length, 0);
  for (const status of [400, 500]) {
    onlineStatus = status;
    await assert.rejects(online.local.save('/checklist', {body: quantity('9')}), /Invalid request/);
    assert.equal((await online.local.rows()).length, 0, 'HTTP errors are not network failures');
  }
  onlineStatus = 204;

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

  const onlineReceipt = browser('online-receipt-cashier');
  onlineReceipt.navigator.onLine = true;
  const onlineIncomeForms = Array.from({length: 50}, (_, index) => {
    const data = new FormData();
    data.set('tipo_movimiento', 'ingreso');
    data.set('concepto', `Venta ${index}`);
    data.set('importe', '10.00');
    return data;
  });
  const receiptRequestCount = receiptRequests.length;
  const onlineResults = await Promise.all(onlineIncomeForms.map(data =>
    onlineReceipt.local.saveExpense('/api/arqueo/comprobantes', data, null, {})));
  assert(onlineResults.every(result => result.item && !result.queued),
    'Online receipts must wait for server confirmation, not just queue locally');
  assert.equal(receiptRequests.length - receiptRequestCount, 50, 'All 50 online rows reach the server');
  assert.equal(maxReceiptRequestsInFlight, 1, 'Online receipt rows are sent sequentially');
  assert.equal((await onlineReceipt.local.rows()).length, 0, 'Confirmed online receipts leave no pending outbox rows');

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
  const reviewNotice = reopened.document.getElementById('sync-validation').children.find(item => item.children.length > 1);
  assert(reviewNotice, 'A conflict should offer a temporary review action');
  reviewNotice.children[1].click();
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(reopened.document.body.children.at(-1).tagName, 'DIALOG', 'Review is shown only after an explicit click');
  const reopenedConflict = browser('chef');
  reopenedConflict.navigator.onLine = true;
  await reopenedConflict.local.drain();
  assert.equal((await reopenedConflict.local.rows())[0].blocked, true);
  assert(reopenedConflict.document.getElementById('sync-validation').children.some(item => item.children.length > 1), 'A blocked change should show one temporary review notice after reload');
  assert.equal(changes, 3);
  const printer = browser('printer');
  conflict = false;
  const order = new FormData(); order.set('action', 'save_dispatch_line'); order.set('id_detalle', '17');
  await printer.local.save('/pedidos', {body: order});
  await assert.rejects(printer.local.flush(), /conexión de red/);
  // An unrelated rejected operation must not block this order's print.
  const unrelated = {id: randomUUID(), owner: 'printer', created: 1, date: '2026-10-15', url: 'https://example.test/arqueo', json: true, body: '{}', blocked: true, blockedMessage: 'Arqueo cerrado'};
  records.set(unrelated.id, unrelated);
  printer.navigator.onLine = true;
  await printer.local.drain();
  const scope = row => new URL(row.url).pathname === '/pedidos';
  await Promise.all([printer.local.flush(scope), printer.local.flush(scope)]);
  assert(!(await printer.local.rows()).some(scope), 'Print waits for its order to synchronize');
  assert((await printer.local.rows()).some(row => row.id === unrelated.id), 'Unrelated pending records are preserved');
  const cash = browser('cash-scope');
  cash.navigator.onLine = true;
  const unrelatedCashQueue = {
    id: randomUUID(), owner: 'cash-scope', created: 1, date: '2026-10-15',
    url: 'https://example.test/checklist', json: false, body: [['action', 'qty_set']],
    site: 2, shift: 'NOCHE', blocked: true, blockedMessage: 'Checklist necesita revisión',
  };
  const pendingCashAttachment = {
    id: randomUUID(), owner: 'cash-scope', created: 2, date: '2026-10-15',
    url: 'https://example.test/api/arqueo/comprobantes?sede=2&turno=NOCHE',
    site: 2, shift: 'NOCHE', attachmentOnly: true, blocked: true,
  };
  records.set(unrelatedCashQueue.id, unrelatedCashQueue);
  records.set(pendingCashAttachment.id, pendingCashAttachment);
  const cashSave = await cash.fetch('/arqueo', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ section: 'partial', stage: 2, fields: { efectivo: 50 } }),
  });
  assert.equal((await cashSave.json()).ok, true, 'An unrelated blocked queue must not prevent an online cash save');
  assert.equal((await cash.local.rows()).length, 2, 'Unrelated changes and optional evidence remain available for review');
  const rejectedCash = {...unrelatedCashQueue, id: randomUUID(), url: 'https://example.test/arqueo', json: true,
    body: JSON.stringify({section: 'partial', stage: 2, fields: {gastos: []}})};
  records.set(rejectedCash.id, rejectedCash);
  const freshCash = await cash.fetch('/arqueo', {method: 'POST', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({section: 'partial', stage: 2, fields: {efectivo: 60}})});
  assert.equal((await freshCash.json()).ok, true, 'A rejected operation in the same box must not queue an online write');
  assert.equal((await cash.local.rows()).length, 3, 'Only the previous rejected drafts remain');
  const income = browser('income');
  const incomeForm = new FormData(); incomeForm.set('tipo_movimiento', 'ingreso'); incomeForm.set('importe', '10');
  await income.local.saveExpense('/api/arqueo/comprobantes', incomeForm, null, {importe: 10});
  await income.local.saveExpense('/api/arqueo/comprobantes', incomeForm, null, {importe: 10});
  assert.equal((await browser('income').local.rows()).length, 2, 'Separate income records survive reload');
  const dispatch = browser('dispatch-snapshot');
  const oldLine = new FormData();
  oldLine.set('action', 'save_dispatch_line'); oldLine.set('id_detalle', '17');
  oldLine.set('pedido_id', '865'); oldLine.set('cantidad_entregada', '0');
  await dispatch.local.save('/pedidos', {body: oldLine});
  const oldId = (await dispatch.local.rows())[0].id;
  records.get(oldId).blocked = true;
  records.get(oldId).blockedMessage = 'Old line conflict';
  const unrelatedDispatch = {...records.get(oldId), id: randomUUID(),
    body: [['action', 'save_dispatch_line'], ['pedido_id', '866'], ['id_detalle', '99']]};
  records.set(unrelatedDispatch.id, unrelatedDispatch);
  const dispatchBatch = new FormData();
  dispatchBatch.set('action', 'mark_sent'); dispatchBatch.set('id_pedido', '865');
  dispatchBatch.set('dispatch_lines', JSON.stringify([{id_detalle: '17', selected: true, cantidad_entregada: '7'}]));
  const queuedDispatch = await dispatch.local.save('/pedidos', {body: dispatchBatch});
  assert(queuedDispatch.queued);
  const persistedDispatch = await browser('dispatch-snapshot').local.rows();
  assert.equal(persistedDispatch.length, 2);
  assert(!persistedDispatch.some(row => row.id === oldId), 'The durable snapshot supersedes the obsolete line write');
  assert(persistedDispatch.some(row => row.id === unrelatedDispatch.id), 'Other orders are preserved');
  dispatch.navigator.onLine = true;
  await dispatch.local.drain(row => row.id === queuedDispatch.id);
  assert(!(await dispatch.local.rows()).some(row => row.id === queuedDispatch.id), 'The order can send despite unrelated blocked operations');
  const compact = browser('compact');
  const qty = (id, before, after) => {
    const data = quantity(String(after)); data.set('id_detalle', id); data.set('pedido_id', '9');
    data.set('expected_qty', String(before)); return data;
  };
  await compact.local.save('/checklist', {body: qty('a', 0, 1)});
  await compact.local.save('/checklist', {body: qty('b', 0, 1)});
  await compact.local.save('/checklist', {body: qty('a', 1, 2)});
  assert.equal((await compact.local.rows()).length, 2, 'Unsent quantity changes compact across other products');
  await compact.local.save('/checklist', {body: qty('a', 2, 0)});
  assert.equal((await compact.local.rows()).length, 1, 'Returning to the server baseline removes the unsent change');
  await compact.local.save('/checklist', {body: qty('b', 1, 0)});
  assert.equal((await compact.local.rows()).length, 0, 'No ghost operations remain after canceling both products');
  await compact.local.save('/checklist', {body: qty('a', 5, 0)});
  assert.equal((await compact.local.rows()).length, 1, 'Removing an existing server quantity still needs a write');
  const indicator = element('p'); indicator.id = 'checklist-sync-health'; indicator.hidden = true;
  compact.document.body.append(indicator);
  compact.navigator.onLine = true; checklistNetworkDown = true;
  await compact.local.drain(); assert.equal(indicator.hidden, true);
  await compact.local.drain(); assert.equal(indicator.hidden, true);
  await compact.local.drain(); assert.equal(indicator.hidden, false, 'Only repeated network failures show the global status');
  assert.equal(compact.toastRegion.children.length, 0);
  const attemptedId = (await compact.local.rows())[0].id;
  await compact.local.save('/checklist', {body: qty('a', 0, 5)});
  assert.equal((await compact.local.rows()).length, 2, 'An attempted write cannot be discarded even when the UI returns to its original value');
  assert((await compact.local.rows()).some(row => row.id === attemptedId && row.attempted));
  checklistNetworkDown = false;
  await compact.local.drain();
  assert.equal((await compact.local.rows()).length, 0);
  assert.equal(indicator.hidden, true, 'Recovery clears the global indicator');
  console.log('Local-first: persistence, user isolation, reconnection, lost acknowledgments and conflicts passed.');
})().catch(error => { console.error(error); process.exitCode = 1; });
