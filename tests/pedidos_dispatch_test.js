const assert = require('node:assert/strict');
const fs = require('node:fs');
const {JSDOM, VirtualConsole} = require('../.codex-test-deps/node/node_modules/jsdom');
const tick = () => new Promise(resolve => setTimeout(resolve, 20));

async function scenario(rejectSend, blockedArqueo = false) {
  const navigation = [], errors = [], requests = [], records = new Map();
  const vc = new VirtualConsole();
  vc.on('jsdomError', error => { if (error.message.includes('navigation')) navigation.push(error); else errors.push(error); });
  const line = id => `<form method="POST" class="pedido-line-form pedidos-auto-form" data-requested-qty="2">
    <input name="action" value="save_dispatch_line" type="hidden"><input name="pedido_id" value="865" type="hidden">
    <input name="id_detalle" value="${id}" type="hidden"><input class="pedidos-line-check" name="enviar_linea" type="checkbox">
    <button type="button" data-qty-step="-1">-</button><input class="pedidos-line-qty" name="cantidad_entregada" value="2" type="number">
    <button type="button" data-qty-step="1">+</button>
    <span class="pedido-line-name">Producto ${id}</span><span class="pedido-line-meta">kg | pedido: 2</span><span class="pedido-line-status muted">No enviado</span></form>`;
  const dom = new JSDOM(`<main><a class="p29-order-card" data-pedido-id="865"><span class="p29-order-card-progress"></span></a>
    <section class="pedidos-detail-card" data-pedido-id="865"><button id="pedido-toggle-all">Marcar todos</button><button id="pedido-print-btn">Imprimir</button><form class="pedido-live-print" method="POST"></form><div class="pedidos-lines">${line(1)}${line(2)}</div>
    <form method="POST" class="pedidos-send-form pedidos-auto-form"><input type="hidden" name="action" value="mark_sent">
    <input type="hidden" name="id_pedido" value="865"><button>Enviar</button></form></section></main>`,
    {url: 'https://example.test/pedidos?pedido_id=865', runScripts: 'outside-only', pretendToBeVisual: true, virtualConsole: vc});
  const w = dom.window, d = w.document;
  let acknowledge, stream;
  w.CURRENT_USER = 'warehouse'; w.OPERATION_DATE = '2026-12-13'; w.CSRF_TOKEN = 'token';
  w.Request = Request; w.Headers = Headers;
  w.addEventListener('error', event => errors.push(event.error));
  w.addEventListener('unhandledrejection', event => errors.push(event.reason));
  w.EventSource = class { constructor() { stream = this; } addEventListener() {} close() {} };
  w.indexedDB = {open() {
    const request = {};
    queueMicrotask(() => {
      request.result = {transaction() {
        const tx = {objectStore: () => ({
          getAll: () => ({result: [...records.values()]}),
          put: row => { records.set(row.id, row); return {}; },
          delete: id => { records.delete(id); return {}; },
        })}; queueMicrotask(() => tx.oncomplete?.()); return tx;
      }}; request.onsuccess();
    }); return request;
  }};
  // A pending record exercises startup restoration (and catches removed toast references).
  records.set('old', {id: 'old', owner: 'warehouse', date: w.OPERATION_DATE, created: 1,
    url: w.location.href, body: [['action', 'save_dispatch_line'], ['id_detalle', '1'], ['cantidad_entregada', '2']]});
  if (blockedArqueo) records.set('cash-conflict', {
    id: 'cash-conflict', owner: 'warehouse', date: w.OPERATION_DATE, created: 0,
    url: 'https://example.test/arqueo', json: true, blocked: true,
    blockedMessage: 'La etapa confirmada está en solo lectura o no es la etapa habilitada.',
    body: JSON.stringify({section: 'partial', stage: 1, fields: {monto_apertura: 100}}),
  });
  w.localStorage.setItem('p29-dispatch:warehouse:865', JSON.stringify([
    {id_detalle: '1', selected: true, cantidad_entregada: '4'},
    {id_detalle: '2', selected: false, cantidad_entregada: '2'},
  ]));
  w.fetch = async (url, init) => {
    if (String(url).includes('/api/session/csrf')) return Response.json({user: 'warehouse', token: 'token'});
    const values = Object.fromEntries(init.body.entries()); requests.push(values);
    if (values.action === 'mark_sent') return new Promise(resolve => { acknowledge = () => resolve(
      rejectSend ? Response.json({ok: false, message: 'Stock insuficiente'}, {status: 409}) : new Response(null, {status: 204})); });
    return new Response(null, {status: 204});
  };
  w.eval(fs.readFileSync('static/js/local-first.js', 'utf8'));
  w.eval(fs.readFileSync('static/js/pedidos.js', 'utf8'));
  await tick(); await tick();
  assert.deepEqual(errors, [], 'Pedidos must initialize without helpers from Checklist');
  const checks = d.querySelectorAll('.pedidos-line-check'), quantities = d.querySelectorAll('.pedidos-line-qty');
  assert.equal(checks[0].checked, true, 'Outbox restoration must not overwrite a newer UI draft');
  assert.equal(quantities[0].value, '4');
  d.querySelector('[data-qty-step="1"]').click();
  await tick(); await tick();
  assert.equal(quantities[0].value, '5', 'Touch stepper changes the quantity and saves the line');
  d.getElementById('pedido-toggle-all').click();
  await tick(); await tick();
  assert.equal(checks[0].checked, true);
  assert.equal(checks[1].checked, true, 'Mark all selects every editable product');
  const livePrint = d.querySelector('.pedido-live-print');
  livePrint.dispatchEvent(new w.Event('submit', {bubbles: true, cancelable: true}));
  assert(JSON.parse(livePrint.querySelector('[name="dispatch_lines"]').value).every(row => row.selected));
  let printed = '';
  w.open = () => ({document: {open() {}, write(html) { printed = html; }, close() {}}, focus() {}, print() {}});
  d.getElementById('pedido-print-btn').click();
  assert(printed.includes('No hay productos pendientes por falta de stock.'), 'Print uses the checked state before dispatch');
  checks[1].checked = false;
  d.getElementById('pedido-print-btn').click();
  assert(printed.split('No enviado por falta de stock')[1].includes('Producto 2'), 'Print reads the current unchecked property');
  checks[1].checked = true;
  quantities[1].value = '7'; quantities[1].dispatchEvent(new w.Event('input', {bubbles: true}));
  const sendForm = d.querySelector('.pedidos-send-form');
  sendForm.dispatchEvent(new w.Event('submit', {bubbles: true, cancelable: true}));
  await tick(); await tick();
  const orderCard = d.querySelector('.p29-order-card');
  assert(orderCard.classList.contains('is-processing'), 'The matching list card shows progress while dispatch is in flight');
  assert.equal(orderCard.getAttribute('aria-busy'), 'true');
  assert.match(orderCard.querySelector('.p29-order-card-progress').textContent, /Confirmando despacho/);
  assert.match(sendForm.querySelector('button').textContent, /Confirmando despacho/);
  w.dispatchEvent(new w.CustomEvent('p29-synced', {detail: {changes: []}}));
  await stream.onmessage({data: JSON.stringify({module: 'pedidos', source: 'another-client'}), lastEventId: '1'});
  assert.equal(navigation.length, 0, 'Neither sync nor SSE may reload while dispatch is awaiting confirmation');
  assert.equal(checks[0].checked, true); assert.equal(checks[1].checked, true);
  const snapshot = JSON.parse(requests.find(row => row.action === 'mark_sent').dispatch_lines);
  assert.deepEqual(snapshot.map(row => [row.selected, row.cantidad_entregada]), [[true, '5'], [true, '7']]);
  assert(w.localStorage.getItem('p29-dispatch:warehouse:865'));
  acknowledge(); await tick(); await tick();
  if (rejectSend) {
    assert.equal(navigation.length, 0); assert.equal(sendForm.querySelector('button').disabled, false);
    assert(!orderCard.classList.contains('is-processing'), 'A rejected dispatch clears the card progress state');
    assert.equal(orderCard.getAttribute('aria-busy'), 'false');
    assert.equal(sendForm.querySelector('button').textContent, 'Confirmar Despacho');
    assert.equal(checks[1].checked, true); assert.equal(quantities[1].value, '7');
    assert(w.localStorage.getItem('p29-dispatch:warehouse:865'));
    assert.match(d.querySelector('#sync-validation').textContent, /Stock insuficiente/);
  } else {
    assert.equal(navigation.length, 1, 'Reload occurs only after the backend acknowledges the complete send');
    assert.equal(w.localStorage.getItem('p29-dispatch:warehouse:865'), null);
  }
  assert.deepEqual(errors, []);
  if (blockedArqueo) assert(records.has('cash-conflict'), 'Dispatch must preserve unrelated pending cash changes');
  w.close();
}
(async () => {
  await scenario(false);
  await scenario(true);
  await scenario(false, true);
  console.log('Pedidos: standalone initialization, checkbox snapshot, draft restore, dispatch with blocked Arqueo, acknowledgment and error preservation passed.');
})()
  .catch(error => { console.error(error); process.exit(1); });
