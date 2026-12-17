const assert = require('node:assert/strict');
const fs = require('node:fs');
let JSDOM;
try { ({JSDOM} = require('jsdom')); }
catch (_) { ({JSDOM} = require('../.codex-test-deps/node/node_modules/jsdom')); }
const input = JSON.parse(fs.readFileSync(0, 'utf8'));
const dom = new JSDOM(input.html, {url: 'http://localhost/arqueo', runScripts: 'outside-only'});
const w = dom.window, d = w.document;
w.CSRF_TOKEN = 'test-token'; w.OPERATION_DATE = '2026-09-16';
w.HTMLElement.prototype.scrollIntoView = function () {};
w.HTMLDialogElement.prototype.showModal = function () { this.open = true; };
w.HTMLDialogElement.prototype.close = function () { this.open = false; };
const tick = () => new Promise(resolve => setImmediate(resolve));
const posts = [];
let failFirstTip = true;
let state = {total: 0, pendiente: 0, entregada: 0, items: []};
w.fetch = async (url, init = {}) => {
  if (String(url).includes('/api/arqueo/propinas')) {
    const payload = JSON.parse(init.body); posts.push(payload);
    if (payload.accion === 'registrar') {
      state = {total: 10, pendiente: 10, entregada: 0, items: [{id: 1, tipo: 'PROPINA', monto: 10,
        medio_pago: payload.medio_pago, mesero: payload.mesero, comprobante: payload.comprobante, entregada: false}]};
      // Simulate a committed request whose response is lost, then a safe retry.
      if (failFirstTip) { failFirstTip = false; throw new TypeError('Network'); }
    } else {
      state = {...state, pendiente: 0, entregada: 10, items: [{...state.items[0], entregada: true}]};
    }
    return {ok: true, status: 200, json: async () => ({ok: true, ...state})};
  }
  return {ok: true, json: async () => ({ok: true, items: [
    {id: 10, tipo_movimiento: 'ingreso', estado: 'activo', concepto: 'Venta', importe: 110}
  ], egresos_detallados_listos: true, ingresos_detallados_listos: true,
  egresos_detallados_confirmados: true, ingresos_detallados_confirmados: true})};
};
const configScript = [...d.scripts].find(script => script.textContent.includes('window.p29Propinas ='));
w.eval(configScript.textContent);
w.eval(fs.readFileSync('static/js/arqueo-propinas.js', 'utf8'));
w.eval([...d.scripts].find(script => script.textContent.includes('function renderProgress()')).textContent);
function set(id, value) { const field = d.getElementById(id); field.value = value; field.dispatchEvent(new w.Event('input', {bubbles: true})); }
function submit() { d.getElementById('arqueo-tip-form').dispatchEvent(new w.Event('submit', {bubbles: true, cancelable: true})); }
(async () => {
  await tick();
  const open = d.getElementById('new-tip');
  assert(!open.disabled);
  open.click();
  assert(d.getElementById('arqueo-tip-dialog').open);
  set('tip-amount', '10'); set('tip-waiter', 'Ana'); set('tip-receipt', 'B001-10');
  submit(); await tick();
  assert.equal(posts.length, 0, 'Unselected custom payment must be rejected');
  assert.match(d.getElementById('tip-form-error').textContent, /Tarjeta/);
  set('tip-payment', 'yape');
  submit(); await tick();
  assert.equal(posts.length, 0, 'Delivery status must be explicitly selected');
  set('tip-delivered', 'no');
  submit(); await tick();
  assert.match(d.getElementById('tip-form-error').textContent, /conexión/);
  submit(); await tick();
  assert.equal(posts.length, 2);
  assert.equal(posts[0].client_uuid, posts[1].client_uuid, 'A network retry must reuse the same UUID');
  assert.equal(d.querySelectorAll('#tip-list tr').length, 1);
  assert(!d.getElementById('tip-pending-alert').hidden);
  assert.equal(d.getElementById('sum-subtotal').textContent, '100.00');
  assert.equal(d.getElementById('ticket-subtotal').textContent, '100.00');
  assert.equal(d.getElementById('comparison-receipts-total').textContent, 'S/ 100.00');
  assert.equal(d.getElementById('yape').value, '110.00');
  assert.equal(d.getElementById('efectivo').value, '200.00');
  assert([...d.querySelectorAll('[data-tip-ticket-list]')].every(node => node.textContent.includes('Ana')));
  d.querySelector('#tip-list button').click(); await tick();
  assert(d.getElementById('tip-pending-alert').hidden);
  assert.equal(d.querySelectorAll('#tip-list tr').length, 1);
  assert.equal(d.getElementById('yape').value, '110.00');
  assert.equal(d.getElementById('efectivo').value, '200.00', 'Delivery does not silently change the counted cash');
  set('efectivo', '190'); await tick();
  assert.equal(d.getElementById('ticket-efectivo').textContent, '-10.00');
  assert.equal(d.getElementById('sum-subtotal').textContent, '100.00');
  assert.equal(d.getElementById('ticket-subtotal').textContent, '100.00');
  assert.equal(d.getElementById('comparison-receipts-total').textContent, 'S/ 100.00');
  dom.window.close();
  console.log('Propinas DOM: required fields, retry, separate record, delivery, screen and tickets passed.');
})().catch(error => { console.error(error); dom.window.close(); process.exitCode = 1; });
