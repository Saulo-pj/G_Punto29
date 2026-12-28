/* Reporte de Incidencias: personal real, reparto de descuento, evidencia y guardado. */
(function () {
    const root = document.querySelector('#incidenciasPage');
    if (!root) return;
    const form = root.querySelector('#incidencia-form'), fields = form.elements;
    const $ = selector => root.querySelector(selector);
    const status = $('#incidencia-status'), personSearch = $('#incidencia-person-search'), personResults = $('#incidencia-person-results');
    const selected = new Map();
    const tipoSelect = fields.incidencia, tipoOtroPanel = $('#incidencia-otro-panel'), tipoOtroInput = $('#incidencia-otro-input'), guardarTipoBtn = $('#incidencia-guardar-tipo'), tipoStatus = $('#incidencia-tipo-status');
    let people = [], subareas = [], photo = null, previewUrl = '', manualAmount = false;
    let saving = false, ready = false, loadSequence = 0, savingType = false;
    const money = value => Number(value || 0).toFixed(2);
    const token = () => window.crypto?.randomUUID ? window.crypto.randomUUID() : `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 12)}`;
    function now() { fields.hora.value = new Intl.DateTimeFormat('en-GB', {timeZone:'America/Lima', hour:'2-digit', minute:'2-digit', hour12:false}).format(new Date()); }
    function notify(message) { status.textContent = message; }
    async function api(url, options = {}) {
        const headers = {...(options.headers || {}), 'X-Requested-With': 'XMLHttpRequest'};
        const response = await fetch(url, {credentials:'same-origin', cache:'no-store', ...options, headers});
        if (response.redirected) throw new Error('La sesión venció. Recarga e inicia sesión.');
        let data;
        try { data = await response.json(); } catch (_) { throw new Error(`El servidor no devolvió una respuesta válida (HTTP ${response.status}).`); }
        if (!response.ok) throw new Error(data.message || data.error || 'No se pudo completar la operación.');
        return data;
    }
    function buttons() { form.querySelectorAll('[type=submit]').forEach(b => b.disabled = saving || !ready || form.dataset.canInsert !== 'true'); }
    function option(select, value, text) { const item = document.createElement('option'); item.value = value; item.textContent = text; select.append(item); }
    const normalizeText = value => String(value || '').normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase();
    function personMatches(person, query) {
        const haystack = normalizeText([person.nombre, person.apellido, person.cargo].filter(Boolean).join(' '));
        return normalizeText(query).split(/\s+/).filter(Boolean).every(token => haystack.includes(token));
    }
    function comparePeople(a, b) {
        const sameSedeA = String(a.sedeId) === String(fields.sede.value) ? 0 : 1;
        const sameSedeB = String(b.sedeId) === String(fields.sede.value) ? 0 : 1;
        const sameTurnoA = String(a.turnoId) === String(fields.turno.value) ? 0 : 1;
        const sameTurnoB = String(b.turnoId) === String(fields.turno.value) ? 0 : 1;
        return sameSedeA - sameSedeB || sameTurnoA - sameTurnoB || String(a.nombre || '').localeCompare(String(b.nombre || ''), 'es', {sensitivity:'base'});
    }
    function renderChips() {
        const chips = $('#incidencia-people-chips'); chips.replaceChildren();
        selected.forEach(p => {
            const chip = document.createElement('span'); chip.className = 'incidencia-person-chip';
            const text = document.createElement('span'); text.textContent = `${p.nombre} · ${p.cargo}`;
            const remove = document.createElement('button'); remove.type = 'button'; remove.textContent = '×'; remove.dataset.noActionIcon = 'true'; remove.setAttribute('aria-label', `Quitar a ${p.nombre}`);
            remove.addEventListener('click', () => {selected.delete(p.id); renderPeople(); recalculate();});
            chip.append(text, remove); chips.append(chip);
        });
    }
    function closePersonDropdown() {
        if (!personResults) return;
        personResults.hidden = true;
        personSearch?.setAttribute('aria-expanded', 'false');
    }
    function addPerson(person) {
        if (!person) return;
        selected.set(person.id, person);
        if (personSearch) personSearch.value = '';
        closePersonDropdown();
        renderPeople(); recalculate();
        personSearch?.focus();
    }
    function createPersonalLink(query) {
        const base = (form.dataset.horariosUrl || '').trim() || '/horarios';
        const link = document.createElement('a');
        link.className = 'person-create-link';
        link.href = `${base}?crear_personal=1&nombre=${encodeURIComponent(query)}`;
        link.textContent = 'Crear personal';
        return link;
    }
    function renderPersonResults() {
        const query = personSearch.value.trim();
        const matches = people.filter(p => !selected.has(p.id) && personMatches(p, query)).sort(comparePeople);
        personResults.replaceChildren();
        if (matches.length) {
            matches.forEach(p => {
                const btn = document.createElement('button'); btn.type = 'button'; btn.className = 'person-option'; btn.setAttribute('role', 'option'); btn.dataset.personId = p.id;
                const name = document.createElement('strong'); name.textContent = p.nombre;
                const meta = document.createElement('small');
                const sameSede = String(p.sedeId) === String(fields.sede.value);
                const sameTurno = String(p.turnoId) === String(fields.turno.value);
                meta.textContent = `${p.cargo || 'Sin cargo'}${sameSede ? (sameTurno ? ' · Esta sede/turno' : ' · Esta sede') : ''}`;
                btn.append(name, meta);
                btn.addEventListener('mousedown', e => e.preventDefault());
                btn.addEventListener('click', () => addPerson(p));
                personResults.append(btn);
            });
        } else if (query) {
            const empty = document.createElement('div'); empty.className = 'person-empty';
            const message = document.createElement('span'); message.textContent = 'No se encontró ese trabajador';
            empty.append(message, createPersonalLink(query));
            personResults.append(empty);
        } else {
            const empty = document.createElement('div'); empty.className = 'person-empty'; empty.textContent = 'No hay trabajadores disponibles.';
            personResults.append(empty);
        }
        personResults.hidden = false;
        personSearch.setAttribute('aria-expanded', 'true');
    }
    function renderPeople(openList = false) {
        renderChips();
        if (!personResults) return;
        if (openList || !personResults.hidden) renderPersonResults();
    }
    function recalculate() {
        const discount = fields.descuento.value === 'si';
        $('#incidencia-amount-label').hidden = !discount; fields.monto.disabled = !discount; fields.monto.required = discount;
        const amount = discount ? Number(fields.monto.value || 0) : 0, count = selected.size;
        const each = count ? amount / count : 0;
        const uneven = count > 0 && Math.round(amount * 100) % count !== 0;
        const rounding = uneven ? ' (aprox.; el céntimo restante se reparte entre los primeros seleccionados)' : '';
        $('#incidencia-cost-total').textContent = `S/ ${money(amount)}`;
        $('#incidencia-people-note').textContent = `${count} persona(s) involucrada(s)` + (discount && count ? ` · Se dividirá el descuento equitativamente (S/ ${money(each)} c/u)${rounding}` : ' · Sin descuento asignado.');
        $('#incidencia-split').textContent = discount ? count >= 2 ? `S/ ${money(each)} por persona (dividido entre ${count})${rounding}` : count === 1 ? `S/ ${money(each)} para la persona seleccionada` : 'Selecciona al menos un involucrado.' : '';
        $('#incidencia-discount-badge').textContent = discount && count ? `✓ Descuento asignado: S/ ${money(each)} c/u (${count} ${count === 1 ? 'persona' : 'personas'})${uneven ? ' · aprox.' : ''}` : 'Sin descuento al personal';
    }
    function renderSubareas() {
        fields.subarea_id.replaceChildren(); option(fields.subarea_id, '', 'Seleccionar puesto');
        subareas.filter(p => String(p.areaId) === fields.area_id.value).forEach(p => option(fields.subarea_id, p.id, p.nombre));
    }
    function syncTipoOtro() {
        const isOtro = tipoSelect?.value === 'Otro';
        if (tipoOtroPanel) tipoOtroPanel.hidden = !isOtro;
        if (!isOtro) { if (tipoStatus) tipoStatus.textContent = ''; if (tipoOtroInput) tipoOtroInput.value = ''; }
    }
    async function guardarTipoIncidencia() {
        if (savingType || !tipoSelect || !tipoOtroInput) return;
        const nombre = tipoOtroInput.value.trim();
        if (!nombre) { if (tipoStatus) tipoStatus.textContent = 'Escribe el nuevo tipo de incidencia.'; tipoOtroInput.focus(); return; }
        savingType = true; if (guardarTipoBtn) guardarTipoBtn.disabled = true; if (tipoStatus) tipoStatus.textContent = 'Guardando tipo…';
        try {
            const data = await api('/incidencias/tipos', {
                method: 'POST',
                headers: {'Content-Type': 'application/json', 'X-CSRFToken': fields.csrf_token.value},
                body: JSON.stringify({nombre}),
            });
            if (!data.ok || !data.tipo) throw new Error(data.message || 'No se pudo guardar el tipo de incidencia.');
            const tipos = Array.isArray(data.tipos) ? data.tipos : [];
            if (tipos.length) {
                tipoSelect.replaceChildren();
                tipos.forEach(t => option(tipoSelect, t, t));
            } else if (![...tipoSelect.options].some(o => o.value === data.tipo)) {
                const otroOption = [...tipoSelect.options].find(o => o.value === 'Otro') || null;
                const item = document.createElement('option'); item.value = data.tipo; item.textContent = data.tipo;
                tipoSelect.insertBefore(item, otroOption);
            }
            tipoSelect.value = data.tipo;
            tipoSelect.dispatchEvent(new Event('change', {bubbles: true}));
            window.Punto29CustomSelect?.refresh?.();
            notify(`Tipo de incidencia "${data.tipo}" guardado y seleccionado.`);
        } catch (error) {
            if (tipoStatus) tipoStatus.textContent = error.message;
        } finally {
            savingType = false; if (guardarTipoBtn) guardarTipoBtn.disabled = false;
        }
    }
    async function loadContext() {
        const sequence = ++loadSequence; ready = false; buttons();
        try {
            const params = new URLSearchParams({sede:fields.sede.value, turno:fields.turno.value});
            const workers = await api(`/incidencias/personal?${params}`);
            if (sequence !== loadSequence) return;
            people = workers;
            selected.forEach((p, id) => { if (!people.some(w => w.id === id)) selected.delete(id); });
            renderPeople(); recalculate(); ready = true;
        } catch (error) { if (sequence === loadSequence) notify(error.message); }
        finally { if (sequence === loadSequence) buttons(); }
    }
    function setPhoto(file) {
        if (file && (!['image/jpeg','image/png','image/webp'].includes(file.type) || file.size > 5 * 1024 * 1024)) {
            notify('Selecciona una imagen JPG, PNG o WebP de hasta 5 MB.'); $('#incidencia-photo').value = ''; return;
        }
        photo = file; if (previewUrl) URL.revokeObjectURL(previewUrl);
        previewUrl = file ? URL.createObjectURL(file) : '';
        $('#incidencia-preview').hidden = !file; $('#incidencia-remove-photo').hidden = !file;
        if (file) $('#incidencia-preview').src = previewUrl; else { $('#incidencia-preview').removeAttribute('src'); $('#incidencia-photo').value = ''; }
    }
    function clear() {
        const context = {fecha:fields.fecha.value, sede:fields.sede.value, turno:fields.turno.value};
        form.reset(); Object.entries(context).forEach(([key,value]) => fields[key].value = value);
        selected.clear(); manualAmount = false; setPhoto(null); fields.clave_envio.value = token(); now();
        if (personSearch) personSearch.value = '';
        closePersonDropdown();
        if (tipoOtroInput) tipoOtroInput.value = '';
        syncTipoOtro();
        renderPeople(); renderSubareas(); recalculate();
    }
    personSearch.addEventListener('input', () => { if (personSearch.value.trim()) renderPeople(true); else closePersonDropdown(); });
    personSearch.addEventListener('focus', () => { if (personSearch.value.trim()) renderPeople(true); });
    personSearch.addEventListener('keydown', e => {
        if (e.key === 'Escape') { closePersonDropdown(); return; }
        if (e.key === 'Enter') { const first = personResults.querySelector('.person-option'); if (first) { e.preventDefault(); first.click(); } }
    });
    document.addEventListener('mousedown', e => { if (!personResults.hidden && !personSearch.contains(e.target) && !personResults.contains(e.target)) closePersonDropdown(); });
    $('#incidencia-add-person').addEventListener('click', () => {
        const query = personSearch.value.trim();
        const matches = people.filter(p => !selected.has(p.id) && personMatches(p, query)).sort(comparePeople);
        if (query && matches.length === 1) { addPerson(matches[0]); return; }
        personSearch.focus();
        renderPeople(true);
    });
    fields.monto.addEventListener('input', () => {manualAmount = true; recalculate();});
    form.querySelectorAll('[name=descuento]').forEach(i => i.addEventListener('change', recalculate));
    tipoSelect?.addEventListener('change', syncTipoOtro);
    guardarTipoBtn?.addEventListener('click', guardarTipoIncidencia);
    tipoOtroInput?.addEventListener('keydown', e => { if (e.key === 'Enter') { e.preventDefault(); guardarTipoIncidencia(); } });
    fields.area_id.addEventListener('change', renderSubareas);
    fields.sede.addEventListener('change', () => {selected.clear(); loadContext();});
    $('#incidencia-now').addEventListener('click', now);
    $('#incidencia-clear').addEventListener('click', () => {clear(); notify('Formulario limpio.');});
    root.querySelectorAll('[data-quick-text]').forEach(b => b.addEventListener('click', () => {
        const text = b.dataset.quickText, current = fields.descripcion.value.trim();
        if (!current.includes(text)) fields.descripcion.value = [current, text].filter(Boolean).join('; ');
        fields.descripcion.focus();
    }));
    $('#incidencia-photo').addEventListener('change', e => setPhoto(e.target.files[0] || null));
    $('#incidencia-remove-photo').addEventListener('click', () => setPhoto(null));
    const drop = $('#incidencia-drop');
    ['dragenter','dragover'].forEach(type => drop.addEventListener(type, e => {e.preventDefault(); drop.classList.add('is-dragging');}));
    drop.addEventListener('dragleave', () => drop.classList.remove('is-dragging'));
    drop.addEventListener('drop', e => {e.preventDefault(); drop.classList.remove('is-dragging'); setPhoto(e.dataTransfer.files[0]);});
    drop.addEventListener('keydown', e => {if (e.target === drop && (e.key === 'Enter' || e.key === ' ')) {e.preventDefault(); $('#incidencia-photo').click();}});
    form.addEventListener('paste', e => {const file = [...(e.clipboardData?.files || [])].find(f => f.type.startsWith('image/')); if (file) {e.preventDefault();setPhoto(file);}});
    form.addEventListener('submit', async e => {
        e.preventDefault(); if (saving || !ready || form.dataset.canInsert !== 'true') return;
        if (!form.reportValidity()) return;
        if (!selected.size) { notify('Agrega al menos un involucrado de la lista de trabajadores.'); personSearch.focus(); return; }
        const another = e.submitter?.value === 'another';
        const body = new FormData(form); body.set('sede', fields.sede.value);
        selected.forEach(p => body.append('responsables', p.id));
        body.delete('foto'); if (photo) body.set('foto', photo, photo.name || 'evidencia.jpg');
        saving = true; form.inert = true; buttons(); notify('Guardando incidencia…');
        try {
            const result = await api('/incidencias', {method:'POST', headers:{'X-CSRFToken':fields.csrf_token.value}, body});
            if (!result.ok || !result.id) throw new Error('El servidor no confirmó el registro.');
            if (another) {clear(); notify(`Incidencia #${result.id} guardada. Lista para registrar otra.`); await loadContext();}
            else { window.location.assign(`/incidencias?sede=${encodeURIComponent(fields.sede.value)}&guardada=${encodeURIComponent(result.id)}`); }
        } catch (error) { notify(error.message); }
        finally { saving = false; form.inert = false; buttons(); }
    });
    root.querySelectorAll('[data-tab]').forEach(tab => tab.addEventListener('click', () => {
        root.querySelectorAll('[data-tab]').forEach(t => {t.classList.toggle('is-active',t===tab);t.setAttribute('aria-selected',String(t===tab));});
        root.querySelectorAll('[data-panel]').forEach(p => p.classList.toggle('is-active',p.dataset.panel===tab.dataset.tab));
    }));
    fields.clave_envio.value = token(); now(); buttons(); syncTipoOtro();
    const guardada = new URLSearchParams(window.location.search).get('guardada');
    if (guardada && /^\d+$/.test(guardada)) {
        notify(`Incidencia #${guardada} guardada.`);
        try { const url = new URL(window.location.href); url.searchParams.delete('guardada'); window.history.replaceState(null, '', url.pathname + url.search); } catch (_) {}
    }
    api('/incidencias/catalogos').then(data => {subareas=data.subareas || [];renderSubareas();return loadContext();}).catch(error => notify(error.message));
    window.Punto29CustomSelect?.init(root);
})();
