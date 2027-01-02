/* Pedido Maestro â€” local UI, typed inputs, custom selects and optimistic revisions. */
(() => {
  'use strict';
  const root = document.getElementById('pedido-maestro');
  if (!root) return;
  const $ = s => root.querySelector(s), $$ = s => [...root.querySelectorAll(s)];
  const warehouse = root.dataset.vista === 'almacen';
  let state, order, selectedId, breakdown = warehouse, loading = false, generation = 0, activeArea='', opened=false, searchTimer=0, searchGeneration=0, editMode=false, addDestination=null;
  let initialShiftLoaded = false;
  const expandedProducts = new Set();
  let stockSaveQueue = Promise.resolve();
  let configSaveQueue = Promise.resolve();
  let configSaveFailed = false;
  const stockSaving = new Map();
  const draftLines = new Map(), draftPicking = new Map();
  const standardAreas = ['Cocina Caliente','Cocina Fr\u00eda','Bar','Sal\u00f3n'];
  const enabledAreas = () => state?.areas || [];
  let activeList = 'Cocina Caliente';
  let customLists = new Set();
  const display = v => {
    let value = String(v ?? '');
    [[195,161,225],[195,169,233],[195,173,237],[195,179,243],[195,186,250],[195,177,241],
      [195,129,193],[195,141,205],[195,147,211],[195,154,218],[195,145,209],[194,183,183]]
      .forEach(([a,b,c]) => { value = value.split(String.fromCharCode(a,b)).join(String.fromCharCode(c)); });
    return value;
  };
  const esc = v => display(v).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const norm = v => display(v).normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase();
  function fuzzy(text, query) { let i = 0; text = norm(text); query = norm(query); for (const c of text) if (c === query[i]) i++; return i === query.length; }
  // Cálculo automático de Sugerido: Stock Par del día − Stock Actual (nunca menor que 0).
  const profileFactor = () => ({normal:1,feriado:1.2,rush:1.3,domingo:1.35}[state?.perfil]||1);
  function parField() { return state?.perfil || 'normal'; }
  const parValue = l => Number(l?.[parField()] ?? l?.normal ?? 0);
  const sugeridoValue = (par, actual) => Math.max(0, Number(par) - Number(actual||0));
  const diffClass = d => d>0 ? 'diff-pos' : d<0 ? 'diff-neg' : 'diff-zero';
  const SIN_CATEGORIA = 'Sin categoría';
  // Orden único para /checklist y /pedidos: agrupado por Categoría y A–Z por insumo.
  const byCategoryName = (a, b) => (a.categoria || SIN_CATEGORIA).localeCompare(b.categoria || SIN_CATEGORIA) || (a.nombre || '').localeCompare(b.nombre || '');
  // Trazabilidad exacta del cambio manual frente al Sugerido Auto.
  function traceCell(final, sugerido) {
    const f = Number(final) || 0, s = Number(sugerido) || 0, delta = f - s;
    if (delta === 0) return `<span class="pm-badge trace-normal" data-trace>Automático</span>`;
    const cls = delta > 0 ? 'trace-up' : 'trace-down';
    const text = `Editado: ${numFmt(s)} &#8594; ${numFmt(f)} (${delta > 0 ? '+' : ''}${numFmt(delta)})`;
    return `<span class="pm-badge ${cls}" data-trace>${text}</span>`;
  }
  const numFmt = v => { const n = Number(v); if (!Number.isFinite(n)) return ''; return Number.isInteger(n) ? String(n) : String(Math.round(n * 1000) / 1000); };
  // Etiquetas de relevo: "Relevo · Antes: X" (ajuste Día→Noche) y "Dejó Noche: X" (arrastre al cierre).
  function refBadges(line) {
    const out = [];
    if (line.hubo_relevo && line.relevo_antes !== null && line.relevo_antes !== undefined) {
      out.push(`<span class="pm-ref pm-ref-relevo" title="Despacho solicitado ajustado en el Relevo 3:30 PM">${icon('relevo')}Relevo &middot; Antes: ${esc(numFmt(line.relevo_antes))}</span>`);
    }
    if (line.dejo_noche !== null && line.dejo_noche !== undefined && Number(line.dejo_noche) > 0) {
      out.push(`<span class="pm-ref pm-ref-noche" title="Stock de cierre que dejó el turno Noche">${icon('moon')}Dej&oacute; Noche: ${esc(numFmt(line.dejo_noche))}</span>`);
    }
    return out.length ? `<span class="pm-refs">${out.join('')}</span>` : '';
  }
  // Modo edición (lápiz): alterna la edición de la lista predeterminada y el Stock Par por fila.
  function syncEditMode(active, canEdit) {
    root.classList.toggle('is-editing-list', Boolean(active));
    root.dataset.editMode = active ? 'on' : 'off';
    const btn = $('#pm-edit-toggle');
    if (btn) {
      // El lápiz permanece siempre visible en la tabla de Pedido Maestro; solo se
      // deshabilita cuando la lista no es editable (emitida, sin pedido o vista almacén).
      btn.hidden = warehouse;
      btn.disabled = warehouse || !canEdit;
      btn.setAttribute('aria-pressed', String(Boolean(active)));
      btn.innerHTML = icon(active ? 'lock-keyhole' : 'edit-3') + (active ? 'Finalizar edición' : 'Editar lista');
      btn.title = active ? 'Guardar y salir del modo edición' : 'Editar la lista predeterminada';
    }
    const banner = $('#pm-edit-banner');
    if (banner) banner.hidden = !(canEdit && active);
  }
  function setEditMode(active) {
    if (!active && editMode) {
      if($$('#pm-rows .pm-config-cell').some(cell=>cell.querySelector('[data-field=parent-area]')?.value&&!cell.querySelector('[data-field=subarea]')?.value)){toast('Selecciona una subárea antes de guardar y salir.',true);return;}
      $$('#pm-rows tr').filter(tr=>tr._pmConfigTimer).forEach(tr=>{clearTimeout(tr._pmConfigTimer);tr._pmConfigTimer=null;saveConfig(tr);});
      configSaveQueue.finally(()=>{if(!configSaveFailed){editMode=false;render();}});
      return;
    }
    editMode = Boolean(active);
    syncEditMode(editMode, !warehouse && Boolean(order) && order.estado === 'Borrador' && ['admin_general','admin_sala'].includes(state.role));
    render();
  }
  // Lucide outline paths, rendered locally so the UI works without a CDN.
  const paths = {
    plus:'<path d="M5 12h14"/><path d="M12 5v14"/>', minus:'<path d="M5 12h14"/>', x:'<path d="M18 6 6 18"/><path d="m6 6 12 12"/>',
    check:'<path d="M20 6 9 17l-5-5"/>', clock:'<circle cx="12" cy="12" r="10"/><polyline points="12 6 12 12 16 14"/>',
    calendar:'<path d="M8 2v4"/><path d="M16 2v4"/><rect width="18" height="18" x="3" y="4" rx="2"/><path d="M3 10h18"/>',
    sun:'<circle cx="12" cy="12" r="4"/><path d="M12 2v2"/><path d="M12 20v2"/><path d="m4.93 4.93 1.41 1.41"/><path d="m17.66 17.66 1.41 1.41"/><path d="M2 12h2"/><path d="M20 12h2"/><path d="m6.34 17.66-1.41 1.41"/><path d="m19.07 4.93-1.41 1.41"/>', moon:'<path d="M12 3a6 6 0 0 0 9 9 9 9 0 1 1-9-9Z"/>',
    book:'<path d="M4 19.5v-15A2.5 2.5 0 0 1 6.5 2H19a1 1 0 0 1 1 1v18a1 1 0 0 1-1 1H6.5a1 1 0 0 1 0-5H20"/>' , save:'<path d="M15.2 3a2 2 0 0 1 1.4.6l3.8 3.8a2 2 0 0 1 .6 1.4V19a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2Z"/><path d="M17 21v-7a1 1 0 0 0-1-1H8a1 1 0 0 0-1 1v7"/><path d="M7 3v4a1 1 0 0 0 1 1h7"/>',
    'file-spreadsheet':'<path d="M15 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V7Z"/><path d="M14 2v4a2 2 0 0 0 2 2h4"/><path d="M8 13h2"/><path d="M14 13h2"/><path d="M8 17h2"/><path d="M14 17h2"/>',
    download:'<path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="7 10 12 15 17 10"/><line x1="12" x2="12" y1="15" y2="3"/>',
    upload:'<path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="17 8 12 3 7 8"/><line x1="12" x2="12" y1="3" y2="15"/>',
    table:'<path d="M12 3v18"/><rect width="18" height="18" x="3" y="3" rx="2"/><path d="M3 9h18"/><path d="M3 15h18"/>',
    send:'<path d="m22 2-7 20-4-9-9-4Z"/><path d="M22 2 11 13"/>',
    layers:'<path d="M12.83 2.18a2 2 0 0 0-1.66 0L2.6 6.08a1 1 0 0 0 0 1.83l8.58 3.91a2 2 0 0 0 1.66 0l8.58-3.9a1 1 0 0 0 0-1.83Z"/><path d="m22 17.65-9.17 4.16a2 2 0 0 1-1.66 0L2 17.65"/><path d="m22 12.65-9.17 4.16a2 2 0 0 1-1.66 0L2 12.65"/>',
    printer:'<path d="M6 18H4a2 2 0 0 1-2-2v-5a2 2 0 0 1 2-2h16a2 2 0 0 1 2 2v5a2 2 0 0 1-2 2h-2"/><path d="M6 9V3a1 1 0 0 1 1-1h10a1 1 0 0 1 1 1v6"/><rect width="12" height="8" x="6" y="14" rx="1"/>',
    'refresh-cw':'<path d="M21 12a9 9 0 0 0-9-9 9.75 9.75 0 0 0-6.74 2.74L3 8"/><path d="M3 3v5h5"/><path d="M3 12a9 9 0 0 0 9 9 9.75 9.75 0 0 0 6.74-2.74L21 16"/><path d="M16 16h5v5"/>',
    'alert-triangle':'<path d="m21.73 18-8-14a2 2 0 0 0-3.48 0l-8 14A2 2 0 0 0 4 21h16a2 2 0 0 0 1.73-3Z"/><path d="M12 9v4"/><path d="M12 17h.01"/>',
    'chevron-down':'<path d="m6 9 6 6 6-6"/>', search:'<circle cx="11" cy="11" r="8"/><path d="m21 21-4.3-4.3"/>',
    flame:'<path d="M8.5 14.5A2.5 2.5 0 0 0 11 12c0-1.38-.5-2-1-3-1.072-2.143-.224-4.054 2-6 .5 2.5 2 4.9 4 6.5 2 1.6 3 3.5 3 5.5a7 7 0 1 1-14 0c0-1.153.433-2.294 1-3a2.5 2.5 0 0 0 2.5 2.5Z"/>',
    snowflake:'<line x1="2" x2="22" y1="12" y2="12"/><line x1="12" x2="12" y1="2" y2="22"/><path d="m20 16-4-4 4-4"/><path d="m4 8 4 4-4 4"/><path d="m16 4-4 4-4-4"/><path d="m8 20 4-4 4 4"/>',
    wine:'<path d="M8 22h8"/><path d="M7 10h10"/><path d="M12 15v7"/><path d="M12 15a5 5 0 0 0 5-5c0-2-.5-4-2-8H9c-1.5 4-2 6-2 8a5 5 0 0 0 5 5Z"/>',
    utensils:'<path d="M3 2v7c0 1.1.9 2 2 2h4a2 2 0 0 0 2-2V2"/><path d="M7 2v20"/><path d="M21 15V2a5 5 0 0 0-5 5v6c0 1.1.9 2 2 2h3Zm0 0v7"/>',
    'edit-3':'<path d="M12 20h9"/><path d="M16.376 3.622a1 1 0 0 1 3.002 3.002L7.368 18.635a2 2 0 0 1-.855.506l-2.872.838a.5.5 0 0 1-.62-.62l.838-2.872a2 2 0 0 1 .506-.854Z"/>',
    'pen-line':'<path d="M12 20h9"/><path d="M16.376 3.622a1 1 0 0 1 3.002 3.002L7.368 18.635a2 2 0 0 1-.855.506l-2.872.838a.5.5 0 0 1-.62-.62l.838-2.872a2 2 0 0 1 .506-.854Z"/>',
    'lock-keyhole':'<circle cx="12" cy="16" r="1"/><rect x="3" y="10" width="18" height="12" rx="2"/><path d="M7 10V7a5 5 0 0 1 10 0v3"/>',
    lock:'<rect width="18" height="11" x="3" y="11" rx="2" ry="2"/><path d="M7 11V7a5 5 0 0 1 10 0v4"/>',
    unlock:'<rect width="18" height="11" x="3" y="11" rx="2" ry="2"/><path d="M7 11V7a5 5 0 0 1 9.9-1"/>',
    relevo:'<path d="M4 9a8 8 0 0 1 13.7-3.3L20 8"/><path d="M20 4v4h-4"/><path d="M20 15a8 8 0 0 1-13.7 3.3L4 16"/><path d="M4 20v-4h4"/>',
    flag:'<path d="M4 15s1-1 4-1 5 2 8 2 4-1 4-1V3s-1 1-4 1-5-2-8-2-4 1-4 1z"/><line x1="4" x2="4" y1="22" y2="15"/>',star:'<path d="M11.525 2.295a.53.53 0 0 1 .95 0l2.31 4.679a2.123 2.123 0 0 0 1.595 1.16l5.166.756a.53.53 0 0 1 .294.904l-3.736 3.638a2.123 2.123 0 0 0-.611 1.878l.882 5.14a.53.53 0 0 1-.771.56l-4.618-2.428a2.122 2.122 0 0 0-1.973 0L6.396 21.01a.53.53 0 0 1-.77-.56l.881-5.139a2.122 2.122 0 0 0-.611-1.879L2.16 9.795a.53.53 0 0 1 .294-.906l5.165-.755a2.122 2.122 0 0 0 1.597-1.16z"/>',settings:'<path d="M12.22 2h-.44a2 2 0 0 0-2 2v.18a2 2 0 0 1-1 1.73l-.43.25a2 2 0 0 1-2 0l-.15-.08a2 2 0 0 0-2.73.73l-.22.38a2 2 0 0 0 .73 2.73l.15.1a2 2 0 0 1 1 1.72v.51a2 2 0 0 1-1 1.74l-.15.09a2 2 0 0 0-.73 2.73l.22.38a2 2 0 0 0 2.73.73l.15-.08a2 2 0 0 1 2 0l.43.25a2 2 0 0 1 1 1.73V20a2 2 0 0 0 2 2h.44a2 2 0 0 0 2-2v-.18a2 2 0 0 1 1-1.73l.43-.25a2 2 0 0 1 2 0l.15.08a2 2 0 0 0 2.73-.73l.22-.39a2 2 0 0 0-.73-2.73l-.15-.08a2 2 0 0 1-1-1.74v-.5a2 2 0 0 1 1-1.74l.15-.09a2 2 0 0 0 .73-2.73l-.22-.38a2 2 0 0 0-2.73-.73l-.15.08a2 2 0 0 1-2 0l-.43-.25a2 2 0 0 1-1-1.73V4a2 2 0 0 0-2-2z"/><circle cx="12" cy="12" r="3"/>',
    'calendar-flag':'<path d="M8 2v4"/><path d="M16 2v4"/><rect width="18" height="18" x="3" y="4" rx="2"/><path d="M3 10h18"/><path d="M11 21v-6c1.8-1.2 2.8 1.2 4.6 0"/>',
    'calendar-flame':'<path d="M8 2v4"/><path d="M16 2v4"/><rect width="18" height="18" x="3" y="4" rx="2"/><path d="M3 10h18"/><path d="M12 20c1.5 0 2.6-.9 2.6-2.3 0-.9-.4-1.7-1.2-2.3-.1.7-.5 1.1-.9 1.2-.5-.9-1-1.7-1.9-2.5.1 1.3-.4 2-.9 2.8-.6.8-.6 1.9.4 2.7.5.3 1.1.4 1.9.4Z"/>',
    'calendar-star':'<path d="M8 2v4"/><path d="M16 2v4"/><rect width="18" height="18" x="3" y="4" rx="2"/><path d="M3 10h18"/><path d="m12 13.3 1 2 2.2.3-1.6 1.5.4 2.2-2-1.1-2 1.1.4-2.2-1.6-1.5 2.2-.3Z"/>'
  };
  function icon(name) { return `<svg data-lucide="${name}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${paths[name] || paths.check}</svg>`; }
  function icons() { $$('i[data-lucide]').forEach(el => { el.outerHTML = icon(el.dataset.lucide); }); }
  function toast(message, error = false) { const el = document.createElement('div'); el.className = 'pm-toast' + (error ? ' error' : ''); el.innerHTML = icon(error ? 'alert-triangle' : 'check') + ' ' + esc(message); $('#pm-toasts').append(el); setTimeout(() => el.remove(), 5000); }
  class CustomSelect {
    constructor(select) {
      this.select = select; select.hidden = true;
      this.wrap = document.createElement('div'); this.wrap.className = 'pm-select'; select.after(this.wrap);
      this.wrap.innerHTML = '<button type="button" data-no-action-icon aria-haspopup="listbox" aria-expanded="false"></button><div class="pm-options" hidden><input type="search" aria-label="Buscar opciones" placeholder="Buscar opciones..."><div role="listbox"></div></div>';
      this.button = this.wrap.querySelector('button'); this.panel = this.wrap.querySelector('.pm-options'); this.input = this.wrap.querySelector('input');
      this.button.onclick = () => { const show = this.panel.hidden; $$('.pm-options').forEach(p => p.hidden = true); this.panel.hidden = !show; this.button.setAttribute('aria-expanded', String(show)); if (show) { this.input.value = ''; this.renderOptions(); this.input.focus(); } };
      this.input.oninput = () => this.renderOptions();
      this.wrap.addEventListener('keydown', event => {
        if ((event.key === 'ArrowDown' || event.key === 'ArrowUp') && this.panel.hidden) this.button.click();
        const options = [...this.panel.querySelectorAll('[role=option]')]; const at = options.indexOf(document.activeElement);
        if (event.key === 'ArrowDown' || event.key === 'ArrowUp') { event.preventDefault(); const next = event.key === 'ArrowDown' ? Math.min(at + 1, options.length - 1) : Math.max(at - 1, 0); options[next]?.focus(); }
        if (event.key === 'Enter' && document.activeElement === this.input) { event.preventDefault(); options[0]?.click(); }
        if (event.key === 'Escape') { event.preventDefault(); event.stopPropagation(); this.panel.hidden = true; this.button.focus(); }
      });
      select.addEventListener('change', () => this.update()); this.update();
    }
    update() { this.button.innerHTML = esc(this.select.selectedOptions[0]?.textContent || 'Sin opciones') + icon('chevron-down'); this.button.disabled = this.select.disabled; }
    renderOptions() {
      const list = this.panel.querySelector('[role=listbox]'); list.replaceChildren();
      [...this.select.options].filter(o => fuzzy(o.textContent, this.input.value)).forEach(o => { const b = document.createElement('button'); b.type = 'button'; b.dataset.noActionIcon = ''; b.setAttribute('role', 'option'); b.textContent = o.textContent; b.setAttribute('aria-selected', String(o.selected)); b.onclick = () => { this.select.value = o.value; this.select.dispatchEvent(new Event('change')); this.panel.hidden = true; this.button.setAttribute('aria-expanded', 'false'); this.button.focus(); }; list.append(b); });
    }
  }
  const selects = new Map($$('select').map(el => [el, new CustomSelect(el)]));
  function options(el, rows, selected) { el.innerHTML = rows.map(x => `<option value="${esc(x.id)}">${esc(x.nombre)}</option>`).join(''); if (selected != null) el.value = String(selected); selects.get(el).update(); }
  async function load() {
    const version = ++generation;
    const params = new URLSearchParams({vista:warehouse ? 'almacen' : 'checklist'});
    if (!warehouse) { params.set('turno', $('#pm-turno').value); if ($('#pm-sede').value) params.set('sede', $('#pm-sede').value); }
    if ($('#pm-fecha').value) params.set('entrega', $('#pm-fecha').value);
    const res = await fetch('/api/pedido-maestro?' + params, {credentials:'same-origin'});
    if (!res.ok) throw new Error('No se pudo cargar Pedido Maestro (' + res.status + ').');
    const data = await res.json(); if (version !== generation) return;
    state = data;
    if (!warehouse && !initialShiftLoaded) {
      $('#pm-turno').value = state.turno_inicial || 'dia';
      selects.get($('#pm-turno')).update();
      initialShiftLoaded = true;
    }
    options($('#pm-sede'), state.sedes, state.sede);
    customLists = new Set(state.listas_personalizadas || []);
    // Fecha de entrega por defecto según la vista: /pedidos (Almacén) abre en hoy; /checklist (Sede) en mañana.
    $('#pm-fecha').value ||= state.entrega_default || state.fechas.entrega;
    const dd = s => s.slice(8,10) + '/' + s.slice(5,7);
    $('#pm-stock-excel').href='/pedido-maestro/stock.xlsx?sede='+state.sede;
    order = state.pedidos.find(x => x.id === selectedId && (warehouse || x.turno === $('#pm-turno').value)) || (warehouse ? state.pedidos[0] : state.pedidos.find(x => x.turno === $('#pm-turno').value)) || null;
    const areaPool = enabledAreas();
    if (!warehouse && !areaPool.includes(activeList) && !customLists.has(activeList) && !order?.lineas.some(line => line.lista === activeList)) activeList = areaPool[0] || '';
    if (standardAreas.includes(activeList)) activeArea = activeList;
    state.ventana=order?.ventana||data.ventana;
    if(state.role==='admin_general')$$('[data-pm=extend]').forEach(b=>b.hidden=false);
    selectedId = order?.id;
    $('#pm-open-screen').hidden = warehouse || Boolean(order);
    $('#pm-workspace').hidden = false;
    root.classList.add('pm-open');
    render();
    $('#pm-list-excel').href='/pedido-maestro/lista.xlsx?sede='+(order?.sede||state.sede)+(order?'&pedido='+order.id:'');
    $('#pm-par-excel').href=order?'/pedido-maestro/stock-par.xlsx?pedido='+order.id:'#';
    $('#pm-stock-excel').href='/pedido-maestro/stock.xlsx?sede='+(order?.sede||state.sede);
  }
  async function ensureCurrentOrder() {
    await load();
  }
  async function searchInventory() {
    const query=$('#pm-search').value.trim(), panel=$('#pm-search-results'), version=++searchGeneration;
    if (!query) { panel.hidden=true; panel.replaceChildren(); return; }
    const params=new URLSearchParams({sede:state.sede,q:query});
    try {
      const res=await fetch('/api/pedido-maestro/inventario?'+params,{credentials:'same-origin'});
      const data=await res.json(); if(!res.ok) throw new Error(data.message||'No se pudo buscar en el inventario.');
      if(version!==searchGeneration||query!==$('#pm-search').value.trim())return;
      panel.innerHTML=(data.productos||[]).map(product=>{const exists=order?.lineas.some(line=>line.producto===product.id),canAdd=order?.estado==='Borrador'&&editMode;return `<button type="button" data-no-action-icon data-add-product="${esc(product.id)}" ${exists||!canAdd?'disabled':''}><strong>${esc(product.id)}</strong><span>${esc(product.nombre)}</span>${exists?'<small>Ya está en esta lista</small>':''}</button>`;}).join('')||`<p>${esc(data.message||'No se encontraron productos en el inventario de esta sede.')}</p>`;
      panel.hidden=false;
    } catch(error) { if(version===searchGeneration){panel.innerHTML=`<p>${esc(error.message)}</p>`;panel.hidden=false;} }
  }
  function destinationFromTab() {
    const options=state.area_options||[];
    if(standardAreas.includes(activeList)) return options.find(x=>x.tab===activeList);
    const existing=order.lineas.find(line=>line.lista===activeList);
    return options.find(x=>x.tab===existing?.area&&x.subarea===existing?.subarea)
      || options.find(x=>x.tab===activeArea)
      || options[0];
  }
  function openQuickAdd(productId) {
    if(warehouse||!editMode||order?.estado!=='Borrador') return;
    const product=(state.catalogo||state.inventario||[]).find(item=>item.id===productId);
    if(!product||order.lineas.some(line=>line.producto===productId)) return;
    const general=!activeList||activeList==='Todas las áreas';
    addDestination=general?null:destinationFromTab();
    if(!general&&!addDestination){toast('Configura una subárea para esta pestaña antes de agregar.',true);return;}
    const dialog=$('#pm-add'), destination=$('#pm-add-destination');
    dialog.dataset.product=productId;
    $('#pm-add-product-name').textContent=product.id+' · '+product.nombre;
    dialog.querySelector('[name=fija]').checked=true;
    destination.hidden=!general;
    for(const select of destination.querySelectorAll('select')) select.disabled=!general;
    if(general){
      const areaSelect=destination.querySelector('[name=area]');
      areaSelect.innerHTML='<option value="">Elige área</option>'+[...new Set((state.area_options||[]).map(x=>x.area))].map(area=>`<option value="${esc(area)}">${esc(area)}</option>`).join('');
      destination.querySelector('[name=subarea]').innerHTML='<option value="">Elige subárea</option>';
      const listSelect=destination.querySelector('[name=lista]');
      listSelect.innerHTML='<option value="">Lista predeterminada</option>'+[...customLists].map(name=>`<option value="${esc(name)}">${esc(name)}</option>`).join('');
      for(const select of destination.querySelectorAll('select')) selects.get(select)?.update();
    }
    $('#pm-search-results').hidden=true;
    dialog.showModal();
    $('#pm-add-confirm').focus();
  }
  async function write(action, payload = {}) {
    const res = await fetch('/api/pedido-maestro', {method:'POST', credentials:'same-origin', headers:{'Content-Type':'application/json','X-CSRFToken':window.CSRF_TOKEN || document.querySelector('meta[name="csrf-token"]')?.content || ''}, body:JSON.stringify({action,pedido:order?.id,revision:order?.revision,...payload})});
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.message || (res.status === 409 ? 'La lista cambió. Actualiza antes de guardar.' : 'Acción no permitida ('+res.status+').'));
    if(action==='guardar') draftLines.delete(payload.linea);
    if(action==='picking') draftPicking.clear();
    if(action==='crear') $('#pm-fecha').value=data.pedido.entrega;
    selectedId = data.pedido.id; await load(); toast('Guardado');
  }
  async function run(fn) { if (loading) return; loading = true; root.classList.add('pm-busy'); try { await fn(); } catch(e) { toast(e.message, true); } finally { loading = false; root.classList.remove('pm-busy'); } }
  function saveStock(lineId, value) {
    if (warehouse || value === '') return stockSaveQueue;
    const line = order?.lineas.find(item => item.id === Number(lineId));
    if (!line) return stockSaveQueue;
    const nextValue = String(value);
    if (String(line.actual ?? '') === nextValue && !stockSaving.has(lineId)) return stockSaveQueue;
    stockSaving.set(lineId, nextValue);
    stockSaveQueue = stockSaveQueue.catch(() => {}).then(async () => {
      if (stockSaving.get(lineId) !== nextValue) return;
      const res = await fetch('/api/pedido-maestro', {method:'POST', credentials:'same-origin', headers:{'Content-Type':'application/json','X-CSRFToken':window.CSRF_TOKEN || document.querySelector('meta[name="csrf-token"]')?.content || ''}, body:JSON.stringify({action:'guardar',pedido:order.id,revision:order.revision,linea:Number(lineId),actual:nextValue})});
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.message || 'No se pudo guardar Stock Actual.');
      order = data.pedido;
      state.pedidos = state.pedidos.map(item => item.id === order.id ? order : item);
      if (stockSaving.get(lineId) === nextValue) stockSaving.delete(lineId);
      draftLines.delete(Number(lineId));
    }).catch(error => {
      if (stockSaving.get(lineId) === nextValue) stockSaving.delete(lineId);
      toast(error.message, true);
    });
    return stockSaveQueue;
  }
  function moveStockFocus(input, direction) {
    const visible = $$('#pm-rows input[data-field="actual"]');
    const index = visible.indexOf(input);
    if (index < 0) return;
    saveStock(Number(input.closest('tr').dataset.id), input.value);
    const next = visible[index + direction];
    if (next) { next.focus(); next.select(); }
  }
  function grouped() {
    if (!warehouse) { const current=order.lineas.map(l=>({...l,...(draftLines.get(l.id))})); return current.map(l => ({...l, members:[l]})); }
    // Pedidos Almacén: el consolidado ya llega del backend con TODAS las áreas de la sede
    // y solo los insumos con Pedido Final > 0. Se superponen los borradores locales de picking.
    return (order.consolidado || []).map(group => {
      let entregado = 0, picking = true;
      group.members.forEach(member => { const draft = draftPicking.get(member.id); entregado += draft ? Number(draft.entregado || 0) : Number(member.entregado || 0); picking = picking && (draft ? Boolean(draft.picking) : Boolean(member.picking)); });
      return {...group, entregado, picking};
    });
  }
  function step(value, field, id, disabled=false, name='') { const label=field === 'final' ? 'Cantidad a solicitar' : 'Despachado real'; return `<span class="pm-step"><button type="button" data-step="-1" data-no-action-icon ${disabled?'disabled':''} aria-label="Disminuir ${label} ${esc(name)}">${icon('minus')}</button><input type="number" min="0" step="any" value="${value}" data-field="${field}" data-id="${id}" aria-label="${label} ${esc(name)}" ${disabled?'disabled':''}><button type="button" data-step="1" data-no-action-icon ${disabled?'disabled':''} aria-label="Aumentar ${label} ${esc(name)}">${icon('plus')}</button></span>`; }
  function destinationCell(line) {
    const icons={'Cocina Caliente':'flame','Cocina Fría':'snowflake','Bar':'wine','Salón':'utensils'};
    const amounts=new Map();
    line.members.forEach(member=>{const area=display(member.area);amounts.set(area,(amounts.get(area)||0)+Number(member.pedido||0));});
    const expanded=breakdown||expandedProducts.has(line.producto);
    const entries=[...amounts].sort((a,b)=>standardAreas.indexOf(a[0])-standardAreas.indexOf(b[0]));
    const content=entries.map(([area,amount])=>`<span class="${expanded?'pm-destination-chip':'pm-destination-icon'}" title="${esc(area)} [${amount}]">${icon(icons[area]||'layers')}${expanded?`<span>${esc(area)} <b>[${amount}]</b></span>`:''}</span>`).join('');
    return `<button type="button" class="pm-destinations ${expanded?'expanded':''}" data-expand-product="${esc(line.producto)}" data-no-action-icon aria-expanded="${expanded}" aria-label="${expanded?'Colapsar':'Desglosar'} destinos de ${esc(line.nombre)}">${content}</button>`;
  }
  // Un ticket por cada área habilitada, con una fila compacta por insumo y el mismo
  // agrupado por Categoría que en pantalla (mismo orden: byCategoryName).
  const printSheet = document.createElement('div');
  printSheet.id = 'pm-print-sheet';
  printSheet.setAttribute('aria-hidden', 'true');
  document.body.append(printSheet);
  function printList() {
    if (warehouse || !order) return;
    const fecha = String(order.entrega || '').split('-').reverse().join('/');
    const turno = order.turno === 'dia' ? 'D\u00cdA' : 'NOCHE';
    printSheet.innerHTML = enabledAreas().map(area => {
      // Idéntico orden al de la tabla: agrupado por Categoría y A–Z por insumo.
      const lines = grouped().filter(line => line.area === area).sort(byCategoryName);
      let category;
      const items = lines.map(l => {
        const categoria = l.categoria || SIN_CATEGORIA;
        let head = '';
        if (categoria !== category) {
          category = categoria;
          const count = lines.filter(x => (x.categoria || SIN_CATEGORIA) === categoria).length;
          head = `<tr class="pm-print-category"><th colspan="3">${esc(categoria)} <span>${count} ${count === 1 ? '\u00edtem' : '\u00edtems'}</span></th></tr>`;
        }
        return `${head}<tr><td class="pm-print-product">${esc(l.nombre)}</td><td class="pm-print-number">${l.actual == null ? '&nbsp;' : esc(numFmt(l.actual))}</td><td class="pm-print-number">${Number(l.final || 0) ? esc(numFmt(l.final)) : '&nbsp;'}</td></tr>`;
      }).join('');
      return `<section class="pm-ticket pm-checklist-print"><header class="pm-t-head"><b>CHECKLIST &middot; ${esc(area)}</b><small>${esc(order.sede_nombre || '')} &middot; Turno ${turno} &middot; ${esc(fecha)}</small></header><table><thead><tr><th>Producto</th><th>Stock actual</th><th>A solicitar</th></tr></thead><tbody>${items}</tbody></table></section>`;
    }).join('') + '<div class="pm-print-sign"><span>Realizó el checklist: __________________________</span><span>Firma: ____________________</span></div>';
    if (!enabledAreas().length) return;
    document.body.classList.add('pm-print-mode');
    const done = () => { document.body.classList.remove('pm-print-mode'); window.removeEventListener('afterprint', done); };
    window.addEventListener('afterprint', done);
    window.print();
  }
  // Relevo Día → Noche (/checklist): ticket térmico 80mm con una línea por insumo compartido:
  // [Nombre en negrita] | [Obj. Noche] | [casilla en blanco para el Stock Real 3:30 PM].
  function printRelay() {
    if (warehouse || !order) return;
    const groups = new Map();
    order.lineas.filter(l => l.compartido).forEach(l => { if (!groups.has(l.producto)) groups.set(l.producto, { nombre: l.nombre, objetivo: 0 }); groups.get(l.producto).objetivo += Number(l.objetivo || 0); });
    const items = [...groups.values()].sort((a, b) => a.nombre.localeCompare(b.nombre));
    if (!items.length) return;
    const fecha = String(order.entrega || '').split('-').reverse().join('/');
    const rows = items.map(i => `<li><span class="pm-t-name" title="${esc(i.nombre)}"><b>${esc(i.nombre)}</b></span><span class="pm-t-par">${esc(numFmt(i.objetivo))}</span><span class="pm-t-blank" aria-label="Stock Real 3:30 PM"></span></li>`).join('');
    printSheet.innerHTML = `<section class="pm-ticket"><header class="pm-t-head"><b>RELEVO D\u00cdA \u2192 NOCHE \u00b7 3:30 PM</b><small>${esc(order.sede_nombre || '')} \u00b7 ${esc(fecha)} \u00b7 Obj. Noche | Stock Real</small></header><ul class="pm-t-items">${rows}</ul><div class="pm-t-cut">- - - - - - - - - - - - - - - -</div></section>`;
    document.body.classList.add('pm-print-mode');
    const done = () => { document.body.classList.remove('pm-print-mode'); window.removeEventListener('afterprint', done); };
    window.addEventListener('afterprint', done);
    window.print();
  }
  function render() {
    const editor = !warehouse, emit = ['admin_general','admin_sala'].includes(state.role);
    // Solo la lista en Borrador es editable; el Administrador General puede editar aunque ya esté confirmada.
    const canEditList = !warehouse && Boolean(order) && (order.estado === 'Borrador' || state.role === 'admin_general') && emit;
    if (!canEditList) editMode = false;
    syncEditMode(editMode, canEditList);
    $$('[data-pm]').forEach(b => { const a=b.dataset.pm; if (a==='crear') b.hidden=!editor||Boolean(order); if(a==='emitir'||a==='relevo') b.hidden=!editor||!emit; if(['toggle','picking','cerrar'].includes(a)) b.hidden=!warehouse; if(a==='reabrir_picking')b.hidden=!warehouse||state.role!=='admin_general'||order?.estado!=='Despachado'; if(warehouse&&a==='toggle')b.innerHTML=icon('layers')+(breakdown?'Vista Consolidada':'Desglose por área'); if(a==='extend')b.hidden=state.role!=='admin_general'; if(a==='increments')b.hidden=warehouse||!emit; if(a==='print')b.hidden=warehouse||!emit||!order; });
    const shift=$('#pm-shift-badge'), isDay=(warehouse?order?.turno:$('#pm-turno').value)==='dia'; shift.hidden=true; shift.className='pm-shift-badge '+(isDay?'day':'night'); shift.innerHTML=icon(isDay?'sun':'moon')+'TURNO '+(isDay?'D\u00cdA':'NOCHE');
    const jn=$('#pm-jornada'); if(jn){ const jf=state.fechas||{}; jn.textContent=jf.madrugada?'Madrugada':'Jornada '+(jf.jornada||''); }
    $$('[data-pm]').forEach(b=>{const a=b.dataset.pm;if(a==='emitir')b.disabled=!order||order.estado!=='Borrador';if(a==='relevo')b.disabled=!order||order.turno!=='noche'||order.estado!=='Pendiente';if(['picking','cerrar'].includes(a))b.disabled=!order||!(order.estado==='Pendiente'||order.estado==='Reabierto'&&state.role==='admin_general');});
    $('#pm-orders').innerHTML = '<strong class="pm-orders-title">Listas de todas las sedes</strong>'+state.pedidos.map(o => {const day=o.turno==='dia',hour=o.enviado?Number(o.enviado.slice(11,13)):0,minute=o.enviado?.slice(14,16)||'00',sent=o.enviado?`${hour%12||12}:${minute} ${hour>=12?'PM':'AM'}`:'Sin emitir',picked=o.lineas.filter(x=>x.picking).length,locked=o.estado==='Despachado';return `<button type="button" class="pm-card ${o.id===selectedId?'active':''}" data-order="${o.id}" data-no-action-icon><span class="pm-card-top"><span class="pm-card-identity"><strong>${esc(o.sede_nombre)}</strong><span class="pm-shift-badge ${day?'day':'night'}">${icon(day?'sun':'moon')}TURNO ${day?'D\u00cdA':'NOCHE'}</span></span><span class="pm-badge ${locked?'':' '+(o.tardio?'warn':'')}">${icon(locked?'lock':o.tardio?'alert-triangle':'check')}${locked?'BLOQUEADA':o.enviado?(o.tardio?'TARD\u00cdO':'A TIEMPO'):'PENDIENTE'}</span></span><span class="pm-card-meta"><small>${icon('clock')}${esc(sent)}</small><small>${picked} / ${o.lineas.length} pickeados</small></span><progress max="${o.lineas.length||1}" value="${picked}"></progress></button>`;}).join('') || '<p>No hay pedidos para esta entrega.</p>';
    const win=order?.ventana||state.ventana;const winEl=$('#pm-window');const winText=warehouse?'L\u00edmite env\u00edo: '+(isDay?'8:30 AM':'4:30 PM'):(win?.etiqueta||'Sin pedido');winEl.innerHTML=icon(warehouse?'clock':win?.key==='bloqueado'?'alert-triangle':win?.key==='prorroga'?'clock':'check')+esc(winText);winEl.className='pm-badge '+(warehouse?'warn':win?.key==='bloqueado'?'error':win?.key==='prorroga'?'warn':'');winEl.title=win?.prorroga_hasta?'Extensi\u00f3n hasta '+win.prorroga_hasta:'';
    const delivery=order?.entrega||$('#pm-fecha').value||state.fechas?.entrega;const eventName=(order?.entrega_eventos||state.entrega_eventos||[]).find(x=>x.nombre)?.nombre;const deliveryProfile=order?.perfil_entrega||state.perfil;const profile=['feriado','rush','domingo'].includes(deliveryProfile)?deliveryProfile:'normal';const label={feriado:'Feriado nacional',rush:'Alta demanda / Rush',domingo:'Domingo especial',normal:'Día normal'}[profile];const badge=$('#pm-delivery-profile'),deliveryText=delivery?'Entrega '+delivery.slice(8,10)+'/'+delivery.slice(5,7)+' · '+(eventName?eventName+' · ':'')+label:'';badge.className='pm-badge pm-profile-badge pm-profile-'+profile;badge.innerHTML=delivery?icon({feriado:'calendar-flag',rush:'calendar-flame',domingo:'calendar-star',normal:'sun'}[profile])+`<span>${esc(deliveryText)}</span>`:'';badge.title=deliveryText;
    const admin=state.role==='admin_general';$$('[data-pm=crear],[data-pm=emitir]').forEach(b=>b.disabled=(!order&&b.dataset.pm!=='crear')||(win?.key==='bloqueado'&&!admin));
    const factor={normal:1,feriado:1.2,rush:1.3,domingo:1.35}[profile]||1;$('#pm-banner').hidden=!warehouse||factor===1;$('#pm-banner').innerHTML=icon('alert-triangle')+esc((({feriado:'Feriado +20%',rush:'Rush +30%',domingo:'Domingo especial +35%'})[profile]||'')+' \u00b7 Stock Par \u00d7 '+factor);
    const areaIcon={'Cocina Caliente':'flame','Cocina Fr\u00eda':'snowflake','Bar':'wine','Sal\u00f3n':'utensils'};$('#pm-areas').hidden=warehouse;(order?.lineas||[]).map(l=>l.lista).filter(x=>x&&!standardAreas.includes(x)).forEach(x=>customLists.add(x));$('#pm-areas').innerHTML=[...enabledAreas(),...customLists].map(area=>{const label=display(area),custom=!standardAreas.includes(area),count=order?.lineas.filter(l=>custom?l.lista===area:l.area===area).length||0;return `<button type="button" data-no-action-icon data-area="${esc(area)}" class="${custom?'pm-custom-list ':''}${activeList===area?'active':''}">${custom?icon('book'):icon(areaIcon[label]||'layers')}${esc(label)} <b>[${count}]</b></button>`;}).join('')+(!warehouse?`<button type="button" data-no-action-icon class="pm-new-list" data-pm="new-list">${icon('plus')}Nueva lista</button>`:'');
    $('#pm-areas').querySelectorAll('[data-area]').forEach(b=>b.onclick=()=>{activeList=b.dataset.area;if(standardAreas.includes(activeList))activeArea=activeList;render();});
    $('#pm-status').textContent = order ? `${order.sede_nombre} · Entrega ${order.entrega} · ${order.estado} · Perfil ${profile} · ${order.turno==='dia'?'Despacho 8:30 AM':'Despacho 4:30 PM'}` : 'No hay listas para esta fecha.';
    if (warehouse) { $('#pm-list-excel').href='/pedido-maestro/lista.xlsx?sede='+(order?.sede||state.sede)+(order?'&pedido='+order.id:'');$('#pm-stock-excel').href='/pedido-maestro/stock.xlsx?sede='+(order?.sede||state.sede); }
    for (const format of ['80','A4']) { const a=$('#pm-print'+format); a.hidden=!order; if(order) a.href=`/pedido-maestro/${order.id}/guia?formato=${format==='80'?'80mm':'A4'}`; }
    // Guía de Entrega / Recepción: disponible una vez que Almacén guardó su picking (Despachado Real).
    const entrega=$('#pm-print-entrega'); if(entrega){ const ready=Boolean(order)&&order.estado!=='Borrador'&&(order.estado==='Despachado'||order.lineas.some(l=>l.picking)); entrega.hidden=!ready; if(ready) entrega.href=`/pedido-maestro/${order.id}/guia?formato=80mm&modo=entrega`; }
    // Pedidos Almacén: cada categoría repite su propia cabecera, así que el thead queda vacío.
    $('#pm-head').innerHTML = warehouse ? '' : '<tr>' + ['Producto completo','Área','Unidad','Stock Par (Día)','Stock actual','Sugerido Auto','Cantidad a solicitar','Trazabilidad'].map((t,i)=> i===3 ? `<th class="pm-par-head pm-par-head-${profile}">${esc(t)}</th>` : '<th>'+esc(t)+'</th>').join('') + '</tr>';
    const body = $('#pm-rows'); body.replaceChildren(); if (!order) { if(warehouse) syncPickingActions(); return; } if(order.estado!=='Borrador')$$('[data-pm=emitir]').forEach(b=>b.disabled=true);
    // Confirmado queda bloqueado; el Administrador General conserva la edición plena.
    const editable=(order.estado==='Borrador'||state.role==='admin_general')&&(win?.key!=='bloqueado'||state.role==='admin_general'), dispatchable=order.estado==='Pendiente'||order.estado==='Reabierto'&&state.role==='admin_general';
    const selectAll=$('.pm-select-all');selectAll.hidden=!warehouse||!dispatchable;
    const tableBar=$('#pm-table-bar'); if(tableBar)tableBar.hidden=!warehouse||!dispatchable;
    const searchTerm = $('#pm-search').value.trim();
    const rows=grouped().filter(l=>warehouse?(searchTerm?fuzzy(l.producto+' '+l.nombre,searchTerm):true):(searchTerm?fuzzy(l.producto+' '+l.nombre+' '+l.area,searchTerm):(standardAreas.includes(activeList)?l.area===activeList:l.lista===activeList))).sort(byCategoryName);
    const warehouseHead='<tr class="pm-category-head">'+['BOX','INSUMO / ID','ÁREA','STOCK SEDE','DESPACHO SOLICITADO','DESPACHADO REAL','DIF.'].map(t=>'<th>'+esc(t)+'</th>').join('')+'</tr>';
    let category;
    rows.forEach(l => {
      // /checklist y /pedidos comparten el mismo agrupado por Categoría con encabezado idéntico.
      const categoria=l.categoria||SIN_CATEGORIA;
      if (categoria!==category) { category=categoria; const count=rows.filter(r=>(r.categoria||SIN_CATEGORIA)===category).length; body.insertAdjacentHTML('beforeend',`<tr class="pm-category"><td colspan="${warehouse?7:8}"><span class="pm-category-name">${esc(category)}</span><span class="pm-category-count">${count} ${count===1?'ítem':'ítems'}</span></td></tr>`+(warehouse?warehouseHead:'')); }
      const tr=document.createElement('tr'); tr.dataset.id=l.id; tr.dataset.members=l.members.map(x=>x.id).join(','); if(warehouse&&l.picking)tr.classList.add('is-picked');
      const title=warehouse?`<strong>${esc(l.nombre)}</strong><small style="display:block;color:#666">${esc(l.producto)}</small>`:`<strong>${esc(l.nombre)}</strong><small style="display:block;color:#666">${esc(l.producto)} &middot; ${esc(l.unidad)} &middot; ${esc(l.members.map(x=>`${x.pedido} ${x.area}`).join(' / '))}</small>`;
      if(warehouse) { const diff=Number(l.entregado||0)-Number(l.pedido||0); tr.innerHTML=`<td><input type="checkbox" data-pick ${l.picking?'checked':''} ${dispatchable?'':'disabled'} aria-label="Picking ${esc(l.nombre)}"></td><td>${title}${refBadges(l)}</td><td class="pm-destination-cell">${destinationCell(l)}</td><td class="pm-stock-sede">${l.actual}</td><td class="pm-requested">${l.pedido}</td><td>${step(l.entregado,'entregado',l.id,!dispatchable)}</td><td data-diff class="${diffClass(diff)}"><span class="pm-diff">${diff>0?'+':''}${diff.toFixed(0)}</span></td>`; }
      else {
        const par=parValue(l), puedePar=editable&&editMode;
        const sug=l.actual==null?null:sugeridoValue(par,l.actual);
        const areaValues=[...new Set((state.area_options||[]).map(x=>x.area))];const selectedArea=(state.area_options||[]).find(x=>x.subarea===l.subarea)?.area||'';const subValues=(state.area_options||[]).filter(x=>x.area===selectedArea);
        const areaCell=puedePar?`<div class="pm-config-cell"><select class="pm-area-select" data-field="parent-area" aria-label="Área ${esc(l.nombre)}" required><option value="">Elige área</option>${areaValues.map(a=>`<option value="${esc(a)}" ${a===selectedArea?'selected':''}>${esc(a)}</option>`).join('')}</select><select class="pm-subarea-select" data-field="subarea" aria-label="Subárea ${esc(l.nombre)}" required><option value="">Elige subárea</option>${subValues.map(x=>`<option value="${esc(x.subarea)}" ${x.subarea===l.subarea?'selected':''}>${esc(x.subarea)}</option>`).join('')}</select></div>`:esc(l.area);
        const parCell=puedePar?`<div class="pm-par-cell">${[['normal','Día normal','sun'],['feriado','Feriado nacional','calendar-flag'],['rush','Alta demanda / Rush','calendar-flame'],['domingo','Domingo especial','calendar-star']].map(([key,label,ico])=>`<label class="pm-profile-${key}" title="${label}">${icon(ico)}<input class="pm-par-input" type="number" min="0" step="any" inputmode="decimal" data-field="par-${key}" ${l['manual_'+key]?'data-manual="1"':''} aria-label="Stock Par ${label} ${esc(l.nombre)}" value="${Number(l[key]||0)}"></label>`).join('')}</div>`:par;
        tr.innerHTML=`<td class="pm-insumo"><strong>${esc(l.nombre)}</strong><small style="display:block">${esc(l.producto)}</small>${puedePar?`<button type="button" class="pm-row-remove" data-remove="${l.id}" data-no-action-icon aria-label="Quitar ${esc(l.nombre)}" title="Quitar de la lista predeterminada">${icon('x')}</button>`:''}</td>`+
          `<td data-area-cell>${areaCell}</td>`+
          `<td>${esc(l.unidad||'')}</td>`+
          `<td data-par-cell class="pm-par-col pm-par-col-${profile}">${parCell}</td>`+
          `<td class="pm-stock-cell"><input class="pm-stock-input" type="number" min="0" step="any" inputmode="decimal" data-field="actual" aria-label="Stock actual de ${esc(l.nombre)}" value="${l.actual??''}" ${editable?'':'disabled'}></td>`+
          `<td data-sugerido>${l.actual==null?'—':sugeridoValue(par,l.actual)}</td>`+
          `<td class="pm-request-cell">${step(l.final??0,'final',l.id,!editable,l.nombre)}</td>`+
          `<td>${traceCell(l.final,sug??0)}${refBadges(l)}</td>`;
      }
      body.append(tr);
    });
    if (!rows.length && !searchTerm) body.insertAdjacentHTML('beforeend',`<tr class="pm-empty-row"><td colspan="${warehouse?7:8}"><div class="pm-empty-state"><strong>Esta lista todavía no tiene insumos</strong><span>${editMode?'Busca un insumo por ID o nombre para agregarlo, o importa una lista.':'Activa el lápiz y busca un insumo para agregarlo.'}</span><div>${editMode?`<button type="button" data-empty="import" data-no-action-icon>${icon('upload')}Importar lista</button>`:`${canEditList?`<button type="button" data-empty="edit" data-no-action-icon>${icon('edit-3')}Editar lista</button>`:''}`}</div></div></td></tr>`);
    if (warehouse) syncPickingActions();
    if (!warehouse && searchTerm) {
      const inOrder = new Set(order.lineas.map(line => line.producto));
      (state.catalogo || state.inventario).filter(product => !inOrder.has(product.id) && fuzzy(product.id + ' ' + product.nombre, searchTerm)).slice(0, 50).forEach(product => {
        const tr = document.createElement('tr');
        tr.innerHTML = `<td><strong>${esc(product.nombre)}</strong><small style="display:block">${esc(product.id)} · ${esc(product.unidad || '')} · Inventario de sede</small></td><td colspan="6"></td><td><button type="button" data-no-action-icon data-add-product="${esc(product.id)}" ${editable&&editMode?'':'disabled'}>${icon('plus')}Agregar</button></td>`;
        body.append(tr);
      });
    }
  }
  function syncPickingActions() {
    if (!warehouse) return;
    const canPick=order?.estado==='Pendiente'||order?.estado==='Reabierto'&&state.role==='admin_general', values=canPick?collectDelivery():[];
    const complete=values.length>0&&values.every(row=>row.picking);
    const all=$('#pm-pick-all');all.disabled=!canPick;all.checked=complete;
    all.indeterminate=canPick&&values.some(row=>row.picking)&&!complete;
    const save=$('[data-pm=picking]'), close=$('[data-pm=cerrar]');
    save.hidden=!canPick;close.hidden=!canPick||!complete;
    save.disabled=!canPick;close.disabled=!complete;
    const boxes=$$('#pm-rows [data-pick]'), count=$('#pm-pick-count');
    if(count)count.textContent=`[${boxes.filter(box=>box.checked).length}/${boxes.length}]`;
  }
  function recalc(tr, changed) {
    const line=order.lineas.find(l=>l.id===Number(tr.dataset.id));
    if(warehouse) { const members=tr.dataset.members.split(',').map(Number), group=order.lineas.filter(l=>members.includes(l.id)); let rest=Number(tr.querySelector('[data-field=entregado]').value); const diff=rest-group.reduce((a,l)=>a+l.pedido,0), cell=tr.querySelector('[data-diff]'); cell.innerHTML='<span class="pm-diff">'+((diff>0?'+':'')+diff.toFixed(0))+'</span>'; cell.className=diffClass(diff); tr.classList.toggle('is-picked', tr.querySelector('[data-pick]').checked); group.forEach((l,i)=>{const amount=i===group.length-1?rest:Math.min(rest,l.pedido);rest-=amount;draftPicking.set(l.id,{entregado:amount,picking:tr.querySelector('[data-pick]').checked});}); syncPickingActions(); return; }
    const actualInput=tr.querySelector('[data-field=actual]');
    const actual=actualInput?(actualInput.value===''?null:Number(actualInput.value)):(line.actual??null);
    draftLines.set(line.id,{actual});
    const parInput=tr.querySelector(`[data-field="par-${parField()}"]`);
    const par=parInput?Number(parInput.value||0):parValue(line);
    const sug=actual===null?null:sugeridoValue(par,actual);
    const sugCell=tr.querySelector('[data-sugerido]'); if(sugCell)sugCell.textContent=actual===null?'—':sug;
    const finalInput=tr.querySelector('[data-field=final]');
    // Pedido Final parte del Sugerido Auto y conserva el ajuste manual previo (final − sugerido).
    if(finalInput && changed!=='final') finalInput.value=Math.max(0,(sug??0)+((Number(line.final)||0)-(Number(line.sugerido)||0)));
    const fin=finalInput?Number(finalInput.value||0):(line.final||0);
    const traceTd=tr.querySelector('td:last-child'); if(traceTd)traceTd.innerHTML=traceCell(fin,sug??0);
  }
  root.addEventListener('input', e => { const tr=e.target.closest('tr'); if(/^par-(feriado|rush|domingo)$/.test(e.target.dataset.field||''))e.target.dataset.manual='1';if(tr&&e.target.dataset.field) recalc(tr,e.target.dataset.field); else if(tr&&e.target.dataset.dest) recalc(tr,e.target.dataset.dest); });
  root.addEventListener('change', e => { if (!warehouse && e.target.matches('#pm-rows input[data-field="actual"]')) saveStock(Number(e.target.closest('tr').dataset.id), e.target.value); });
  // Pedidos Almacén: consolida el picking de todas las filas visibles (con borradores locales).
  function collectDelivery() {
    const values = order.lineas.map(l => ({ id: l.id, entregado: l.entregado, picking: l.picking, ...draftPicking.get(l.id) }));
    $$('#pm-rows tr[data-members]').forEach(tr => {
      const ids = tr.dataset.members.split(',').map(Number); let rest = Number(tr.querySelector('[data-field=entregado]')?.value || 0); const pick = tr.querySelector('[data-pick]')?.checked;
      ids.forEach((id, i) => { const line = order.lineas.find(l => l.id === id), value = values.find(l => l.id === id); if (!line || !value) return; value.entregado = i === ids.length - 1 ? rest : Math.min(rest, line.pedido); rest -= value.entregado; value.picking = pick; });
    });
    return values;
  }
  // Guarda DESPACHADO REAL en segundo plano sin re-renderizar toda la tabla.
  let deliverySaveQueue = Promise.resolve(), deliverySaveTimer = 0;
  function saveDelivery() {
    if (!warehouse || !order || !(order.estado==='Pendiente'||order.estado==='Reabierto'&&state.role==='admin_general')) return deliverySaveQueue;
    clearTimeout(deliverySaveTimer);
    deliverySaveTimer = setTimeout(() => {
      const values = collectDelivery();
      deliverySaveQueue = deliverySaveQueue.catch(() => {}).then(async () => {
        const res = await fetch('/api/pedido-maestro', {method:'POST', credentials:'same-origin', headers:{'Content-Type':'application/json','X-CSRFToken':window.CSRF_TOKEN || document.querySelector('meta[name="csrf-token"]')?.content || ''}, body:JSON.stringify({action:'picking',pedido:order.id,revision:order.revision,lineas:values,cerrar:false})});
        const data = await res.json().catch(() => ({}));
        if (!res.ok) throw new Error(data.message || 'No se pudo guardar el despacho.');
        const byId = new Map(values.map(v => [v.id, v]));
        order = {...order, revision: data.pedido.revision, lineas: order.lineas.map(l => byId.has(l.id) ? {...l, entregado: byId.get(l.id).entregado, picking: byId.get(l.id).picking} : l), consolidado: (order.consolidado || []).map(g => { let entregado = 0, picking = true; g.members.forEach(m => { const v = byId.get(m.id); entregado += v ? Number(v.entregado || 0) : Number(m.entregado || 0); picking = picking && (v ? Boolean(v.picking) : Boolean(m.picking)); }); return {...g, entregado, picking}; })};
        draftPicking.clear();
        state.pedidos = state.pedidos.map(item => item.id === order.id ? order : item);
      }).catch(error => { draftPicking.clear(); toast(error.message, true); });
    }, 500);
    return deliverySaveQueue;
  }
  function queueFinalSave(tr, input) {
    clearTimeout(input._pmSaveTimer);
    input._pmSaveTimer = setTimeout(() => {
      const line = order?.lineas.find(l => l.id === Number(tr.dataset.id));
      if (!line) return;
      const actual = tr.querySelector('[data-field="actual"]');
      fetch('/api/pedido-maestro', {method:'POST', credentials:'same-origin', headers:{'Content-Type':'application/json','X-CSRFToken':window.CSRF_TOKEN || document.querySelector('meta[name="csrf-token"]')?.content || ''}, body:JSON.stringify({action:'guardar',pedido:order.id,revision:order.revision,linea:Number(tr.dataset.id),actual:actual && actual.value !== '' ? actual.value : 0,final:input.value === '' ? 0 : input.value})})
        .then(res => res.json().catch(() => ({})).then(data => { if (!res.ok) throw new Error(data.message || 'No se pudo guardar Pedido Final.'); return data; }))
        .then(data => { const updated = data.pedido; if (!updated) return; if (order.lineas.some(l => l.id === Number(tr.dataset.id))) order = {...order, revision: updated.revision, lineas: updated.lineas}; state.pedidos = state.pedidos.map(item => item.id === order.id ? order : item); draftLines.delete(Number(tr.dataset.id)); })
        .catch(error => toast(error.message, true));
    }, 350);
  }
  // Guarda los dos selectores vinculados y las cuatro columnas de perfil.
  function saveConfig(tr) {
      const val = field => { const el = tr.querySelector(`[data-field="${field}"]`); return el ? el.value : undefined; };
      const num = field => { const el = tr.querySelector(`[data-field="${field}"]`); return el && el.value !== '' ? el.value : 0; };
      const parent=val('parent-area'), subarea=val('subarea');if(!parent||!subarea){toast('Selecciona área y subárea antes de guardar.',true);return;}
      const option=(state.area_options||[]).find(x=>x.area===parent&&x.subarea===subarea);if(!option){toast('La subárea no pertenece al área elegida.',true);return;}
      const payload={ linea: Number(tr.dataset.id), normal: num('par-normal'), feriado: num('par-feriado'), rush: num('par-rush'), domingo: num('par-domingo'), manual_feriado: Boolean(tr.querySelector('[data-field=par-feriado]')?.dataset.manual), manual_rush: Boolean(tr.querySelector('[data-field=par-rush]')?.dataset.manual), manual_domingo: Boolean(tr.querySelector('[data-field=par-domingo]')?.dataset.manual), area: option.tab||subarea, subarea };
      configSaveQueue=configSaveQueue.catch(()=>{}).then(async()=>{
        const res=await fetch('/api/pedido-maestro',{method:'POST',credentials:'same-origin',headers:{'Content-Type':'application/json','X-CSRFToken':window.CSRF_TOKEN||document.querySelector('meta[name="csrf-token"]')?.content||''},body:JSON.stringify({action:'par',pedido:order.id,revision:order.revision,...payload})});
        const data=await res.json().catch(()=>({}));
        if(!res.ok)throw new Error(data.message||'No se pudo guardar la configuración.');
        // Parchea el pedido sin recargar la tabla para no perder el foco al navegar con Enter.
        if(data.pedido){order={...order,revision:data.pedido.revision,lineas:data.pedido.lineas};state.pedidos=state.pedidos.map(item=>item.id===order.id?order:item);}
        configSaveFailed=false;
      }).catch(error=>{configSaveFailed=true;toast(error.message,true);});
  }
  function queueConfigSave(tr) {
    clearTimeout(tr._pmConfigTimer);
    tr._pmConfigTimer = setTimeout(() => {tr._pmConfigTimer=null;saveConfig(tr);}, 300);
  }
  root.addEventListener('change', e => {
    if (warehouse) return;
    const input = e.target, tr = input.closest('tr');
    if (!tr || !input.dataset) return;
    const field = input.dataset.field;
    if(field==='parent-area'){const select=tr.querySelector('[data-field=subarea]');const choices=(state.area_options||[]).filter(x=>x.area===input.value);select.innerHTML='<option value="">Elige subárea</option>'+choices.map(x=>`<option value="${esc(x.subarea)}">${esc(x.subarea)}</option>`).join('');return;}
    if(field==='par-normal'){const base=Number(input.value||0),increments=state.incrementos||{feriado:4,rush:2,domingo:3};for(const key of ['feriado','rush','domingo']){const target=tr.querySelector(`[data-field="par-${key}"]`);if(target&&!target.dataset.manual&&Number(target.value)===0)target.value=base+Number(increments[key]||0);}}
    if (['par-normal', 'par-feriado', 'par-rush', 'par-domingo', 'subarea'].includes(field)) { queueConfigSave(tr); return; }
    if (field === 'final') queueFinalSave(tr, input);
  });
  root.addEventListener('change',e=>{if(e.target.matches('[data-pick]'))recalc(e.target.closest('tr'),'picking');});
  $('#pm-pick-all').addEventListener('change',e=>{const canPick=order?.estado==='Pendiente'||order?.estado==='Reabierto'&&state.role==='admin_general';if(!canPick)return;const checked=e.target.checked;order.lineas.forEach(line=>draftPicking.set(line.id,{entregado:draftPicking.get(line.id)?.entregado??line.entregado,picking:checked}));$$('#pm-rows tr[data-members]').forEach(tr=>{const box=tr.querySelector('[data-pick]');if(box)box.checked=checked;recalc(tr,'picking');});syncPickingActions();saveDelivery();});
  root.addEventListener('keydown',e=>{if(warehouse||!e.target.matches('#pm-rows input[data-field="actual"]'))return;if(e.key==='Enter'||e.key==='ArrowDown'||e.key==='ArrowUp'){e.preventDefault();moveStockFocus(e.target,e.key==='ArrowUp'?-1:1);}});
  // STOCK PAR (día): Enter baja a la siguiente fila en el MISMO perfil (día normal/feriado/rush/domingo).
  root.addEventListener('keydown',e=>{const field=e.target.dataset&&e.target.dataset.field;if(!field||!/^par-(normal|feriado|rush|domingo)$/.test(field))return;if(e.key!=='Enter')return;e.preventDefault();e.target.dispatchEvent(new Event('change',{bubbles:true}));const visible=$$(`#pm-rows input[data-field="${field}"]`);const next=visible[visible.indexOf(e.target)+1];if(next){next.focus();next.select();}});
  root.addEventListener('keydown',e=>{if(warehouse||!e.target.matches('#pm-rows input[data-field="final"]'))return;const input=e.target;if(e.key==='ArrowLeft'||e.key==='ArrowRight'){e.preventDefault();input.value=Math.max(0,Number(input.value||0)+(e.key==='ArrowRight'?1:-1));input.dispatchEvent(new Event('change',{bubbles:true}));}else if(e.key==='Enter'){e.preventDefault();input.dispatchEvent(new Event('change',{bubbles:true}));const visible=$$('#pm-rows input[data-field="final"]');let next=visible[visible.indexOf(input)+1];if(!next&&!$('#pm-search').value){const tabs=enabledAreas(),index=tabs.indexOf(activeList);const following=tabs.slice(index+1).find(tab=>order.lineas.some(line=>line.area===tab));if(following){activeList=following;render();next=$('#pm-rows input[data-field="final"]');}}if(next){next.focus();next.select();}}});
  root.addEventListener('keydown',e=>{const input=e.target;if(!input.matches('#pm-rows input[data-field="entregado"]'))return;if(e.key==='ArrowLeft'||e.key==='ArrowRight'){e.preventDefault();input.value=Math.max(0,Number(input.value||0)+(e.key==='ArrowRight'?1:-1));input.dispatchEvent(new Event('input',{bubbles:true}));saveDelivery();}else if(e.key==='Enter'){e.preventDefault();recalc(input.closest('tr'),'entregado');saveDelivery();const visible=$$('#pm-rows input[data-field="entregado"]');const next=visible[visible.indexOf(input)+1];if(next){next.focus();next.select();}}});
  root.addEventListener('click',e=>{if(!warehouse||e.target.closest('button,input,a,label'))return;const row=e.target.closest('#pm-rows tr[data-id]');if(!row)return;const product=order?.lineas.find(line=>line.id===Number(row.dataset.id))?.producto;if(!product)return;expandedProducts.has(product)?expandedProducts.delete(product):expandedProducts.add(product);render();});
  root.addEventListener('click', e => {
    const btn=e.target.closest('button'); if(!btn)return;
    if(btn.dataset.pmMenu){const menu=$('#pm-'+btn.dataset.pmMenu+'-options'),show=menu.hidden;$$('.pm-file-options').forEach(x=>x.hidden=true);$$('[data-pm-menu]').forEach(x=>x.setAttribute('aria-expanded','false'));menu.hidden=!show;btn.setAttribute('aria-expanded',String(show));return;}
    if(btn.dataset.expandProduct){const product=btn.dataset.expandProduct;expandedProducts.has(product)?expandedProducts.delete(product):expandedProducts.add(product);render();$$('[data-expand-product]').find(el=>el.dataset.expandProduct===product)?.focus();return;}
    if(btn.dataset.empty){ const kind=btn.dataset.empty; if(kind==='edit'){setEditMode(true);return;} if(kind==='import'){$('#pm-template').href='/pedido-maestro/plantilla.xlsx?sede='+state.sede;$('#pm-import').showModal();return;} return; }
    if(btn.dataset.pm==='open-list'){run(async()=>{await load();if (!order) { const delivery=$('#pm-fecha').value||state.fechas.entrega, day=new Date(delivery+'T00:00:00Z');day.setUTCDate(day.getUTCDate()-1);await write('crear',{sede:Number($('#pm-sede').value),turno:$('#pm-turno').value,jornada:day.toISOString().slice(0,10)}); }});return;}
    if(btn.dataset.pm==='new-list'){ $('#pm-new-list-form').reset(); $('#pm-new-list').showModal(); $('#pm-new-list [name=nombre]').focus(); return; }
    if(btn.dataset.order) { selectedId=Number(btn.dataset.order);order=state.pedidos.find(o=>o.id===selectedId);render();return; }
    if(btn.dataset.addProduct) { openQuickAdd(btn.dataset.addProduct);return; }
    if(btn.dataset.remove) { const line=Number(btn.dataset.remove); if(!line)return; run(()=>write('quitar',{linea:line}));return; }
    if(btn.dataset.step) { const input=btn.parentElement.querySelector('input');input.value=Math.max(0,Number(input.value)+Number(btn.dataset.step));recalc(btn.closest('tr'),input.dataset.field);if(!warehouse&&input.dataset.field==='final')input.dispatchEvent(new Event('change',{bubbles:true}));return; }
    if(btn.dataset.save) { const tr=btn.closest('tr'), actual=tr.querySelector('[data-field=actual]'), final=tr.querySelector('[data-field=final]'); if(actual.value!==''&&!actual.reportValidity()||!final.reportValidity())return;run(()=>write('guardar',{linea:Number(btn.dataset.save),actual:actual.value===''?0:actual.value,final:final.value}));return; }
    const action=btn.dataset.pm;
    if(action==='cancel'){btn.closest('dialog').close();return;}
    if(action==='refresh'){run(load);return;}
    if(action==='increments'){for(const key of ['feriado','rush','domingo'])$('#pm-increments-form').elements[key].value=state.incrementos[key];$('#pm-increments').showModal();return;}
    if(action==='crear'){run(()=>write('crear',{sede:Number($('#pm-sede').value),turno:$('#pm-turno').value}));return;}
    if(action==='import'){$('#pm-template').href='/pedido-maestro/plantilla.xlsx?sede='+state.sede;$('#pm-import').showModal();return;}
    // Importar Stock par: el Administrador General puede abrirlo siempre, incluso con la
    // lista ya enviada o la ventana bloqueada. Para el resto de roles se exige lista editable.
    if(action==='import-par'){if(!order||(state.role!=='admin_general'&&(order.estado!=='Borrador'||state.ventana?.key==='bloqueado'))){toast('Abre una lista editable para importar Stock par.',true);return;}$('#pm-import-par-form').reset();$('#pm-import-par-preview').replaceChildren();$('#pm-import-par [data-pm=apply-par]').disabled=true;$('#pm-import-par').showModal();return;}
    if(!order)return;
    if(action==='edit'){setEditMode(!editMode);return;}
    if(action==='print'){printList();return;}
    if(action==='print-relay'){printRelay();return;}
    if(action==='extend'){e.stopPropagation();$('#pm-extend').showModal();return;}
    if(action==='toggle'){breakdown=!breakdown;btn.innerHTML=icon('layers')+(breakdown?'Vista Consolidada':'Desglose por área');render();}
    if(action==='emitir')run(async()=>{await stockSaveQueue;if(order.lineas.some(l=>l.actual===null))throw new Error('Registra Stock Actual en todos los insumos antes de enviar.');await write('emitir');});
    if(action==='relevo') {
      const groups=new Map();order.lineas.filter(l=>l.compartido).forEach(l=>{if(!groups.has(l.producto))groups.set(l.producto,{...l,objetivo:0,final:0});let g=groups.get(l.producto);g.objetivo+=l.objetivo;g.final+=l.final;});
      $('#pm-relay-rows').innerHTML=[...groups.values()].map(l=>`<label style="display:block;margin:8px 0">${esc(l.nombre)} · Objetivo Noche ${l.objetivo} <input type="number" min="0" step="any" required data-product="${esc(l.producto)}" data-objective="${l.objetivo}" data-original="${l.final}" aria-label="Stock Real Relevo ${esc(l.nombre)}"><span class="pm-badge" data-impact></span></label>`).join('')||'<p>No hay insumos compartidos Día / Noche para esta entrega.</p>';$('#pm-relay').showModal();$('#pm-relay input')?.focus();
    }
    if(action==='picking'||action==='cerrar')run(async()=>{clearTimeout(deliverySaveTimer);await deliverySaveQueue.catch(()=>{});await write('picking',{lineas:collectDelivery(),cerrar:action==='cerrar'});});
    if(action==='reabrir_picking'&&state.role==='admin_general')run(()=>write('reabrir_picking'));
  });
  $('#pm-relay-rows').addEventListener('input',e=>{const input=e.target;if(!input.dataset.product)return;const adjusted=Math.max(0,Number(input.dataset.objective)-Number(input.value)),delta=adjusted-Number(input.dataset.original),badge=input.parentElement.querySelector('[data-impact]');badge.classList.toggle('warn',delta>0);badge.innerHTML=icon(delta>0?'alert-triangle':'check')+`Envío ${adjusted} · ${delta>0?'+':''}${delta} ${delta>0?'reposición / evita quiebre':'ahorro / evita merma'}`;});
  $('#pm-add [name=area]').onchange=e=>{const select=$('#pm-add [name=subarea]');select.innerHTML='<option value="">Elige subárea</option>'+(state.area_options||[]).filter(x=>x.area===e.target.value).map(x=>`<option value="${esc(x.subarea)}">${esc(x.subarea)}</option>`).join('');selects.get(select)?.update();};
  $('#pm-add-confirm').addEventListener('keydown',e=>{if(e.key==='Enter'){e.preventDefault();$('#pm-add-form').requestSubmit(e.currentTarget);}});
  $('#pm-add-form').onsubmit=e=>{e.preventDefault();const form=new FormData(e.target),general=!$('#pm-add-destination').hidden,option=general?(state.area_options||[]).find(x=>x.area===form.get('area')&&x.subarea===form.get('subarea')):addDestination;if(!option){toast('Selecciona área y subárea.',true);return;}const product=$('#pm-add').dataset.product,lista=general?form.get('lista')||'':standardAreas.includes(activeList)?'':activeList;run(async()=>{await write('agregar',{producto:product,area:option.tab,subarea:option.subarea,lista,normal:0,sabado:0,feriado:0,rush:0,domingo:0,fija:form.has('fija')});$('#pm-add').close();$('#pm-search').value='';$('#pm-search-results').hidden=true;render();$('#pm-search').focus();});};
  $('#pm-import').querySelector('form').addEventListener('submit',async e=>{
    e.preventDefault();const fd=new FormData(e.currentTarget);fd.set('sede',state.sede);fd.set('turno',$('#pm-turno').value);if(order)fd.set('pedido',order.id);fd.set('lista',e.currentTarget.elements.lista.value);
    try{
      const res=await fetch('/api/pedido-maestro/importar-excel',{method:'POST',body:fd,headers:{'X-CSRFToken':window.CSRF_TOKEN||document.querySelector('meta[name="csrf-token"]')?.content||''}});const data=await res.json();if(!res.ok)throw Error(data.message);
      const noEncontradas=data.no_encontradas||[];
      root.dataset.importRows=JSON.stringify(data.validas);const cards=[...(data.validas||[]).map(x=>`<article class="pm-import-card valid"><header><strong>Fila ${x.fila}: se importará</strong><span>Válida</span></header><p><b>ID ${esc(x.producto)}</b> · ${esc(x.nombre||'')}</p><small>Área: ${esc(x.area||'Sin especificar')} · Subárea: ${esc(x.subarea||'Sin especificar')}</small></article>`),...noEncontradas.map(x=>`<article class="pm-import-card error missing"><header><strong>Fila ${x.fila}: no se importará</strong><span>No encontrada</span></header><p><b>ID ${esc(x.producto||'Sin ID')}</b> ${esc(x.nombre||'')}</p><small>${esc(x.mensaje)}</small></article>`),...(data.errores||[]).map(x=>`<article class="pm-import-card error"><header><strong>Fila ${x.fila}: no se importará</strong><span>Error</span></header><p><b>ID ${esc(x.producto||'Sin ID')}</b> ${esc(x.nombre||'')}</p><small>${esc(x.mensaje)}</small></article>`)];
      $('#pm-import-preview').innerHTML=`<p><b>${data.validas.length}</b> válidas · <b>${noEncontradas.length}</b> no encontradas en el inventario de esta sede · <b>${data.errores.length}</b> errores. Al confirmar se importarán solo las filas válidas.</p><div class="pm-import-cards">${cards.join('')}</div>`;$('#pm-import [data-pm=apply-import]').disabled=!data.validas.length;
    }catch(err){toast(err.message,true);}
  });
  const dropzone=$('#pm-import .pm-dropzone'), uploadInput=$('#pm-import-form [name=archivo]');
  ['dragenter','dragover'].forEach(type=>dropzone.addEventListener(type,e=>{e.preventDefault();dropzone.classList.add('dragover');}));
  ['dragleave','drop'].forEach(type=>dropzone.addEventListener(type,e=>{e.preventDefault();dropzone.classList.remove('dragover');}));
  dropzone.addEventListener('drop',e=>{const file=e.dataTransfer.files?.[0];if(file)uploadInput.files=e.dataTransfer.files;});
  $('#pm-import [data-pm=apply-import]').onclick=()=>run(async()=>{const imported=JSON.parse(root.dataset.importRows||'[]');const name=$('#pm-import-form').elements.lista.value.trim();const remaining=(order?.lineas||[]).filter(l=>l.lista!==name).map(l=>({producto:l.producto,area:l.area,subarea:l.subarea,lista:l.lista,normal:l.normal,sabado:l.sabado,feriado:l.feriado,rush:l.rush,domingo:l.domingo,manual_feriado:l.manual_feriado,manual_rush:l.manual_rush,manual_domingo:l.manual_domingo}));const merged=[...remaining,...imported.map(l=>({...l,lista:name,normal:0,sabado:0,feriado:0,rush:0,domingo:0}))];const delivery=$('#pm-fecha').value||state.fechas.entrega,day=new Date(delivery+'T00:00:00Z');day.setUTCDate(day.getUTCDate()-1);await write('importar',{sede:Number($('#pm-sede').value),turno:$('#pm-turno').value,jornada:day.toISOString().slice(0,10),lineas:merged});activeList=name;customLists.add(name);render();$('#pm-import').close();});
  let parPreview=null;
  $('#pm-import-par-form').onsubmit=async e=>{e.preventDefault();const fd=new FormData(e.currentTarget);fd.set('pedido',order.id);parPreview=null;$('#pm-import-par [data-pm=apply-par]').disabled=true;try{const res=await fetch('/api/pedido-maestro/stock-par/preview',{method:'POST',credentials:'same-origin',headers:{'X-CSRFToken':window.CSRF_TOKEN||document.querySelector('meta[name="csrf-token"]')?.content||''},body:fd});const data=await res.json();if(!res.ok)throw Error(data.message||'No se pudo validar el archivo.');parPreview=data;const cards=[...data.validas.map(x=>`<article class="pm-import-card valid"><strong>Fila ${x.fila}: ${esc(x.id)} · ${esc(x.nombre)}</strong><p>${['normal','feriado','rush','domingo'].map(k=>esc(x[k])).join(' / ')}</p></article>`),...data.errores.map(x=>`<article class="pm-import-card error"><strong>Fila ${x.fila}: ${esc(x.id||'Sin ID')}</strong><p>${esc(x.mensaje)}</p></article>`)];$('#pm-import-par-preview').innerHTML=`<p>${data.validas.length} válidas · ${data.errores.length} errores</p><div class="pm-import-cards">${cards.join('')}</div>`;$('#pm-import-par [data-pm=apply-par]').disabled=!data.validas.length||Boolean(data.errores.length);}catch(error){toast(error.message,true);}};
  $('#pm-import-par [data-pm=apply-par]').onclick=()=>run(async()=>{if(!parPreview||parPreview.errores.length)return;const res=await fetch('/api/pedido-maestro/stock-par/apply',{method:'POST',credentials:'same-origin',headers:{'Content-Type':'application/json','X-CSRFToken':window.CSRF_TOKEN||document.querySelector('meta[name="csrf-token"]')?.content||''},body:JSON.stringify({pedido:order.id,revision:parPreview.revision,filas:parPreview.validas})});const data=await res.json();if(!res.ok)throw Error(data.message||'No se pudo importar Stock par.');$('#pm-import-par').close();await load();toast('Stock par actualizado');});
  $('#pm-new-list-form').onsubmit=e=>{e.preventDefault();const name=new FormData(e.currentTarget).get('nombre').trim();if(!name)return;run(async()=>{const res=await fetch('/api/pedido-maestro/listas',{method:'POST',credentials:'same-origin',headers:{'Content-Type':'application/json','X-CSRFToken':window.CSRF_TOKEN||document.querySelector('meta[name="csrf-token"]')?.content||''},body:JSON.stringify({sede:state.sede,nombre:name})});const data=await res.json().catch(()=>({}));if(!res.ok)throw Error(data.message||'No se pudo guardar la lista.');customLists.add(data.lista.nombre);state.listas_personalizadas=[...customLists];activeList=data.lista.nombre;$('#pm-new-list').close();render();});};
  $('#pm-extend-form').onsubmit=e=>{e.preventDefault();run(async()=>{const form=new FormData(e.currentTarget);const res=await fetch('/api/pedido-maestro/prorroga',{method:'POST',headers:{'Content-Type':'application/json','X-CSRFToken':window.CSRF_TOKEN||''},body:JSON.stringify({sede:state.sede,jornada:order?.jornada||state.fechas.jornada,turno:$('#pm-turno').value,horas:form.get('horas'),corte:form.get('corte')||null})});const data=await res.json();if(!res.ok)throw Error(data.message);await load();$('#pm-extend').close();toast('Plazo extendido');});};
  $('#pm-increments-form').onsubmit=e=>{e.preventDefault();run(async()=>{const form=new FormData(e.currentTarget);const incrementos=Object.fromEntries(['feriado','rush','domingo'].map(k=>[k,Number(form.get(k))]));const res=await fetch('/api/admin/sede-subareas',{method:'POST',credentials:'same-origin',headers:{'Content-Type':'application/json','X-CSRFToken':window.CSRF_TOKEN||''},body:JSON.stringify({id_sede:state.sede,incrementos})});const data=await res.json();if(!res.ok)throw Error(data.message);state.incrementos=data.incrementos;$('#pm-increments').close();toast('Incrementos guardados');});};
  $('#pm-relay-form').onsubmit=e=>{e.preventDefault();run(async()=>{const stocks={};$$('#pm-relay-rows input').forEach(el=>stocks[el.dataset.product]=el.value);await write('relevo',{stocks});$('#pm-relay').close();});};
  $('#pm-search').oninput=()=>{render();clearTimeout(searchTimer);searchTimer=setTimeout(searchInventory,160);};
  $('#pm-search').onkeydown=e=>{if(e.key==='Enter'&&!$('#pm-search-results').hidden){e.preventDefault();$('#pm-search-results').querySelector('button:not(:disabled)')?.click();}};
  $('#pm-sede').onchange=()=>{selectedId=null;run(ensureCurrentOrder);};$('#pm-fecha').onchange=()=>{selectedId=null;run(ensureCurrentOrder);};
  $('#pm-turno').onchange=()=>{if(warehouse){order=state?.pedidos.find(o=>o.turno===$('#pm-turno').value)||null;selectedId=order?.id;render();return;}order=null;selectedId=null;run(ensureCurrentOrder);};
  document.addEventListener('click',e=>{if(!e.target.closest('.pm-select'))$$('.pm-options').forEach(p=>p.hidden=true);if(!e.target.closest('.pm-file-menu')||e.target.closest('.pm-file-options')){$$('.pm-file-options').forEach(p=>p.hidden=true);$$('[data-pm-menu]').forEach(b=>b.setAttribute('aria-expanded','false'));}});
  window.addEventListener('pedido-toast', e => toast(e.detail, true));
  document.querySelectorAll('form[data-pm-confirm]').forEach(form => form.addEventListener('submit', e => {
    if (form.dataset.confirmed === 'true') return;
    e.preventDefault();
    const dialog=document.createElement('dialog');
    dialog.innerHTML='<p>'+esc(form.dataset.pmConfirm)+'</p><button type="button" data-no-action-icon>'+icon('x')+'Cancelar</button> <button type="button" data-no-action-icon>'+icon('check')+'Eliminar</button>';
    root.append(dialog); const buttons=dialog.querySelectorAll('button');
    buttons[0].onclick=()=>dialog.close(); buttons[1].onclick=()=>{form.dataset.confirmed='true';dialog.close();form.requestSubmit();};
    dialog.addEventListener('close',()=>dialog.remove());dialog.showModal();buttons[0].focus();
  }));
  if(warehouse){const top=$('.pm-toolbar-top');$('#pm-stock-excel').hidden=false;top.append($('#pm-list-excel'),$('#pm-stock-excel'),top.querySelector('[data-pm=refresh]'));}
  icons();
  opened=true;run(load);
})();




