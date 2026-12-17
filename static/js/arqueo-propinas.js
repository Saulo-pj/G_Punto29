(function () {
  'use strict';
  const config = window.p29PropinasConfig;
  const form = document.getElementById('arqueo-tip-form');
  if (!config || !form) return;
  const dialog = document.getElementById('arqueo-tip-dialog');
  const error = document.getElementById('tip-form-error');
  const submit = document.getElementById('tip-submit');
  const status = document.getElementById('tip-status');
  const draftKey = 'p29.propina.pending:' + (window.CURRENT_USER || '') + ':' + config.url;
  let pendingRequest = null;
  try { pendingRequest = JSON.parse(sessionStorage.getItem(draftKey) || 'null'); } catch (_) { /* Storage unavailable. */ }
  let saving = false;
  function preserveRequest() {
    try {
      if (pendingRequest) sessionStorage.setItem(draftKey, JSON.stringify(pendingRequest));
      else sessionStorage.removeItem(draftKey);
    } catch (_) { /* The in-memory UUID still protects retries in this page. */ }
  }
  function lockFields(locked) {
    form.querySelectorAll('input, select, textarea, [data-p29-select-trigger], .p29-select-option')
      .forEach(field => { field.disabled = locked; });
  }
  window.addEventListener('p29-propinas-access', event => {
    config.canDeliver = event.detail.canDeliver;
    render();
  });
  function money(value) { return Number(value || 0).toFixed(2); }
  function render() {
    const tips = window.p29Propinas;
    document.querySelectorAll('[data-tip-total]').forEach(el => { el.textContent = money(tips.total); });
    document.querySelectorAll('[data-tip-delivered]').forEach(el => { el.textContent = money(tips.entregada); });
    document.querySelectorAll('[data-tip-pending]').forEach(el => { el.textContent = money(tips.pendiente); });
    document.getElementById('tip-pending-alert').hidden = !tips.pendiente;
    const body = document.getElementById('tip-list');
    body.replaceChildren();
    tips.items.forEach(tip => {
      const row = body.insertRow();
      ['S/ ' + money(tip.monto), tip.medio_pago, tip.mesero, tip.comprobante,
        tip.entregada ? 'Entregada' : 'Pendiente'].forEach(value => { row.insertCell().textContent = value; });
      if (!tip.entregada && config.canDeliver) {
        const button = document.createElement('button');
        button.type = 'button'; button.className = 'btn-outline';
        button.textContent = 'Marcar entregada';
        button.addEventListener('click', async () => {
          button.disabled = true;
          try {
            await send({accion: 'entregar', id: tip.id});
            status.textContent = 'Propina entregada. Recuenta y actualiza el efectivo contado en Operación para reflejar la entrega.';
          } catch (err) { status.textContent = err.message; button.disabled = false; }
        });
        row.lastElementChild.append(' ', button);
      }
    });
    if (!tips.items.length) { const cell = body.insertRow().insertCell(); cell.colSpan = 5; cell.textContent = 'Sin propinas registradas.'; }
    document.querySelectorAll('[data-tip-ticket-list]').forEach(list => {
      list.replaceChildren();
      tips.items.forEach(tip => {
        const line = document.createElement('div');
        line.textContent = `${tip.mesero} · ${tip.comprobante} · ${tip.medio_pago}: S/ ${money(tip.monto)} (${tip.entregada ? 'Entregada' : 'Pendiente'})`;
        list.appendChild(line);
      });
    });
    window.dispatchEvent(new Event('p29-propinas-updated'));
  }
  async function send(payload) {
    let response;
    try {
      response = await fetch(config.url, {method: 'POST', headers: {'Content-Type': 'application/json',
        'X-CSRFToken': window.CSRF_TOKEN || '', 'X-Requested-With': 'XMLHttpRequest'}, body: JSON.stringify(payload)});
    } catch (_) { throw new Error('No se pudo confirmar la propina por un error de conexión. Reintenta; no se duplicará.'); }
    let data;
    try { data = await response.json(); }
    catch (_) { throw new Error('El servidor no devolvió una respuesta válida (HTTP ' + response.status + '). Reintenta.'); }
    if (!response.ok || !data.ok) {
      const failure = new Error(data.message || 'No se pudo guardar la propina (HTTP ' + response.status + ').');
      failure.rejected = response.status >= 400 && response.status < 500 && !data.retry_same;
      throw failure;
    }
    window.p29Propinas = data;
    render();
  }
  document.getElementById('new-tip').addEventListener('click', () => {
    error.hidden = !pendingRequest;
    if (pendingRequest) {
      for (const name of ['monto', 'medio_pago', 'mesero', 'comprobante', 'entregada']) {
        form.elements.namedItem(name).value = name === 'entregada' ? (pendingRequest.entregada ? 'si' : 'no') : pendingRequest[name];
      }
      lockFields(true);
      error.textContent = 'Hay un envío sin confirmar. Reintenta Guardar propina con los mismos datos para evitar duplicados.';
    }
    dialog.showModal();
    document.getElementById('tip-amount').focus();
  });
  document.getElementById('tip-cancel').addEventListener('click', () => { if (!saving) dialog.close(); });
  dialog.addEventListener('cancel', event => { if (saving) event.preventDefault(); });
  form.addEventListener('submit', async event => {
    event.preventDefault();
    if (saving || !form.reportValidity()) return;
    for (const [name, message] of [
      ['medio_pago', 'Selecciona Tarjeta, Yape o Plin.'],
      ['entregada', 'Indica si fue entregada en efectivo: sí o no.']
    ]) {
      const field = form.elements.namedItem(name);
      if (!field.value) {
        error.textContent = message; error.hidden = false;
        const trigger = document.getElementById(field.id + '-trigger');
        (trigger || field).focus();
        return;
      }
    }
    // Keep the exact request and UUID after an uncertain network result.
    if (!pendingRequest) {
      const fields = new FormData(form);
      pendingRequest = {accion: 'registrar', client_uuid: crypto.randomUUID(),
        monto: fields.get('monto'), medio_pago: fields.get('medio_pago'),
        mesero: fields.get('mesero').trim(), comprobante: fields.get('comprobante').trim(),
        entregada: fields.get('entregada') === 'si'};
    }
    saving = true; submit.disabled = true; error.hidden = true;
    preserveRequest(); lockFields(true);
    try {
      await send(pendingRequest);
      pendingRequest = null; form.reset(); dialog.close();
      status.textContent = 'Propina registrada una sola vez. Los medios de pago conservan el total cobrado.';
    } catch (err) {
      if (err.rejected) pendingRequest = null;
      error.textContent = err.message; error.hidden = false;
    } finally {
      preserveRequest(); lockFields(Boolean(pendingRequest));
      saving = false; submit.disabled = false;
    }
  });
  render();
})();
