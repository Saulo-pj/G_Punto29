/* Relevo (Día -> Noche): captura rápida de stock real 3:30 PM y ajuste en vivo. */
(() => {
  'use strict';
  const root = document.getElementById('relevo-module');
  if (!root) return;
  const $ = s => root.querySelector(s);
  const rowsBox = $('#rv-rows');
  const sedeSelect = $('#rv-sede');
  const dateInput = $('#rv-fecha');
  const saveBtn = $('#rv-save');
  const statusEl = $('#rv-status');
  const summaryEl = $('#rv-summary');
  const perfilEl = $('#rv-perfil');
  const windowEl = $('#rv-window');
  const printBtn = $('#rv-print');
  const printSheet = document.createElement('section');
  printSheet.id = 'rv-print-sheet';
  document.body.append(printSheet);
  const csrf = () => window.CSRF_TOKEN || document.querySelector('meta[name="csrf-token"]')?.content || '';
  let panel = null;

  const esc = v => String(v ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const icon = (name, cls = 'ui-icon') => `<svg class="${cls}" aria-hidden="true"><use href="#p29-icon-${name}"></use></svg>`;
  const fmt = v => {
    if (v === null || v === undefined || v === '') return '';
    const n = Number(v);
    if (!Number.isFinite(n)) return '';
    return Number.isInteger(n) ? String(n) : String(Math.round(n * 1000) / 1000);
  };

  function setStatus(text, kind) {
    statusEl.textContent = text || '';
    statusEl.className = 'rv-status' + (kind ? ' rv-' + kind : '');
  }

  function closeImpact(envio, preliminar) {
    if (envio === null || preliminar === null) return { clase: 'gris', texto: 'Sin datos', icono: 'minus' };
    const delta = envio - preliminar;
    const d = (delta > 0 ? '+' : '') + fmt(delta);
    if (delta < 0) return { clase: 'verde', texto: d + ' ahorro / evita merma', icono: 'check-circle' };
    if (delta > 0) return { clase: 'ambar', texto: d + ' reposición / evita quiebre', icono: 'alert-triangle' };
    return { clase: 'gris', texto: 'Sin cambio', icono: 'minus' };
  }

  function render() {
    if (!panel) return;
    printBtn.disabled = Boolean(panel.sin_pedido) || !(panel.areas || []).some(area => area.filas.length);
    perfilEl.textContent = panel.perfil_label || 'Normal';
    perfilEl.dataset.perfil = panel.perfil || 'normal';
    windowEl.textContent = panel.window?.etiqueta || '';
    windowEl.dataset.open = panel.window?.open ? '1' : '0';

    if (panel.sin_pedido) {
      rowsBox.innerHTML = `<tr><td class="rv-empty" colspan="6">Aún no hay un pedido de <b>Noche</b> emitido para esta sede y fecha de entrega. El relevo aparecerá cuando el turno Noche envíe su pedido.</td></tr>`;
      summaryEl.innerHTML = '';
      saveBtn.disabled = true;
      return;
    }

    const areas = panel.areas || [];
    if (!areas.length) {
      rowsBox.innerHTML = `<tr><td class="rv-empty" colspan="6">El pedido de Noche no tiene insumos.</td></tr>`;
      summaryEl.innerHTML = '';
      saveBtn.disabled = true;
      return;
    }

    rowsBox.innerHTML = areas.map(area => `
      <tr class="rv-area"><th colspan="6"><span class="rv-area-label">${icon(area.icono)}${esc(area.nombre)}<span class="rv-area-count">${area.filas.length} insumo${area.filas.length === 1 ? '' : 's'}</span></span></th></tr>
      ${area.filas.map(f => `
        <tr class="rv-row" data-id="${f.id}" data-objetivo="${f.objetivo}" data-preliminar="${f.preliminar}">
          <td class="rv-c-insumo"><span class="rv-insumo"><b>${esc(f.nombre)}</b><small>ID ${esc(f.producto)}${f.subarea ? ' · ' + esc(f.subarea) : ''}</small></span></td>
          <td class="rv-c-num"><span class="rv-num rv-objetivo">${fmt(f.objetivo)}</span> <small>${esc(f.unidad)}</small></td>
          <td class="rv-c-num"><span class="rv-num">${fmt(f.preliminar)}</span></td>
          <td class="rv-c-stock"><input class="rv-stock-input${f.stock !== null ? ' rv-filled' : ''}" type="number" min="0" step="any" inputmode="decimal" value="${f.stock !== null ? fmt(f.stock) : ''}" data-stock aria-label="Stock real 3:30 PM de ${esc(f.nombre)}"></td>
          <td class="rv-c-num"><span class="rv-envio rv-empty">—</span></td>
          <td class="rv-c-impacto"><span class="rv-impact rv-gris">${icon('minus')}Sin datos</span></td>
        </tr>`).join('')}
    `).join('');

    rowsBox.querySelectorAll('tr.rv-row').forEach(recalc);
    syncSummary();
  }

  function printRelay() {
    if (!panel || printBtn.disabled) return;
    const site = sedeSelect.selectedOptions[0]?.textContent || '';
    const items = (panel.areas || []).flatMap(area => area.filas).sort((a,b) => a.nombre.localeCompare(b.nombre, 'es', {sensitivity:'base'}));
    printSheet.innerHTML = `<header><b>RELEVO DÍA → NOCHE · 3:30 PM</b><small>${esc(site)} · ${esc(dateInput.value)} · Obj. Noche | Stock Real 3:30 PM</small></header><ul>${items.map(item => `<li><span class="rv-ticket-name" title="${esc(item.nombre)}"><b>${esc(item.nombre)}</b></span><span class="rv-ticket-obj">${fmt(item.objetivo)}</span><span class="rv-ticket-blank" aria-label="Stock Real 3:30 PM"></span></li>`).join('')}</ul>`;
    window.print();
  }

  function recalc(tr) {
    const input = tr.querySelector('[data-stock]');
    const objetivo = Number(tr.dataset.objetivo) || 0;
    const preliminar = Number(tr.dataset.preliminar) || 0;
    const raw = input.value.trim();
    const hasValue = raw !== '';
    const stock = hasValue ? Number(raw) : null;
    const envio = hasValue ? Math.max(0, objetivo - stock) : null;
    const envioCell = tr.querySelector('.rv-envio');
    envioCell.textContent = hasValue ? fmt(envio) : '—';
    envioCell.classList.toggle('rv-empty', !hasValue);
    const imp = closeImpact(envio, hasValue ? preliminar : null);
    const target = tr.querySelector('.rv-impact');
    target.className = 'rv-impact rv-' + imp.clase;
    target.innerHTML = icon(imp.icono) + esc(imp.texto);
    input.classList.toggle('rv-filled', hasValue && raw !== '');
  }

  function focusRow(tr, dir) {
    const list = [...rowsBox.querySelectorAll('[data-stock]')];
    const idx = list.indexOf(tr.querySelector('[data-stock]'));
    const next = list[idx + dir];
    if (next) { next.focus(); next.select?.(); }
  }

  function syncSummary() {
    const inputs = [...rowsBox.querySelectorAll('[data-stock]')];
    const filled = inputs.filter(i => i.value.trim() !== '');
    let ahorro = 0, repos = 0, ajustados = 0;
    rowsBox.querySelectorAll('tr.rv-row').forEach(tr => {
      const input = tr.querySelector('[data-stock]');
      if (input.value.trim() === '') return;
      const delta = (Number(tr.dataset.preliminar) || 0) - Math.max(0, (Number(tr.dataset.objetivo) || 0) - Number(input.value));
      if (delta > 0) ahorro += delta; else if (delta < 0) repos += -delta;
      ajustados += 1;
    });
    summaryEl.innerHTML = `Ingresados <b>${filled.length}/${inputs.length}</b> · Ahorro <b>${fmt(ahorro)}</b> · Reposición <b>${fmt(repos)}</b>`;
    saveBtn.disabled = !(panel?.permisos?.escribir) || filled.length === 0;
  }

  async function load() {
    setStatus('Cargando relevo…');
    saveBtn.disabled = true;
    const params = new URLSearchParams({ sede: sedeSelect.value, entrega: dateInput.value });
    try {
      const res = await fetch('/api/relevo?' + params.toString(), { credentials: 'same-origin' });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.message || 'No se pudo cargar el relevo.');
      panel = data;
      render();
      setStatus('');
    } catch (err) {
      panel = null;
      rowsBox.innerHTML = `<tr><td class="rv-empty" colspan="6">${esc(err.message)}</td></tr>`;
      summaryEl.innerHTML = '';
      setStatus(err.message, 'error');
    }
  }

  async function save() {
    if (!panel) return;
    const stocks = {};
    rowsBox.querySelectorAll('tr.rv-row').forEach(tr => {
      const input = tr.querySelector('[data-stock]');
      if (input.value.trim() !== '') stocks[tr.dataset.id] = input.value.trim();
    });
    if (!Object.keys(stocks).length) { setStatus('Escribe al menos un Stock Real antes de guardar.', 'error'); return; }
    saveBtn.disabled = true;
    setStatus('Guardando ajuste…');
    try {
      const res = await fetch('/api/relevo', {
        method: 'POST', credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrf() },
        body: JSON.stringify({ sede: Number(sedeSelect.value), entrega: dateInput.value, stocks }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.message || 'No se pudo guardar el relevo.');
      panel = data.panel || panel;
      render();
      setStatus(`Relevo guardado · ${data.aplicados} insumo(s) ajustados. Pedidos Almacén actualizado.`, 'ok');
    } catch (err) {
      saveBtn.disabled = false;
      setStatus(err.message, 'error');
    }
  }

  rowsBox.addEventListener('input', e => {
    const tr = e.target.closest('tr.rv-row');
    if (!tr || !e.target.matches('[data-stock]')) return;
    recalc(tr);
    syncSummary();
  });

  rowsBox.addEventListener('keydown', e => {
    const input = e.target;
    if (!input.matches('[data-stock]')) return;
    const tr = input.closest('tr.rv-row');
    if (e.key === 'Enter' || e.key === 'ArrowDown') { e.preventDefault(); focusRow(tr, 1); }
    else if (e.key === 'ArrowUp') { e.preventDefault(); focusRow(tr, -1); }
    else if (e.key === 'ArrowRight') { e.preventDefault(); focusRow(tr, 1); }
    else if (e.key === 'ArrowLeft') { e.preventDefault(); focusRow(tr, -1); }
  });

  sedeSelect?.addEventListener('change', load);
  dateInput?.addEventListener('change', load);
  $('#rv-refresh')?.addEventListener('click', load);
  printBtn?.addEventListener('click', printRelay);
  saveBtn?.addEventListener('click', save);

  load().then(() => { rowsBox.querySelector('[data-stock]')?.focus(); });
})();
