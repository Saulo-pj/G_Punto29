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
const thermalCss = fs.readFileSync('static/css/thermal-tickets.css', 'utf8');
style.textContent = [
  fs.readFileSync('static/css/style.css', 'utf8'),
  fs.readFileSync('static/css/operational.css', 'utf8'),
  fs.readFileSync('static/css/design-system.css', 'utf8'),
  fs.readFileSync('static/css/quick-capture.css', 'utf8'),
  thermalCss,
  fs.readFileSync('static/css/arqueo-image.css', 'utf8'),
].join('\n');
d.head.appendChild(style);
assert.deepEqual(cssErrors, [], 'CSS must parse without unclosed blocks');
assert([...d.querySelectorAll('link[rel="stylesheet"]')].some(link => link.href.includes('/static/css/design-system.css')));
assert(d.querySelector('#p29-icon-wallet'), 'Shared outline icons should be available on app pages');
assert.equal(d.querySelector('#receipt-camera-link').textContent.trim(), 'Vincular Cámara');
assert(!d.querySelector('.comprobante-upload-actions #receipt-camera-link'));
assert(d.querySelector('.arqueo-more-actions'), 'Secondary report actions should be grouped');
assert(style.textContent.includes('.arqueo-page .arqueo-step-dot'), 'The stepper should use its single inline marker');
assert(!style.textContent.includes('.arqueo-stage-tab::before'), 'The stepper should not render a duplicate marker');
assert(d.querySelector('#arqueo-save-btn.p29-save-motion'), 'The main save action should use the animated Punto 29 control');
assert(d.querySelector('[data-confirm-detail="egreso"].p29-save-motion'), 'Expense closure should use the animated save control');
assert(d.querySelector('#arqueo-comprobante-form button[type="submit"].p29-save-motion'));
assert(!d.querySelector('#arqueo-comprobante-form button[type="submit"] kbd'), 'The save button should not duplicate the shortcut hint');
assert(style.textContent.includes('.p29-select-trigger'), 'Arqueo dropdowns should use the Punto 29 custom control');
assert(style.textContent.includes('.comprobante-payment-methods label[hidden]'), 'Hidden payment methods must stay hidden despite payment label styles');
assert(!style.textContent.includes('width: min(760px, 100%)'), 'Movement entry must not use a floating modal width');
assert(style.textContent.includes('background: #fbf8f1'), 'Custom dropdowns should use the Punto 29 cream palette');
assert(style.textContent.includes('border: 1px dashed'), 'Attachment drop zone should have a dashed border');
assert(style.textContent.includes('--p29-canvas: #f4eee1'), 'Shared design tokens should use the Punto 29 canvas color');
const errors = [], requests = [], downloads = [], captures = [];
let receiptPosts = 0;
let localFirstFlushedBeforeClose = false;
let cashCleanEvents = 0;
w.addEventListener('p29-cash-clean', () => { cashCleanEvents += 1; });
w.addEventListener('error', e => errors.push(e.error));
w.HTMLElement.prototype.scrollIntoView = function () {};
w.HTMLDialogElement.prototype.showModal = function () { this.open = true; };
w.HTMLDialogElement.prototype.close = function () { this.open = false; };
w.HTMLMediaElement.prototype.play = function () { return Promise.resolve(); };
w.HTMLMediaElement.prototype.pause = function () {};
let previewIndex = 0;
w.URL.createObjectURL = () => 'blob:test-' + (++previewIndex);
w.URL.revokeObjectURL = () => {};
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
const copiedCodes = [];
w.ClipboardItem = class { constructor(data) { this.data = data; } };
Object.defineProperty(w.navigator, 'clipboard', {value: {
  write: async items => copied.push(items),
  writeText: async text => copiedCodes.push(text)
}, configurable: true});
w.print = () => {
  assert(d.body.classList.contains('thermal-printing'));
  const root = d.getElementById('thermal-print-root');
  assert.equal(root.parentNode, d.body, 'Print content must be outside the web layout');
  assert.equal(root.children.length, 1, 'Only one thermal document may print');
  captures.push(root.textContent);
  w.dispatchEvent(new w.Event('afterprint'));
  assert.equal(d.getElementById('thermal-print-root'), null);
};
w.html2canvas = async node => {
  assert.equal(node.id, 'arqueo-image-preview');
  assert.equal(node.style.width, '600px');
  assert(!node.classList.contains('ticket-80mm'));
  assert(node.querySelector('.ticket-logo'));
  assert(node.querySelector('.ticket-cash-delivery'));
  assert(node.querySelector('.ticket-cash-left'));
  assert.equal(node.querySelectorAll('.ticket-comparison-table tbody tr').length, 2);
  assert.equal(node.querySelectorAll('.ticket-cash-grid > .ticket-cash-matrix').length, 2);
  assert.equal(node.querySelector('[data-ticket-source="ticket-total-medios"]').textContent,
    d.getElementById('ticket-total-medios').textContent);
  captures.push(node.textContent);
  return {toDataURL: type => 'data:' + type + ';base64,AA==', toBlob: cb => cb(new w.Blob())};
};
let current = Number(input.active_stage || 1);
let saved = {
  ok: true, locked_fields: [], gastos: [], logs: [], venta_sistema_guardada: false,
  egresos_detallados_confirmados: false, ingresos_detallados_confirmados: false
};
if (input.mode === 'resume-operation') {
  saved = {
    ...saved,
    locked_fields: ['efectivo', 'venta_sistema'],
    venta_sistema_guardada: true,
    egresos_detallados_confirmados: true,
    ingresos_detallados_confirmados: true,
    seccion_1_guardada: false,
  };
}
w.fetch = async (url, init = {}) => {
  if (!init.method || init.method === 'GET') {
    if (String(url).includes('/api/arqueo/catalogos')) {
      return {ok: true, json: async () => ({ok: true, items: [
        {id: 1, label: 'Proveedor Uno', doc_numero: '12345678'}
      ]})};
    }
    return {ok: true, json: async () => ({
      ok: true, ...saved,
      egresos_detallados_listos: Boolean(saved.egresos_detallados_confirmados),
      ingresos_detallados_listos: Boolean(saved.ingresos_detallados_confirmados),
      items: [
      {id: 1, tipo_movimiento: 'egreso', estado: 'activo', concepto: 'Gasto', importe: 30,
        proveedor: 'Proveedor Uno', proveedor_doc: '12345678', destino: 'Cocina'},
      {id: 2, tipo_movimiento: 'ingreso', estado: 'activo', concepto: 'Consumo', importe: 310,
        comprobante_url: 'https://files.test/income.jpg'}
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
    if (init.body.get('tipo_movimiento') === 'ingreso') {
      assert(init.body.get('adjunto'), 'Captured photo must be included in the background upload');
    } else {
      assert.equal(JSON.parse(init.body.get('line_items_json')).length, 2,
        'Expense rows must be sent in the comprobante payload');
    }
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
  } else if (body.section === 'confirmar_cierre') {
    assert(localFirstFlushedBeforeClose, 'Pending local changes must sync before the cash close is confirmed');
    saved.closure_complete = true;
  }
  return {ok: true, json: async () => ({...saved, active_stage: current})};
};
const cashLocalFirst = {
  rows: async () => [],
  flush: async scope => {
    assert.equal(typeof scope, 'function', 'Cash stage actions must flush only their operation scope');
    assert(scope({date: '2026-09-16', url: '/arqueo?sede=2&turno=NOCHE'}));
    assert(scope({date: '2026-09-16', url: '/api/arqueo/comprobantes?sede=2&turno=NOCHE'}));
    assert(!scope({date: '2026-09-16', url: '/checklist'}));
    assert(!scope({date: '2026-09-16', url: '/arqueo?sede=3&turno=NOCHE'}));
    localFirstFlushedBeforeClose = true;
  }
};
const script = [...d.scripts].find(s => s.textContent.includes('function renderProgress()'));
assert(script);
w.eval(script.textContent);
assert.equal(d.querySelectorAll('select').length, 0, 'Arqueo must not render native select menus');
assert.equal(d.querySelectorAll('datalist, input[list]').length, 0, 'Concept suggestions must use custom comboboxes');
assert(d.getElementById('arqueo-comprobante-editor-slot').compareDocumentPosition(d.querySelector('.arqueo-pos-section')) & w.Node.DOCUMENT_POSITION_FOLLOWING, 'Quick capture must precede POS sales');
assert(d.getElementById('arqueo-comprobante-editor').hidden, 'The inline movement editor should stay closed before Operation is active');
assert.equal(d.querySelectorAll('[data-stage-status]').length, 0, 'The timeline should not repeat step-status labels');
assert(style.textContent.includes('.arqueo-page .arqueo-progress { display:flex;'), 'The stage timeline should remain horizontal');
const ticket = d.getElementById('arqueo-ticket-preview');
assert(ticket.classList.contains('ticket-80mm'));
assert(ticket.textContent.includes('Tarjeta'));
assert(ticket.textContent.includes('EFECTIVO A ENTREGAR'));
assert(ticket.textContent.includes('EFECTIVO EN CAJA'));
assert(ticket.textContent.includes('Resp:'));
assert(style.textContent.includes('size: 80mm auto; margin: 0'));
assert(style.textContent.includes('body.thermal-printing > :not(#thermal-print-root)'));
assert(thermalCss.includes('width:72mm') && thermalCss.includes('padding:1.5mm') && thermalCss.includes('margin:0 auto'));
assert(thermalCss.includes('Poppins,sans-serif') &&
  thermalCss.includes('font-variant-numeric:tabular-nums'));
assert(!thermalCss.includes('Courier New') && !thermalCss.includes('text-slate-'));
assert(d.querySelector('#cash-delivery-label.ticket-80mm'));
assert(!d.querySelector('#cash-delivery-label [style]'));
assert(style.textContent.includes('#arqueo-image-preview .ticket-cash-grid {'));
assert(style.textContent.includes('#arqueo-image-preview .ticket-comparison-table {'));
assert(!ticket.querySelector('img'));
assert(ticket.textContent.includes('Gastos Operativos'));
assert(d.querySelector('#arqueo-comprobante-form').noValidate,
  'The custom submit handler must validate active fields, not hidden summary inputs');
assert(d.getElementById('receipt-camera-link'), 'The mobile pairing action must exist in the rendered page');
const tick = () => new Promise(resolve => setImmediate(resolve));
const click = async selector => {
  const el = d.querySelector(selector);
  assert(el, selector);
  const stagePanel = d.querySelector('[data-stage-panel]:not([hidden])');
  assert(!el.disabled, selector + ' is disabled; stage=' +
    (stagePanel ? stagePanel.dataset.stagePanel : 'none') +
    ', editorHidden=' + d.getElementById('arqueo-comprobante-editor').hidden +
    ', movement=' + d.getElementById('comprobante-movement-type').value);
  el.click(); await tick(); await tick();
};
const fill = (name, value) => { const el = d.querySelector('[name="' + name + '"]'); assert(!el.disabled, name); el.value = value; el.dispatchEvent(new w.Event('input', {bubbles:true})); };
function visible(stage) {
  const panels = [...d.querySelectorAll('[data-stage-panel]')].filter(p => !p.hidden);
  assert.equal(panels.length, 1);
  assert.equal(panels[0].dataset.stagePanel, String(stage));
}

(async () => {
  await tick();
  if (input.mode === 'resume-operation') {
    visible(2);
    const continueButton = d.getElementById('arqueo-confirm-operation');
    assert(!continueButton.hidden);
    assert(!continueButton.disabled, 'A complete, persisted Operation must remain actionable after reload');
    await click('#arqueo-confirm-operation');
    for (let attempt = 0; attempt < 20 && !requests.some(request => request.section === 'confirmar_operacion'); attempt++) {
      await new Promise(resolve => setTimeout(resolve, 1));
    }
    assert(requests.some(request => request.section === 'confirmar_operacion'));
    visible(3);
    assert.deepEqual(errors, []);
    dom.window.close();
    return;
  }
  const savedPhotoLink = d.querySelector('#quick-ledger-body a[aria-label="Ver foto o adjunto del comprobante"]');
  assert(savedPhotoLink && savedPhotoLink.textContent === 'Ver foto',
    'Movements with evidence must expose a working Ver foto link');
  assert.equal(savedPhotoLink.target, '_blank');
  const shortcutGuide = d.getElementById('arqueo-shortcuts-guide');
  await click('#arqueo-shortcuts-hide-session');
  assert.equal(w.sessionStorage.getItem('punto29.arqueo.shortcuts.hidden.v1:session'), 'test-token');
  assert(shortcutGuide.hidden, 'The guide should be hideable for this session');
  assert(!d.getElementById('arqueo-shortcuts-reopen').hidden);
  await click('#arqueo-shortcuts-reopen');
  assert(!shortcutGuide.hidden, 'The guide should be reopenable');
  await click('#arqueo-shortcuts-hide-device');
  assert.equal(w.localStorage.getItem('punto29.arqueo.shortcuts.hidden.v1'), '1');
  await click('#arqueo-shortcuts-reopen');
  assert.equal(w.localStorage.getItem('punto29.arqueo.shortcuts.hidden.v1'), null);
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
  assert.equal(d.querySelector('#arqueo-report-modal [data-p29-select-value][name="tipo"]').value, 'arqueos');
  assert(d.querySelector('#arqueo-report-modal').open, 'Choosing a report type should open its dialog');
  d.querySelector('#arqueo-report-modal').close();
  moreActions.open = true;
  const escape = new w.KeyboardEvent('keydown', {key: 'Escape', bubbles: true, cancelable: true});
  d.body.dispatchEvent(escape);
  assert.equal(moreActions.open, false, 'Escape should close the secondary actions menu');
  assert(escape.defaultPrevented, 'Closing a menu with Escape should consume the key');
  if (input.mode === 'locked-other-stage') {
    visible(2);
    assert(!d.querySelector('#add-detailed-expense').disabled);
    assert(!d.querySelector('#add-detailed-income').disabled);
    await click('#add-detailed-income');
    const help = d.getElementById('receipt-edit-lock-help');
    assert(!help.hidden);
    assert.match(help.textContent, /Apertura/);
    assert(d.getElementById('arqueo-comprobante-editor').hidden);
    assert.deepEqual(errors, []);
    dom.window.close(); return;
  }
  if (input.mode === 'readonly') {
    visible(3);
    await click('[data-stage-target="2"]'); visible(2);
    assert(d.querySelector('[name="efectivo"]').disabled);
    assert.equal(d.activeElement.textContent, 'Operación');
    assert(!d.querySelector('[data-edit-stage="2"]').hidden,
      'A confirmed stage remains explicitly editable until final closure');
    assert(d.querySelector('[data-stage-panel="2"] [data-readonly-notice]').hidden,
      'An open cash closure must not show a read-only notice');
    assert(d.getElementById('arqueo-comprobante-editor').hidden, 'The movement editor should stay closed for read-only access');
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
  assert(!d.getElementById('arqueo-comprobante-editor').hidden, 'Entering Operation should expand the expense editor: ' +
    JSON.stringify({help: d.getElementById('receipt-edit-lock-help').textContent, stage: d.querySelector('[data-stage-step="2"]').className}));
  assert(d.querySelector('#expense-grid-rows tr'), 'The default expense editor should start with an editable row');
  assert(d.querySelector('[name="efectivo"]').disabled);
  assert(!d.querySelector('#arqueo-confirm-operation').disabled,
    'Continue should stay enabled while its click performs validation');
  await click('#arqueo-confirm-operation');
  assert.match(d.querySelector('#arqueo-validation-error').textContent, /Confirma los comprobantes detallados/);
  assert.equal(d.activeElement, d.querySelector('[data-confirm-detail="egreso"]'),
    'A failed validation should focus the first pending operation');
  assert.equal(d.querySelector('[data-receipt-view="egreso"]').getAttribute('aria-selected'), 'true');
  assert(d.querySelector('#new-detailed-expense').classList.contains('is-active'));
  assert.deepEqual(
    [...d.querySelectorAll('.arqueo-channel-fields .canal-label')].map(label => label.textContent.trim()),
    ['Tarjeta', 'Yape', 'Plin', 'Efectivo contado']
  );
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
  assert(!d.getElementById('arqueo-comprobante-editor').hidden, 'Register income should reveal the inline entry form');
  assert.equal(d.activeElement.className, 'income-line-concept', 'Opening a movement should focus the first quick-entry concept');
  const receiptType = d.querySelector('.income-line-receipt-type');
  const receiptTypeControl = receiptType.closest('.p29-select');
  const receiptTypeTrigger = receiptTypeControl.querySelector('[data-p29-select-trigger]');
  const activeStagePanel = d.querySelector('[data-stage-panel]:not([hidden])');
  assert(!receiptTypeTrigger.disabled, 'Income receipt type is disabled after opening: ' +
    JSON.stringify({closed: saved.ingresos_detallados_confirmados, stage: current, editing: activeStagePanel && activeStagePanel.dataset.stagePanel}));
  assert.equal(receiptTypeTrigger.getAttribute('role'), 'combobox');
  receiptTypeTrigger.click();
  assert(!receiptTypeControl.querySelector('[role="listbox"]').hidden);
  const invoiceOption = [...receiptTypeControl.querySelectorAll('[role="option"]')]
    .find(option => option.textContent === 'Factura');
  invoiceOption.click();
  assert.equal(receiptType.value, 'Factura');
  assert.equal(receiptTypeTrigger.querySelector('.p29-select-label').textContent, 'Factura');
  const receiptChoices = [...receiptTypeControl.querySelectorAll('[role="option"]')].map(option => option.textContent);
  assert(receiptChoices.includes('Documento interno'), 'Income receipts should include Documento interno');
  receiptTypeTrigger.focus();
  receiptTypeTrigger.dispatchEvent(new w.KeyboardEvent('keydown', {key: 'Enter', bubbles: true, cancelable: true}));
  d.activeElement.dispatchEvent(new w.KeyboardEvent('keydown', {key: 'ArrowUp', bubbles: true, cancelable: true}));
  d.activeElement.dispatchEvent(new w.KeyboardEvent('keydown', {key: 'ArrowUp', bubbles: true, cancelable: true}));
  d.activeElement.dispatchEvent(new w.KeyboardEvent('keydown', {key: 'Enter', bubbles: true, cancelable: true}));
  assert.equal(receiptType.value, 'Nota de Venta');
  assert.equal(d.activeElement.className, 'income-line-series', 'Enter on a receipt choice should advance to series');
  assert(d.querySelector('#arqueo-comprobante-form').classList.contains('is-income'));
  assert(d.querySelector('.comprobante-income-fields').hidden === false);
  assert(d.querySelector('.comprobante-expense-fields').hidden);
  assert.equal(d.querySelector('[name="concepto"]').maxLength, 160);
  assert.equal(d.querySelector('[name="importe"]').maxLength, 10);
  assert.deepEqual(
    [...d.querySelectorAll('.income-entry-grid thead th')].map(cell => cell.textContent.trim()),
    ['#', 'Concepto', 'Importe', 'Tipo de comprobante', 'Serie - Correlativo',
      'DNI / RUC cliente', 'Medio de pago', 'N° operación', 'Foto / Adjunto', 'Acción']
  );
  assert(!d.querySelector('.income-entry-grid').textContent.includes('Canal de venta'));
  const firstIncomeRow = d.querySelector('#income-grid-rows tr');
  const firstSeries = firstIncomeRow.querySelector('.income-line-series');
  firstSeries.value = 'B001-000045';
  firstSeries.dispatchEvent(new w.Event('input', {bubbles: true}));
  await click('#add-income-grid-row');
  const suggestedSeries = d.querySelectorAll('#income-grid-rows tr')[1].querySelector('.income-line-series');
  assert.equal(suggestedSeries.value, 'B001-000045', 'A new income row should copy the previous series');
  suggestedSeries.focus();
  assert.equal(suggestedSeries.value.slice(suggestedSeries.selectionStart, suggestedSeries.selectionEnd), '000045',
    'Focusing a suggested series should select only its correlativo');
  d.querySelectorAll('#income-grid-rows tr')[1].querySelector('.income-grid-remove').click();
  const incomeOperationInput = firstIncomeRow.querySelector('.income-line-operation');
  let evidencePickerOpened = false;
  firstIncomeRow.querySelector('.income-line-file').addEventListener('click', () => { evidencePickerOpened = true; });
  incomeOperationInput.dispatchEvent(new w.KeyboardEvent('keydown', {key: 'Enter', bubbles: true, cancelable: true}));
  assert.equal(d.activeElement, firstIncomeRow.querySelector('.income-file-picker'),
    'Enter after the operation number should focus evidence actions');
  assert(evidencePickerOpened, 'Enter after the operation number should open the evidence picker');
  assert(d.getElementById('receipt-camera-link-dialog'), 'Mobile pairing should use a compact dialog');
  assert(!d.querySelector('.comprobante-upload-actions #receipt-camera-link-status'),
    'The mobile pairing instructions must not be embedded in the upload row');
  d.getElementById('receipt-camera-link-code').value = 'https://app.test/arqueo/camara#secure-invite';
  d.getElementById('copy-receipt-camera-code').disabled = false;
  await click('#copy-receipt-camera-code');
  assert.deepEqual(copiedCodes, ['https://app.test/arqueo/camara#secure-invite']);
  assert.equal(d.getElementById('receipt-camera-copy-status').textContent, 'Enlace copiado.');
  const incomeConceptInput = d.querySelector('.income-line-concept');
  incomeConceptInput.focus();
  const pastedImage = new w.File(['image'], 'mesa.png', {type: 'image/png'});
  const pasteEvent = new w.Event('paste', {bubbles: true, cancelable: true});
  Object.defineProperty(pasteEvent, 'clipboardData', {value: {items: [{kind: 'file', type: 'image/png', getAsFile: () => pastedImage}]}});
  incomeConceptInput.dispatchEvent(pasteEvent);
  const pastedIncomeRow = incomeConceptInput.closest('tr');
  assert(pastedIncomeRow.receiptAttachment, 'Pasted images must attach to the active income row');
  const incomeAttachmentPreview = pastedIncomeRow.querySelector('.income-attachment-preview');
  assert(!incomeAttachmentPreview.hidden && incomeAttachmentPreview.querySelector('img'),
    'Income photo evidence should show an undistorted preview');
  assert.equal(pastedIncomeRow.querySelector('.income-file-picker').textContent, 'Reemplazar');
  await click('.income-attachment-remove');
  assert(incomeAttachmentPreview.hidden && !pastedIncomeRow.receiptAttachment,
    'An unsaved income attachment should be removable from its row');
  const enterOnIncomeConcept = new w.KeyboardEvent('keydown', {key: 'Enter', bubbles: true, cancelable: true});
  incomeConceptInput.dispatchEvent(enterOnIncomeConcept);
  assert.equal(d.activeElement.className, 'income-line-amount');
  const duplicateIncome = new w.KeyboardEvent('keydown', {
    key: 'd', ctrlKey: true, bubbles: true, cancelable: true
  });
  incomeConceptInput.dispatchEvent(duplicateIncome);
  assert.equal(d.querySelectorAll('#income-grid-rows tr').length, 2, 'Ctrl+D should duplicate the current income row');
  d.querySelectorAll('#income-grid-rows tr')[1].querySelector('.income-grid-remove').click();
  assert.equal(d.querySelectorAll('#income-grid-rows tr').length, 1);
  assert.equal(d.querySelector('[name="proveedor_nombre"]').maxLength, 100);
  assert.equal(d.querySelector('[name="destino_nombre"]').maxLength, 60);
  assert.equal(d.querySelector('[name="numero_operacion"]').maxLength, 25);
  assert(d.querySelectorAll('.comprobante-payment-methods img').length >= 4);
  assert(d.querySelector('#receipt-camera-select svg'));
  assert(d.querySelector('#receipt-file-select svg'));
  assert.match(d.getElementById('receipt-drop-zone').textContent, /Adjuntar o pegar \(Ctrl\+V\)/);
  const amountInput = d.querySelector('.income-line-amount');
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
  d.querySelector('.income-line-concept').dispatchEvent(enterOnConcept);
  assert(enterOnConcept.defaultPrevented, 'Enter in a field should not submit the form');
  const enterOnSubmit = new w.KeyboardEvent('keydown', {key: 'Enter', bubbles: true, cancelable: true});
  d.querySelector('#arqueo-comprobante-form [type="submit"]').dispatchEvent(enterOnSubmit);
  assert(!enterOnSubmit.defaultPrevented, 'Enter on the final action should remain available');
  amountInput.value = '25';
  amountInput.dispatchEvent(new w.Event('input', {bubbles: true}));
  d.querySelector('.income-line-concept').value = 'Foto recibo';
  const incomePhotoInput = d.querySelector('.income-line-file');
  const incomePhoto = new w.File(['receipt'], 'income-receipt.jpg', {type: 'image/jpeg'});
  Object.defineProperty(incomePhotoInput, 'files', {
    configurable: true,
    value: Object.assign([incomePhoto], {item: index => incomePhoto})
  });
  incomePhotoInput.dispatchEvent(new w.Event('change', {bubbles: true}));
  assert(!pastedIncomeRow.querySelector('.income-attachment-preview').hidden,
    'Selecting a replacement file should restore the income attachment preview');
  let finishCompression;
  w.comprimirImagen = file => new Promise(resolve => { finishCompression = () => resolve(file); });
  d.querySelector('#arqueo-comprobante-form').dispatchEvent(new w.Event('submit', {bubbles: true, cancelable: true}));
  assert(!d.getElementById('arqueo-comprobante-editor').hidden,
    'The entry form must remain visible while saving');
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
  assert(!d.getElementById('arqueo-comprobante-editor').hidden, 'New expense should reveal the inline entry form');
  assert(d.querySelector('.comprobante-expense-fields').hidden === false);
  assert(d.querySelector('.comprobante-income-fields').hidden);
  assert(d.querySelector('.comprobante-pos-method').hidden, 'POS must not be offered for expenses');
  assert.equal(w.getComputedStyle(d.querySelector('.comprobante-pos-method')).display, 'none', 'Hidden POS must not be visible for expenses');
  assert.equal(d.getElementById('comprobante-kind').value, 'Sin Comprobante', 'Expense editor should default to no receipt');
  const expenseFirstRow = d.querySelector('#expense-grid-rows tr');
  const predictiveConcept = expenseFirstRow.querySelector('.expense-line-concept');
  predictiveConcept.focus();
  predictiveConcept.value = 'pa';
  predictiveConcept.dispatchEvent(new w.Event('input', {bubbles: true}));
  await tick(); await tick();
  const conceptMenu = d.getElementById(predictiveConcept.getAttribute('aria-controls'));
  assert(!conceptMenu.hidden, 'Predictive concepts must open a custom list');
  assert.equal(conceptMenu.parentNode, d.body, 'Suggestions must escape scrolling table containers');
  const papaOption = [...conceptMenu.children].find(option => option.textContent === 'Papa María');
  assert(papaOption);
  papaOption.click();
  assert.equal(predictiveConcept.value, 'Papa María');
  assert.equal(expenseFirstRow.querySelector('.expense-line-quantity').value, '10 kg');
  expenseFirstRow.querySelector('.expense-line-concept').value = 'Papa';
  expenseFirstRow.querySelector('.expense-line-quantity').value = '10 kg';
  const expenseAmountOne = expenseFirstRow.querySelector('.expense-line-amount');
  expenseAmountOne.value = '10.50';
  expenseAmountOne.dispatchEvent(new w.Event('input', {bubbles: true}));
  const expenseSecondRow = d.querySelector('#add-expense-grid-row');
  expenseSecondRow.click();
  const secondExpenseRow = d.querySelectorAll('#expense-grid-rows tr')[1];
  secondExpenseRow.querySelector('.expense-line-concept').value = 'Leche';
  secondExpenseRow.querySelector('.expense-line-quantity').value = '4 litros';
  const expenseAmountTwo = secondExpenseRow.querySelector('.expense-line-amount');
  expenseAmountTwo.value = '4.25';
  expenseAmountTwo.dispatchEvent(new w.Event('input', {bubbles: true}));
  assert.equal(d.getElementById('expense-grid-total').textContent, 'S/ 14.75');
  assert.equal(JSON.parse(d.getElementById('comprobante-line-items').value).length, 2);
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
  assert(!d.getElementById('arqueo-comprobante-editor').hidden, 'Saving a provider must keep the inline movement form open');
  assert.equal(providerInput.value, 'Proveedor Nuevo');
  assert.equal(d.getElementById('comprobante-provider-doc').value, '87654321');

  d.querySelectorAll('#expense-grid-rows .expense-line-destination').forEach(destination => {
    destination.value = 'Cocina';
    destination.dispatchEvent(new w.Event('input', {bubbles: true}));
  });
  d.getElementById('comprobante-amount').setCustomValidity('Hidden amount is stale until the submit handler runs');
  await click('#arqueo-comprobante-form [type="submit"]');
  for (let attempt = 0; attempt < 8 && receiptPosts < 2; attempt += 1) await tick();
  assert.equal(receiptPosts, 2, 'Clicking Save must submit the grid even with stale hidden-field validity');
  assert.equal(d.getElementById('arqueo-save-status').textContent, 'Movimiento guardado.');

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
  await click('[data-close-comprobante-editor]');
  w.LocalFirst = cashLocalFirst;
  await click('[data-confirm-detail="egreso"]');
  assert(d.getElementById('add-detailed-expense').disabled,
    'Confirmed expenses must remain locked until Admin General edits Operation');
  assert(d.getElementById('arqueo-comprobante-form').querySelector('[type="submit"]').disabled,
    'A closed movement form must not remain submittable');
  assert(d.querySelector('[name="efectivo"]').disabled);
  await click('[data-confirm-detail="ingreso"]');
  for (let attempt = 0; attempt < 5; attempt++) await tick();
  w.LocalFirst = undefined;
  assert(!d.querySelector('[name="efectivo"]').disabled);
  fill('venta_sistema', '320');
  assert([...Array(d.defaultView.localStorage.length)].some((_, index) =>
    d.defaultView.localStorage.key(index).startsWith('punto29.arqueo.draft.v1:')),
  'Typing an operation amount should create a scoped local recovery draft');
  await click('#arqueo-confirm-operation');
  const validationToasts = d.querySelectorAll('#arqueo-validation-error');
  assert.match(validationToasts[validationToasts.length - 1].textContent, /monto mayor a 0 en al menos un canal/);
  assert(requests.some(request => request.section === 'partial' && request.fields.venta_sistema === '320'),
    'Continue should save a typed POS amount before reporting the missing income channel');
  assert(cashCleanEvents > 0, 'Confirmed server saves must clear the local-first recovery draft');
  assert(![...Array(d.defaultView.localStorage.length)].some((_, index) =>
    d.defaultView.localStorage.key(index).startsWith('punto29.arqueo.draft.v1:')),
  'A successfully synchronized POS draft should be removed from local storage');
  fill('efectivo', '500');
  await click('#arqueo-confirm-operation');
  assert(requests.some(request => request.section === 'partial' && request.fields.efectivo === '500'),
    'Continue should save a positive income channel before confirming Operation');
  visible(3);
  await click('[data-stage-target="2"]');
  visible(2);
  assert(d.querySelector('[name="efectivo"]').disabled);
  assert(!d.querySelector('#new-detailed-income').disabled);
  assert.equal(d.querySelectorAll('[data-stage-status]').length, 0);
  await click('[data-stage-target="3"]');
  await click('#arqueo-confirm-audit');
  assert(!requests.some(request => request.section === 'confirmar_auditoria'), 'Blank audit values must block confirmation');
  assert.match(d.getElementById('arqueo-validation-error').textContent, /escribe 0/);
  assert.equal(d.activeElement.id, 'efectivo_entregado');
  fill('efectivo_entregado', '0');
  await click('#arqueo-confirm-audit');
  assert.equal(d.activeElement.id, 'efectivo_dejado_caja_real', 'Explicit zero passes validation and focuses the next missing field');
  fill('efectivo_entregado', '300'); fill('efectivo_dejado_caja_real', '200');
  await click('#cash-label-print-btn');
  const normalFetch = w.fetch;
  let releaseAuditSave;
  w.fetch = (url, options) => {
    if (options && options.body && JSON.parse(options.body).section === 'partial') {
      w.fetch = normalFetch;
      return new Promise(resolve => { releaseAuditSave = () => resolve(normalFetch(url, options)); });
    }
    return normalFetch(url, options);
  };
  await click('#arqueo-save-btn');
  assert(releaseAuditSave, 'An audit save is in flight');
  await click('#arqueo-confirm-audit');
  assert(!requests.some(request => request.section === 'confirmar_auditoria'), 'Confirmation must wait for the pending save');
  releaseAuditSave();
  for (let attempt = 0; attempt < 20 && !requests.some(request => request.section === 'confirmar_auditoria'); attempt++) {
    await new Promise(resolve => setTimeout(resolve, 1));
  }
  assert(requests.some(request => request.section === 'confirmar_auditoria'), 'Audit stage confirmation should be submitted');
  for (let attempt = 0; attempt < 20 && d.querySelector('[data-stage-panel="4"]').hidden; attempt++) {
    await new Promise(resolve => setTimeout(resolve, 1));
  }
  visible(4);
  for (const prefix of ['comparison', 'ticket-comparison']) {
    assert.equal(d.getElementById(prefix + '-operational-difference').textContent, prefix === 'comparison' ? 'S/ +10.00' : '10.00');
    assert.equal(d.getElementById(prefix + '-receipts-difference').textContent, prefix === 'comparison' ? 'S/ -10.00' : '-10.00');
    assert.equal(d.getElementById(prefix + '-operational-status').textContent, 'Sobra dinero');
    if (prefix === 'comparison') assert.equal(d.getElementById(prefix + '-receipts-status').textContent, 'Falta dinero');
  }
  await click('#arqueo-image-btn'); await click('#arqueo-jpg-btn'); await click('#arqueo-copy-image-btn');
  assert.equal(copied.length, 1);
  assert(copied[0][0].data['image/png']);
  Object.defineProperty(w.navigator, 'clipboard', {value: undefined});
  await click('#arqueo-copy-image-btn');
  assert(downloads.some(x => x.name.endsWith('.jpg') && x.href.startsWith('data:image/jpeg')));
  assert(downloads.some(x => x.name.endsWith('.png') && x.href.startsWith('data:image/png')));
  await click('#arqueo-print-btn');
  const imageCaptures = captures.filter(capture => capture.includes('Comprobante de Arqueo'));
  assert(imageCaptures.length);
  for (const capture of imageCaptures) {
    assert(capture.includes('Cuadre') && capture.includes('P29') &&
      capture.includes('Sist.') && capture.includes('Dif.'));
    assert(capture.includes('Arqueo vs Sist.') && capture.includes('Comprob. vs Sist.'));
    assert(capture.includes('Efectivo a Entregar'));
    assert(capture.includes('Efectivo Dejado en Caja'));
  }
  const ticketCaptures = captures.filter(capture => capture.includes('COMPROBANTE DE ARQUEO'));
  for (const capture of ticketCaptures) {
    assert(capture.includes('Arqueo vs Sist.'));
    assert(capture.includes('Comprob. vs Sist.'));
    assert(capture.includes('10.00') && capture.includes('-10.00'));
    assert(capture.includes('Suma de Medios'));
    assert(capture.includes('EFECTIVO A ENTREGAR'));
    assert(capture.includes('EFECTIVO EN CAJA'));
    assert(capture.includes('Obs:'));
  }
  const cashLabelCapture = captures.find(capture => capture.includes('RÓTULO DE ENTREGA DE EFECTIVO'));
  assert(cashLabelCapture.includes('Suma de Medios'));
  assert(cashLabelCapture.includes('ENTREGADO (REAL)'));
  assert(cashLabelCapture.includes('EN CAJA (REAL)'));
  assert(cashLabelCapture.includes('Recom.'));
  assert(!cashLabelCapture.includes('Gerencia'));
  w.LocalFirst = cashLocalFirst;
  await click('#arqueo-confirm-close');
  assert(d.getElementById('arqueo-confirm-close').hidden);
  assert(requests.some(r => r.section === 'confirmar_cierre'));
  assert.equal(d.querySelector('.cash-close-success p').textContent, 'Caja cerrada correctamente');
  for (const field of ['pos_tarjetas', 'yape', 'plin', 'efectivo']) {
    d.querySelector('[name="' + field + '"]').value = '0';
  }
  d.querySelector('[name="monto_inicial"]').value = '300';
  d.querySelector('[name="efectivo"]').dispatchEvent(new w.Event('input', {bubbles:true}));
  await tick();
  assert.equal(d.getElementById('ticket-efectivo').textContent, '-300.00', 'Ticket must expose missing opening cash');
  assert.equal(d.getElementById('ticket-total-medios').textContent, '-300.00');
  assert.equal(d.getElementById('cash-label-total-counted').textContent, '-300.00');
  assert.equal(d.getElementById('ticket-efectivo-dejado-recomendado').textContent, '0.00');
  assert.equal(d.getElementById('ticket-efectivo-entregado-recomendado').textContent, '0.00');
  assert.equal(d.getElementById('sum-total-ingresos').textContent, '-300.00', 'Web calculation preserves negative net cash, matching the ticket');
  assert.deepEqual(errors, []);
  dom.window.close();
  console.log('DOM: four stages, focus, read-only, comparisons, PNG/JPG/copy fallback and ticket passed.');
})().catch(error => { console.error(error); dom.window.close(); process.exitCode = 1; });
