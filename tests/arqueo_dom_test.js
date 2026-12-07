// Real rendered template in a DOM; no browser, network, or production database.
const assert = require('node:assert/strict');
const fs = require('node:fs');
let JSDOM, VirtualConsole;
try { ({JSDOM, VirtualConsole} = require('jsdom')); }
catch (_) { ({JSDOM, VirtualConsole} = require('../.codex-test-deps/node/node_modules/jsdom')); }
const input = JSON.parse(fs.readFileSync(0, 'utf8'));
const cssErrors = [];
const virtualConsole = new VirtualConsole();
virtualConsole.on('jsdomError', e => cssErrors.push(e.message));
const dom = new JSDOM(input.html, {virtualConsole, url: 'http://127.0.0.1:5000/arqueo', runScripts: 'outside-only'});
const w = dom.window, d = w.document;
const ids = [...d.querySelectorAll('[id]')].map(e => e.id);
assert.equal(ids.length, new Set(ids).size, 'Rendered HTML must not duplicate IDs');
const style = d.createElement('style');
style.textContent = fs.readFileSync('static/css/style.css', 'utf8');
d.head.appendChild(style);
assert.deepEqual(cssErrors, [], 'CSS must parse without unclosed blocks');
const errors = [], requests = [], downloads = [], captures = [];
w.addEventListener('error', e => errors.push(e.error));
w.HTMLDialogElement.prototype.showModal = function () { this.open = true; };
w.HTMLDialogElement.prototype.close = function () { this.open = false; };
w.HTMLAnchorElement.prototype.click = function () { downloads.push({name: this.download, href: this.href}); };
w.CSRF_TOKEN = 'test-token';
w.OPERATION_DATE = '2026-09-16';
w.confirm = () => true;
const copied = [];
w.ClipboardItem = class { constructor(data) { this.data = data; } };
Object.defineProperty(w.navigator, 'clipboard', {value: {write: async items => copied.push(items)}, configurable: true});
w.print = () => captures.push(d.getElementById('arqueo-ticket-preview').textContent);
w.html2canvas = async node => {
  captures.push(node.textContent);
  return {toDataURL: type => 'data:' + type + ';base64,AA==', toBlob: cb => cb(new w.Blob())};
};
let current = 1;
let saved = {
  ok: true, locked_fields: [], gastos: [], logs: [], venta_sistema_guardada: false,
  egresos_detallados_confirmados: false, ingresos_detallados_confirmados: false
};
w.fetch = async (url, init = {}) => {
  if (!init.method || init.method === 'GET') return {ok: true, json: async () => ({ok: true, ...saved, items: [
    {id: 1, tipo_movimiento: 'egreso', estado: 'activo', concepto: 'Gasto', importe: 30},
    {id: 2, tipo_movimiento: 'ingreso', estado: 'activo', concepto: 'Consumo', importe: 310}
  ]})};
  const body = JSON.parse(init.body); requests.push(body);
  if (body.section === 'partial') {
    if ('venta_sistema' in body.fields) saved.venta_sistema_guardada = true;
    saved.locked_fields = [...new Set([...saved.locked_fields, ...Object.keys(body.fields)])];
  } else if (body.section === 'confirmar_detallado') {
    saved[body.fields.tipo_movimiento === 'egreso'
      ? 'egresos_detallados_confirmados' : 'ingresos_detallados_confirmados'] = true;
  } else if (body.section === 'apertura') current = 2;
  else if (body.section === 'confirmar_operacion') { current = 3; saved.seccion_1_guardada = true; }
  else if (body.section === 'confirmar_auditoria') {
    current = 4; saved.efectivo_entregado_guardado = true; saved.efectivo_dejado_guardado = true;
  } else if (body.section === 'confirmar_cierre') saved.closure_complete = true;
  return {ok: true, json: async () => ({...saved, active_stage: current})};
};
const script = [...d.scripts].find(s => s.textContent.includes('function renderProgress()'));
assert(script);
w.eval(script.textContent);
const tick = () => new Promise(resolve => setImmediate(resolve));
const click = async selector => { const el = d.querySelector(selector); assert(el, selector); assert(!el.disabled, selector); el.click(); await tick(); await tick(); };
const fill = (name, value) => { const el = d.querySelector('[name="' + name + '"]'); assert(!el.disabled, name); el.value = value; el.dispatchEvent(new w.Event('input', {bubbles:true})); };
function visible(stage) {
  const panels = [...d.querySelectorAll('[data-stage-panel]')].filter(p => !p.hidden);
  assert.equal(panels.length, 1);
  assert.equal(panels[0].dataset.stagePanel, String(stage));
}
(async () => {
  await tick();
  assert.notEqual(d.querySelector('textarea[name="observaciones"]').value, 'None');
  if (input.mode === 'readonly') {
    visible(3);
    await click('[data-stage-target="2"]'); visible(2);
    assert(d.querySelector('[name="efectivo"]').disabled);
    assert.equal(d.activeElement.textContent, 'Operación');
    assert(!d.querySelector('#new-detailed-income').disabled);
    await click('#new-detailed-income');
    assert(d.getElementById('detailed-income-panel').hidden === false);
    assert(d.getElementById('detailed-expense-panel').hidden);
    assert.deepEqual(errors, []);
    dom.window.close(); return;
  }
  visible(1);
  assert.equal(d.getElementById('comparison-receipts-difference').textContent, 'Pendiente');
  fill('monto_inicial', '200');
  await click('#arqueo-open-confirm');
  await click('#arqueo-opening-submit');
  visible(2);
  assert.equal(d.activeElement.textContent, 'Operación');
  assert(d.querySelector('[name="efectivo"]').disabled);
  assert(d.querySelector('#arqueo-confirm-operation').disabled);
  assert.equal(d.querySelector('[data-receipt-view="egreso"]').getAttribute('aria-selected'), 'true');
  assert.deepEqual(
    [...d.querySelectorAll('.arqueo-channel-fields .canal-label')].map(label => label.textContent.trim()),
    ['POS / Tarjetas', 'Yape', 'Plin', 'Efectivo']
  );
  await click('#new-detailed-income');
  assert.equal(d.getElementById('detailed-income-panel').hidden, false);
  await click('#new-detailed-expense');
  assert.equal(d.getElementById('detailed-expense-panel').hidden, false);
  await click('[data-confirm-detail="egreso"]');
  assert(d.querySelector('[name="efectivo"]').disabled);
  await click('[data-confirm-detail="ingreso"]');
  assert(!d.querySelector('[name="efectivo"]').disabled);
  fill('efectivo', '490'); fill('venta_sistema', '320');
  await click('#arqueo-save-btn');
  assert.equal(d.getElementById('comparison-operational-status').textContent, 'Cuadrado');
  assert(!d.querySelector('#arqueo-confirm-operation').disabled);
  fill('efectivo', '500');
  await click('#arqueo-confirm-operation');
  visible(3);
  await click('[data-stage-target="2"]');
  visible(2);
  assert(d.querySelector('[name="efectivo"]').disabled);
  assert(!d.querySelector('#new-detailed-income').disabled);
  assert.equal(d.querySelector('[data-stage-step="2"] [data-stage-status]').textContent, 'Confirmada · Consultando');
  await click('[data-stage-target="3"]');
  fill('efectivo_entregado', '300'); fill('efectivo_dejado_caja_real', '200');
  await click('#arqueo-confirm-audit'); visible(4);
  for (const prefix of ['comparison', 'ticket-comparison']) {
    assert.equal(d.getElementById(prefix + '-operational-difference').textContent, 'S/ +10.00');
    assert.equal(d.getElementById(prefix + '-receipts-difference').textContent, 'S/ -10.00');
    assert.equal(d.getElementById(prefix + '-operational-status').textContent, 'Sobrante');
    assert.equal(d.getElementById(prefix + '-receipts-status').textContent, 'Faltante');
  }
  await click('#arqueo-image-btn'); await click('#arqueo-jpg-btn'); await click('#arqueo-copy-image-btn');
  assert.equal(copied.length, 1);
  assert(copied[0][0].data['image/png']);
  Object.defineProperty(w.navigator, 'clipboard', {value: undefined});
  await click('#arqueo-copy-image-btn');
  assert(downloads.some(x => x.name.endsWith('.jpg') && x.href.startsWith('data:image/jpeg')));
  assert(downloads.some(x => x.name.endsWith('.png') && x.href.startsWith('data:image/png')));
  await click('#arqueo-print-btn');
  for (const capture of captures) {
    assert(capture.includes('Diferencia con gastos vs. POS'));
    assert(capture.includes('Diferencia con ingresos por comprobantes vs. POS'));
    assert(capture.includes('S/ +10.00') && capture.includes('S/ -10.00'));
  }
  await click('#arqueo-confirm-close');
  assert(d.getElementById('arqueo-confirm-close').hidden);
  assert(requests.some(r => r.section === 'confirmar_cierre'));
  assert.deepEqual(errors, []);
  dom.window.close();
  console.log('DOM: four stages, focus, read-only, comparisons, PNG/JPG/copy fallback and ticket passed.');
})().catch(error => { console.error(error); dom.window.close(); process.exitCode = 1; });
