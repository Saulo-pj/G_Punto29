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
style.textContent = [
  fs.readFileSync('static/css/style.css', 'utf8'),
  fs.readFileSync('static/css/operational.css', 'utf8'),
  fs.readFileSync('static/css/design-system.css', 'utf8'),
].join('\n');
d.head.appendChild(style);
assert.deepEqual(cssErrors, [], 'CSS must parse without unclosed blocks');
assert([...d.querySelectorAll('link[rel="stylesheet"]')].some(link => link.href.includes('/static/css/design-system.css')));
assert(d.querySelector('#p29-icon-wallet'), 'Shared outline icons should be available on app pages');
assert(d.querySelector('.arqueo-more-actions'), 'Secondary report actions should be grouped');
assert(style.textContent.includes('width: min(760px, 100%)'), 'Movement modal should use the wider desktop layout');
assert(style.textContent.includes('minmax(260px, 1fr)'), 'Movement form should retain its two-column desktop grid');
assert(style.textContent.includes('position: sticky'), 'Movement actions should remain visible while scrolling');
assert(style.textContent.includes('border: 1px dashed'), 'Attachment drop zone should have a dashed border');
assert(style.textContent.includes('--p29-canvas: #f4eee1'), 'Shared design tokens should use the Punto 29 canvas color');
const errors = [], requests = [], downloads = [], captures = [];
let receiptPosts = 0;
w.addEventListener('error', e => errors.push(e.error));
w.HTMLDialogElement.prototype.showModal = function () { this.open = true; };
w.HTMLDialogElement.prototype.close = function () { this.open = false; };
w.HTMLMediaElement.prototype.play = function () { return Promise.resolve(); };
w.HTMLMediaElement.prototype.pause = function () {};
const cameraTracks = [];
let cameraRequests = 0;
Object.defineProperty(w.navigator, 'mediaDevices', {value: {
  getUserMedia: async constraints => {
    assert.equal(constraints.video.facingMode.ideal, 'environment');
    cameraRequests += 1;
    const track = {stopped: false, stop() { this.stopped = true; }};
    cameraTracks.push(track);
    return {getTracks: () => [track]};
  }
}, configurable: true});
w.HTMLAnchorElement.prototype.click = function () { downloads.push({name: this.download, href: this.href}); };
w.CSRF_TOKEN = 'test-token';
w.OPERATION_DATE = '2026-09-16';
w.confirm = () => true;
const copied = [];
w.ClipboardItem = class { constructor(data) { this.data = data; } };
Object.defineProperty(w.navigator, 'clipboard', {value: {write: async items => copied.push(items)}, configurable: true});
w.print = () => captures.push(d.body.classList.contains('print-cash-label')
  ? d.getElementById('cash-delivery-label').textContent
  : d.getElementById('arqueo-ticket-preview').textContent);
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
  if (!init.method || init.method === 'GET') {
    if (String(url).includes('/api/arqueo/catalogos')) {
      return {ok: true, json: async () => ({ok: true, items: [
        {id: 1, label: 'Proveedor Uno', doc_numero: '12345678'}
      ]})};
    }
    return {ok: true, json: async () => ({ok: true, ...saved, items: [
      {id: 1, tipo_movimiento: 'egreso', estado: 'activo', concepto: 'Gasto', importe: 30,
        proveedor: 'Proveedor Uno', proveedor_doc: '12345678', destino: 'Cocina'},
      {id: 2, tipo_movimiento: 'ingreso', estado: 'activo', concepto: 'Consumo', importe: 310}
    ]})};
  }
  if (String(url).includes('/api/arqueo/catalogos')) {
    const body = JSON.parse(init.body);
    return {ok: true, json: async () => ({ok: true, item: {
      id: 2, label: body.nombre, doc_numero: body.doc_numero
    }})};
  }
  if (String(url).includes('/api/arqueo/comprobantes') && init.method === 'POST') {
    receiptPosts += 1;
    assert(init.body.get('adjunto'), 'Captured photo must be included in the background upload');
    return {ok: true, json: async () => ({ok: true, channels: {}})};
  }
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
  assert(d.querySelector('#receipt-camera-dialog'));
  assert.equal(d.querySelector('#receipt-camera-input'), null, 'Camera capture must not open the file picker');
  assert(d.querySelector('#receipt-file-select.p29-upload-picker'));
  assert(d.querySelector('#arqueo-image-btn.p29-download-button'));
  assert(d.querySelector('.arqueo-export-options [data-report-type="arqueos"].p29-download-button'));
  assert(d.querySelector('.arqueo-export-options [data-report-type="comprobantes"].p29-download-button'));
  const exportMenu = d.querySelector('.arqueo-export-menu');
  const moreActions = d.querySelector('.arqueo-more-actions');
  exportMenu.open = true;
  d.body.dispatchEvent(new w.MouseEvent('click', {bubbles: true}));
  assert.equal(exportMenu.open, false, 'Clicking outside should close the export menu');
  exportMenu.open = true;
  d.querySelector('[data-report-type="arqueos"]').click();
  assert.equal(exportMenu.open, false, 'Choosing a report type should close the export menu');
  assert.equal(d.querySelector('#arqueo-report-modal select[name="tipo"]').value, 'arqueos');
  assert(d.querySelector('#arqueo-report-modal').open, 'Choosing a report type should open its dialog');
  d.querySelector('#arqueo-report-modal').close();
  moreActions.open = true;
  const escape = new w.KeyboardEvent('keydown', {key: 'Escape', bubbles: true, cancelable: true});
  d.body.dispatchEvent(escape);
  assert.equal(moreActions.open, false, 'Escape should close the secondary actions menu');
  assert(escape.defaultPrevented, 'Closing a menu with Escape should consume the key');
  Object.defineProperty(d.querySelector('#receipt-camera-video'), 'videoWidth', {value: 640});
  Object.defineProperty(d.querySelector('#receipt-camera-video'), 'videoHeight', {value: 480});
  w.HTMLCanvasElement.prototype.getContext = function () { return {drawImage() {}}; };
  w.HTMLCanvasElement.prototype.toBlob = function (callback, type) {
    callback(new w.Blob(['photo'], {type}));
  };
  await click('#receipt-camera-select');
  assert.equal(cameraRequests, 1, 'Taking a photo should request camera access');
  assert(d.querySelector('#receipt-camera-dialog').open);
  await click('#receipt-camera-capture');
  assert.equal(cameraTracks[0].stopped, true, 'Capturing a photo should release the camera');
  assert.match(d.querySelector('#receipt-file-name').textContent, /^comprobante-/);
  await click('#receipt-file-remove');
  if (input.mode === 'locked-other-stage') {
    visible(2);
    assert(!d.querySelector('#add-detailed-expense').disabled);
    assert(!d.querySelector('#add-detailed-income').disabled);
    await click('#add-detailed-income');
    const help = d.getElementById('receipt-edit-lock-help');
    assert(!help.hidden);
    assert.match(help.textContent, /Apertura/);
    assert(!d.getElementById('arqueo-comprobante-modal').open);
    assert.deepEqual(errors, []);
    dom.window.close(); return;
  }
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
  const historicalExpenses = d.querySelector('#gastos-list');
  if (historicalExpenses && !historicalExpenses.querySelector('.gasto-item')) {
    assert(historicalExpenses.closest('fieldset').hidden, 'Empty historical expenses should not take up space');
  }
  assert.equal(d.getElementById('comparison-receipts-difference').textContent, 'Pendiente');
  fill('monto_inicial', '200');
  await click('#arqueo-open-confirm');
  await click('#arqueo-opening-submit');
  visible(2);
  assert.equal(d.activeElement.textContent, 'Operación');
  assert(d.querySelector('[name="efectivo"]').disabled);
  assert(d.querySelector('#arqueo-confirm-operation').disabled);
  assert.equal(d.querySelector('[data-receipt-view="egreso"]').getAttribute('aria-selected'), 'true');
  assert(d.querySelector('#new-detailed-expense').classList.contains('is-active'));
  assert.deepEqual(
    [...d.querySelectorAll('.arqueo-channel-fields .canal-label')].map(label => label.textContent.trim()),
    ['POS / Tarjetas', 'Yape', 'Plin', 'Efectivo']
  );
  await click('#new-detailed-income');
  assert.equal(d.getElementById('detailed-income-panel').hidden, false);
  assert(d.querySelector('#new-detailed-income').classList.contains('is-active'));
  const incomeTable = d.querySelector('#detailed-income-panel .arqueo-detail-table-wrap');
  const registerIncome = d.querySelector('#add-detailed-income');
  assert(incomeTable.compareDocumentPosition(registerIncome) & w.Node.DOCUMENT_POSITION_FOLLOWING);
  const incomeTotal = d.getElementById('receipt-total-ingresos');
  assert(registerIncome.compareDocumentPosition(incomeTotal) & w.Node.DOCUMENT_POSITION_FOLLOWING);
  assert.equal(incomeTotal.textContent, 'S/ 310.00');
  await click('#add-detailed-income');
  assert(d.getElementById('arqueo-comprobante-modal').open, 'Register income should open the entry form');
  assert.equal(d.activeElement.id, 'comprobante-concept', 'Opening a movement should focus Concept');
  assert(d.querySelector('#arqueo-comprobante-form').classList.contains('is-income'));
  assert(d.querySelector('.comprobante-income-fields').hidden === false);
  assert(d.querySelector('.comprobante-expense-fields').hidden);
  assert.equal(d.querySelector('[name="concepto"]').maxLength, 80);
  assert.equal(d.querySelector('[name="importe"]').maxLength, 10);
  assert.equal(d.querySelector('[name="proveedor_nombre"]').maxLength, 100);
  assert.equal(d.querySelector('[name="destino_nombre"]').maxLength, 60);
  assert.equal(d.querySelector('[name="numero_operacion"]').maxLength, 25);
  assert(d.querySelectorAll('.comprobante-payment-methods img').length >= 4);
  assert(d.querySelector('#receipt-camera-select svg'));
  assert(d.querySelector('#receipt-file-select svg'));
  assert.match(d.getElementById('receipt-drop-zone').textContent, /Ctrl \+ V o arrastra/);
  const amountInput = d.querySelector('[name="importe"]');
  assert.equal(amountInput.type, 'text', 'Text input must enforce the configured maxlength');
  amountInput.value = '999999.999';
  amountInput.dispatchEvent(new w.Event('input', {bubbles: true}));
  assert.equal(amountInput.value, '999999.999');
  assert(!amountInput.checkValidity(), 'Amount must have at most 2 decimal places');
  amountInput.value = '999999.99';
  amountInput.dispatchEvent(new w.Event('input', {bubbles: true}));
  assert(amountInput.checkValidity());
  amountInput.value = '0';
  amountInput.dispatchEvent(new w.Event('input', {bubbles: true}));
  assert(!amountInput.checkValidity(), 'Amount must be positive');
  amountInput.value = '.5';
  amountInput.dispatchEvent(new w.Event('input', {bubbles: true}));
  assert.equal(amountInput.value, '0.5');
  assert(amountInput.checkValidity());
  amountInput.value = '-10';
  amountInput.dispatchEvent(new w.Event('input', {bubbles: true}));
  assert.equal(amountInput.value, '-10');
  assert(!amountInput.checkValidity(), 'Negative amounts must not be silently converted');
  const enterOnConcept = new w.KeyboardEvent('keydown', {key: 'Enter', bubbles: true, cancelable: true});
  d.getElementById('comprobante-concept').dispatchEvent(enterOnConcept);
  assert(enterOnConcept.defaultPrevented, 'Enter in a field should not submit the form');
  const enterOnSubmit = new w.KeyboardEvent('keydown', {key: 'Enter', bubbles: true, cancelable: true});
  d.querySelector('#arqueo-comprobante-form [type="submit"]').dispatchEvent(enterOnSubmit);
  assert(!enterOnSubmit.defaultPrevented, 'Enter on the final action should remain available');
  amountInput.value = '25';
  amountInput.dispatchEvent(new w.Event('input', {bubbles: true}));
  fill('concepto', 'Foto recibo');
  await click('#receipt-camera-select');
  await click('#receipt-camera-capture');
  let finishCompression;
  w.comprimirImagen = file => new Promise(resolve => { finishCompression = () => resolve(file); });
  d.querySelector('#arqueo-comprobante-form').dispatchEvent(new w.Event('submit', {bubbles: true, cancelable: true}));
  assert.equal(d.getElementById('arqueo-comprobante-modal').open, false,
    'The form should close while image optimization runs');
  assert.match(d.getElementById('arqueo-save-status').textContent, /segundo plano/);
  assert.equal(receiptPosts, 0, 'Upload should wait for background optimization');
  await tick();
  assert.equal(typeof finishCompression, 'function', 'Image optimization should start asynchronously');
  assert(d.querySelector('[data-confirm-detail="ingreso"]').disabled,
    'Detailed closure must wait until the background upload finishes');
  finishCompression();
  for (let attempt = 0; attempt < 8 && d.getElementById('arqueo-save-status').textContent !== 'Movimiento guardado.'; attempt += 1) await tick();
  assert.equal(receiptPosts, 1);
  assert.equal(d.getElementById('arqueo-save-status').textContent, 'Movimiento guardado.');
  assert.deepEqual(errors, []);
  await click('#new-detailed-expense');
  assert.equal(d.getElementById('detailed-expense-panel').hidden, false);
  const expenseTable = d.querySelector('#detailed-expense-panel .arqueo-detail-table-wrap');
  const registerExpense = d.querySelector('#add-detailed-expense');
  assert(expenseTable.compareDocumentPosition(registerExpense) & w.Node.DOCUMENT_POSITION_FOLLOWING);
  const expenseTotal = d.getElementById('receipt-total-egresos');
  assert(registerExpense.compareDocumentPosition(expenseTotal) & w.Node.DOCUMENT_POSITION_FOLLOWING);
  assert.equal(expenseTotal.textContent, 'S/ 30.00');
  await click('#add-detailed-expense');
  assert(d.getElementById('arqueo-comprobante-modal').open, 'New expense should open the entry form');
  assert(d.querySelector('.comprobante-expense-fields').hidden === false);
  assert(d.querySelector('.comprobante-income-fields').hidden);
  const providerInput = d.getElementById('comprobante-provider');
  const providerDocInput = d.getElementById('comprobante-provider-doc');
  providerDocInput.value = 'abc12345678901x';
  providerDocInput.dispatchEvent(new w.Event('input', {bubbles: true}));
  assert.equal(providerDocInput.value, '12345678901', 'Provider document input should keep digits only');
  const destinationInput = d.getElementById('comprobante-destination');
  destinationInput.value = 'X'.repeat(26);
  destinationInput.dispatchEvent(new w.Event('input', {bubbles: true}));
  assert(!d.getElementById('comprobante-destination-warning').hidden);
  destinationInput.value = 'Texto con palabras';
  destinationInput.dispatchEvent(new w.Event('input', {bubbles: true}));
  assert(d.getElementById('comprobante-destination-warning').hidden);
  destinationInput.value = '';
  destinationInput.dataset.manualEntry = 'false';
  const operationInput = d.querySelector('[name="numero_operacion"]');
  operationInput.value = 'B001-0004521';
  operationInput.dispatchEvent(new w.Event('input', {bubbles: true}));
  assert(operationInput.checkValidity());
  operationInput.value = 'texto no válido';
  operationInput.dispatchEvent(new w.Event('input', {bubbles: true}));
  assert(!operationInput.checkValidity());
  operationInput.value = 'OP-98451230';
  operationInput.dispatchEvent(new w.Event('input', {bubbles: true}));
  assert(operationInput.checkValidity());
  providerInput.focus();
  providerInput.value = 'Proveedor';
  providerInput.dispatchEvent(new w.Event('input', {bubbles: true}));
  await tick(); await tick();
  const suggestions = d.getElementById('comprobante-provider-suggestions');
  assert(!suggestions.hidden);
  assert.match(suggestions.textContent, /Proveedor Uno — 12345678/);
  providerInput.dispatchEvent(new w.KeyboardEvent('keydown', {key: 'ArrowDown', bubbles: true, cancelable: true}));
  providerInput.dispatchEvent(new w.KeyboardEvent('keydown', {key: 'Enter', bubbles: true, cancelable: true}));
  assert.equal(d.getElementById('comprobante-provider-doc').value, '12345678');
  assert.equal(d.getElementById('comprobante-destination').value, 'Cocina');
  providerInput.focus();
  providerInput.value = 'Proveedor';
  providerInput.dispatchEvent(new w.Event('input', {bubbles: true}));
  await tick(); await tick();
  assert(!suggestions.hidden);
  providerInput.dispatchEvent(new w.KeyboardEvent('keydown', {key: 'Escape', bubbles: true, cancelable: true}));
  assert(suggestions.hidden, 'Escape should close provider suggestions without closing the movement form');

  await click('#show-new-provider');
  assert(d.getElementById('new-provider-dialog').open);
  assert.equal(d.getElementById('new-provider-name').maxLength, 100);
  assert.equal(d.getElementById('new-provider-doc').maxLength, 11);
  d.getElementById('new-provider-name').value = 'Proveedor Nuevo';
  d.getElementById('new-provider-doc').value = '87654321';
  await click('#save-new-provider');
  assert(d.getElementById('arqueo-comprobante-modal').open, 'Saving a provider must keep the movement form open');
  assert.equal(providerInput.value, 'Proveedor Nuevo');
  assert.equal(d.getElementById('comprobante-provider-doc').value, '87654321');

  const paste = new w.Event('paste', {bubbles: true, cancelable: true});
  Object.defineProperty(paste, 'clipboardData', {value: {items: [{
    kind: 'file', type: 'image/png',
    getAsFile: () => new w.File(['image'], 'clipboard.png', {type: 'image/png'})
  }]}});
  d.getElementById('arqueo-comprobante-form').dispatchEvent(paste);
  assert(paste.defaultPrevented);
  assert(!d.getElementById('receipt-file-preview').hidden);
  assert.match(d.getElementById('receipt-file-name').textContent, /^captura-portapapeles-/);
  await click('#receipt-file-remove');
  assert(d.getElementById('receipt-file-preview').hidden);
  const dropZone = d.getElementById('receipt-drop-zone');
  const dragOver = new w.Event('dragover', {bubbles: true, cancelable: true});
  Object.defineProperty(dragOver, 'dataTransfer', {value: {dropEffect: 'none'}});
  dropZone.dispatchEvent(dragOver);
  assert(dragOver.defaultPrevented);
  assert(dropZone.classList.contains('is-dragging'));
  const drop = new w.Event('drop', {bubbles: true, cancelable: true});
  Object.defineProperty(drop, 'dataTransfer', {value: {
    files: [new w.File(['drop'], 'dropped.png', {type: 'image/png'})]
  }});
  dropZone.dispatchEvent(drop);
  assert(drop.defaultPrevented);
  assert(!d.getElementById('receipt-file-preview').hidden);
  assert.equal(d.getElementById('receipt-file-name').textContent, 'dropped.png');
  await click('#receipt-file-remove');
  const operationField = d.querySelector('.comprobante-operation-field');
  d.querySelector('[name="medio_pago"][value="yape"]').click();
  assert(operationField.classList.contains('is-highlighted'));
  await click('[data-close-comprobante-modal]');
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
  await click('#cash-label-print-btn');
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
  const ticketCaptures = captures.filter(capture => capture.includes('Diferencia con gastos vs. POS'));
  for (const capture of ticketCaptures) {
    assert(capture.includes('Diferencia con gastos vs. POS'));
    assert(capture.includes('Diferencia con ingresos por comprobantes vs. POS'));
    assert(capture.includes('S/ +10.00') && capture.includes('S/ -10.00'));
    assert(capture.includes('Total efectivo contado'));
    assert(capture.includes('Efectivo a entregar (recomendado)'));
    assert(capture.includes('Efectivo entregado (real)'));
    assert(capture.includes('Efectivo dejado en caja (recomendado)'));
    assert(capture.includes('Efectivo dejado en caja (real)'));
  }
  const cashLabelCapture = captures.find(capture => capture.includes('RÓTULO DE ENTREGA DE EFECTIVO'));
  assert(cashLabelCapture.includes('Total efectivo contado'));
  assert(cashLabelCapture.includes('Efectivo a entregar (recomendado)'));
  assert(cashLabelCapture.includes('Efectivo entregado (real)'));
  assert(cashLabelCapture.includes('Efectivo dejado en caja (recomendado)'));
  assert(cashLabelCapture.includes('Efectivo dejado en caja (real)'));
  await click('#arqueo-confirm-close');
  assert(d.getElementById('arqueo-confirm-close').hidden);
  assert(requests.some(r => r.section === 'confirmar_cierre'));
  assert.deepEqual(errors, []);
  dom.window.close();
  console.log('DOM: four stages, focus, read-only, comparisons, PNG/JPG/copy fallback and ticket passed.');
})().catch(error => { console.error(error); dom.window.close(); process.exitCode = 1; });
