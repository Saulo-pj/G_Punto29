window.P29AssignmentVersion = '20261229-sync-v1';
/* Configuración de asignaciones: borrador aislado y revisión optimista. */
async function abrirAsignacionesHorarios() {
    if (!agendaEsAdminGeneral() || document.querySelector('#assignmentCatalogModal')) return;
    const esc = escaparHTML;
    const nombre = item => esc(formatearNombreCatalogo(item.nombre));
    const dialog = document.createElement('dialog');
    dialog.id = 'assignmentCatalogModal';
    dialog.className = 'modal-dialog-floating modal-overlay';
    dialog.setAttribute('aria-labelledby', 'assignmentTitle');
    dialog.innerHTML = `<header><div><h2 id="assignmentTitle">🏢 Configuración de Áreas y Puestos por Sede y Turno</h2><p>Define las áreas habilitadas y el personal requerido para cada jornada.</p></div><button type="button" data-close data-no-action-icon aria-label="Cerrar">×</button></header>
    <form id="assignmentCatalogForm" novalidate><div class="assignment-scroll-body">
    <div class="assignment-site-row"><label><i class="fa-solid fa-building"></i> Sede<select name="sedeId" aria-label="Sede">${obtenerSedes().filter(s => s.estado === 'activo').map(s => `<option value="${esc(s.id)}">${nombre(s)}</option>`).join('')}</select></label>
    <label><i class="fa-solid fa-clock"></i> Turno<select name="turnoId" aria-label="Turno">${obtenerTurnos().filter(t => t.estado === 'activo').map(t => `<option value="${esc(t.id_global || t.id)}">${nombre(t)}</option>`).join('')}</select></label></div>
    <div class="assignment-columns"></div></div>
    <footer class="assignment-footer"><p data-status role="status" aria-live="polite"></p><div class="assignment-actions"><button type="button" class="btn" data-close>Cancelar</button><button type="submit" class="btn assignment-save" disabled><i class="fa-solid fa-floppy-disk"></i> Guardar asignación</button></div></footer></form>`;
    document.body.append(dialog);
    const previousFocus = document.activeElement;
    const form = dialog.querySelector('form'), columns = dialog.querySelector('.assignment-columns');
    const save = form.querySelector('[type=submit]'), status = form.querySelector('[data-status]');
    let snapshot, revision, loading = false, saving = false, requestId = 0;
    const close = () => { if (!saving) dialog.close(); };
    dialog.querySelectorAll('[data-close]').forEach(b => b.addEventListener('click', close));
    dialog.addEventListener('cancel', e => { if (saving) e.preventDefault(); });
    const oldOverflow = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    dialog.addEventListener('close', () => {
        requestId++;
        window.Punto29CustomSelect?.closeAll();
        dialog.remove(); document.body.style.overflow = oldOverflow; previousFocus?.focus();
    }, { once: true });
    function update() {
        const enabled = new Set([...form.querySelectorAll('[name=areaIds]:checked')].map(i => i.value));
        form.querySelectorAll('[data-area]').forEach(row => row.classList.toggle('is-selected', enabled.has(row.dataset.area)));
        form.querySelectorAll('[data-area-group]').forEach(group => { group.hidden = !enabled.has(group.dataset.areaGroup); });
        form.querySelectorAll('[data-position-row]').forEach(row => {
            const active = enabled.has(row.dataset.parentArea);
            const check = row.querySelector('[name=subareaIds]');
            if (!active) check.checked = false;
            check.disabled = !active;
            row.hidden = !active;
            row.querySelectorAll('input[type=number],button').forEach(i => i.disabled = !active || !check.checked);
        });
        form.querySelector('[data-area-count]').textContent = `${enabled.size} seleccionadas`;
        form.querySelector('[data-position-count]').textContent = `${form.querySelectorAll('[name=subareaIds]:checked').length} seleccionados`;
        form.querySelector('[data-position-empty]').hidden = !!form.querySelector('[data-position-row]:not([hidden])');
    }
    function render(data, assignment) {
        const areas = (data.areas || []).filter(a => a.estado !== 'inactivo');
        const positions = (data.subareas || []).filter(p => p.estado !== 'inactivo');
        columns.innerHTML = `<section><h3>1. Áreas de la Sede <small data-area-count></small></h3><div class="assignment-areas">${areas.map(a => `<div data-area="${a.id}"><input type="checkbox" name="areaIds" aria-label="Habilitar ${nombre(a)}" value="${a.id}" ${(assignment?.areaIds || []).map(String).includes(String(a.id)) ? 'checked' : ''}><button type="button" data-view-area="${a.id}">${nombre(a)}<small>${positions.filter(p => String(p.areaId) === String(a.id)).length} puestos</small></button></div>`).join('')}</div></section>
        <section><h3>2. Puestos y Dotación de Personal <small data-position-count></small></h3><p class="assignment-hint">💡 Al ingresar la Dotación normal, la Dotación Rush se calcula automáticamente como +1 (editable si deseas).</p><div class="assignment-positions">${positions.map((p, index) => {
            const config = assignment?.puestos?.find(c => String(c.subareaId) === String(p.id));
            const manual = config && Number(config.minimoRush) !== Number(config.minimoNormal) + 1;
            const tipoSub = p.tipoSubarea || 'ambos';
            const tipoLabel = tipoSub === 'fisica' ? 'Física' : (tipoSub === 'puesto' ? 'Puesto' : 'Ambos');
            return `<article data-position-row="${p.id}" data-parent-area="${p.areaId}"><label class="assignment-position-check"><input type="checkbox" name="subareaIds" value="${p.id}" ${(assignment?.subareaIds || []).map(String).includes(String(p.id)) ? 'checked' : ''}><span>${nombre(p)}<small>Área: ${nombre(areas.find(a => String(a.id) === String(p.areaId)) || {nombre:'Sin área'})} · <span class="subarea-type-chip is-${esc(tipoSub)}">${tipoLabel}</span></small></span></label>
            <div class="assignment-position-config"><label>Prioridad<input type="number" min="1" max="9999" required data-position-priority="${p.id}" value="${config?.prioridad ?? index + 1}"></label><label>Dotación normal<span class="assignment-stepper"><button type="button" data-step="-1" aria-label="Reducir dotación normal">−</button><input type="number" min="0" max="9999" required data-position-normal="${p.id}" value="${config?.minimoNormal ?? 0}"><button type="button" data-step="1" aria-label="Aumentar dotación normal">+</button></span></label><label>Dotación Rush<input type="number" min="0" max="9999" required data-position-rush="${p.id}" data-manual="${manual ? 'true' : 'false'}" value="${config?.minimoRush ?? 1}"><small data-rush-badge>${manual ? 'Valor guardado' : '+1 sugerido'}</small></label></div></article>`;
        }).join('')}<p data-position-empty>Selecciona un área con puestos activos.</p></div></section>`;
        const container = form.querySelector('.assignment-positions');
        const empty = form.querySelector('[data-position-empty]');
        areas.forEach(area => {
            const group = document.createElement('div');
            group.dataset.areaGroup = String(area.id);
            group.className = 'assignment-area-group';
            group.innerHTML = `<h4>${nombre(area)}</h4>`;
            container.querySelectorAll('[data-position-row]').forEach(row => {
                if (row.dataset.parentArea === String(area.id)) group.append(row);
            });
            if (!group.querySelector('[data-position-row]')) group.insertAdjacentHTML('beforeend', '<p>Esta área no tiene puestos activos.</p>');
            container.insertBefore(group, empty);
        });
        update();
    }
    async function load() {
        const id = ++requestId;
        loading = true; save.disabled = true; columns.inert = true;
        status.textContent = 'Cargando asignación…';
        try {
            const response = await fetch('/api/horarios/datos', { credentials: 'same-origin', cache: 'no-store' });
            if (!response.ok) throw new Error('No se pudo cargar la asignación. Vuelve a seleccionar sede o turno.');
            const result = await response.json();
            if (id !== requestId) return;
            snapshot = result.datos || {}; revision = result.revision;
            const assignment = (snapshot.asignacionesCatalogo || []).find(a => String(a.sedeId) === form.elements.sedeId.value && String(a.turnoId) === form.elements.turnoId.value);
            render(snapshot, assignment);
            status.textContent = ''; save.disabled = !form.elements.sedeId.value || !form.elements.turnoId.value;
        } catch (error) { if (id === requestId) { columns.innerHTML = ''; status.textContent = error.message; } }
        finally { if (id === requestId) { loading = false; columns.inert = false; } }
    }
    form.addEventListener('change', e => {
        if (['sedeId', 'turnoId'].includes(e.target.name)) { load(); return; }
        if (e.target.type === 'checkbox') update();
    });
    columns.addEventListener('click', e => {
        const area = e.target.closest('[data-view-area]');
        if (area) {
            form.querySelector(`[name=areaIds][value="${area.dataset.viewArea}"]`).checked = true;
            update();
        }
        const step = e.target.closest('[data-step]');
        if (step) {
            const input = step.parentElement.querySelector('input');
            if (Number(step.dataset.step) > 0) input.stepUp(); else input.stepDown();
            input.dispatchEvent(new Event('input', { bubbles: true }));
        }
    });
    form.addEventListener('input', e => {
        const row = e.target.closest('[data-position-row]');
        if (!row) return;
        const rush = row.querySelector('[data-position-rush]');
        if (e.target.matches('[data-position-rush]')) { rush.dataset.manual = 'true'; row.querySelector('[data-rush-badge]').textContent = 'Manual'; }
        if (e.target.matches('[data-position-normal]') && rush.dataset.manual !== 'true' && e.target.value !== '' && e.target.validity.valid) {
            rush.value = Number(e.target.value) + 1;
        }
    });
    form.addEventListener('submit', async e => {
        e.preventDefault();
        if (saving || loading || save.disabled) return;
        if (!form.checkValidity()) {
            status.textContent = 'Revisa los campos: prioridad de 1 a 9999 y dotaciones enteras de 0 a 9999.';
            form.reportValidity();
            return;
        }
        const sedeId = Number(form.elements.sedeId.value), turnoId = form.elements.turnoId.value;
        const areaIds = [...form.querySelectorAll('[name=areaIds]:checked')].map(i => Number(i.value));
        const subareaIds = [...form.querySelectorAll('[name=subareaIds]:checked')].map(i => Number(i.value));
        const puestos = subareaIds.map(subareaId => {
            const row = form.querySelector(`[data-position-row="${subareaId}"]`);
            return { subareaId, prioridad: Number(row.querySelector('[data-position-priority]').value), minimoNormal: Number(row.querySelector('[data-position-normal]').value), minimoRush: Number(row.querySelector('[data-position-rush]').value) };
        });
        if (puestos.some(p => p.minimoRush < p.minimoNormal)) { status.textContent = 'La dotación Rush no puede ser menor que la normal.'; return; }
        const previous = snapshot.asignacionesCatalogo || [];
        const existing = previous.find(a => Number(a.sedeId) === sedeId && String(a.turnoId) === turnoId);
        const assignments = previous.filter(a => a !== existing);
        assignments.push({ ...existing, id: existing?.id || generarId('asignacionesCatalogo'), sedeId, turnoId, areaIds, subareaIds, puestos });
        saving = true; save.disabled = true; form.inert = true; status.textContent = 'Guardando…';
        try {
            const response = await fetch('/api/horarios/datos', { method: 'PUT', credentials: 'same-origin', headers: { 'Content-Type': 'application/json', 'X-CSRFToken': document.querySelector('meta[name="csrf-token"]')?.content || window.CSRF_TOKEN || '' }, body: JSON.stringify({ revision, patch: { asignacionesCatalogo: assignments } }) });
            if (response.redirected) throw new Error('La sesión venció. Recarga e inicia sesión nuevamente.');
            let result;
            try { result = await response.json(); }
            catch (_) { throw new Error(`El servidor no confirmó el guardado (HTTP ${response.status}). Recarga e inicia sesión nuevamente.`); }
            if (!response.ok) throw new Error(response.status === 409 ? 'Los datos cambiaron. Cierra y abre el modal para revisar la versión actual.' : result.message || result.error || `No se pudo guardar la asignación (HTTP ${response.status}).`);
            if (result.ok !== true || !result.revision) throw new Error('El servidor no confirmó el guardado. La asignación sigue abierta para reintentar.');
            saving = false; dialog.close();
            mostrarNotificacionHorarios('Asignación de sede y turno guardada.', 'success');
            try { await sincronizarAgendaConServidor(); renderizarTodo(); }
            catch (_) { mostrarNotificacionHorarios('Asignación guardada. Recarga la página para actualizar la vista.', 'error'); }
        } catch (error) { status.textContent = error.message; mostrarNotificacionHorarios(error.message, 'error'); }
        finally { saving = false; save.disabled = false; form.inert = false; }
    });
    dialog.showModal(); window.Punto29CustomSelect?.init(dialog);
    await load();
}
