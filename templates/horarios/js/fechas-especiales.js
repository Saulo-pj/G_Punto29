/* Calendario interactivo mensual / anual de Fechas especiales / Rush.
 * Selección múltiple, guardado en lote, feriados Perú 2026–2027 y fechas comerciales. */
(function () {
    const MESES = [
        'Enero', 'Febrero', 'Marzo', 'Abril', 'Mayo', 'Junio',
        'Julio', 'Agosto', 'Septiembre', 'Octubre', 'Noviembre', 'Diciembre',
    ];
    const DIAS_SEMANA = ['Lun', 'Mar', 'Mié', 'Jue', 'Vie', 'Sáb', 'Dom'];
    const DIAS_CORTOS = ['L', 'M', 'M', 'J', 'V', 'S', 'D'];
    const TIPO_LABELS = {
        feriado: 'Feriado',
        rush: 'Alta demanda / Rush',
        domingo: 'Domingo especial',
    };

    function isoLocal(year, month, day) {
        return `${year}-${String(month + 1).padStart(2, '0')}-${String(day).padStart(2, '0')}`;
    }

    function escapeHtml(value) {
        return String(value ?? '')
            .replace(/&/g, '&amp;')
            .replace(/</g, '&lt;')
            .replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;');
    }

    function fechaHoyLima() {
        try {
            return new Intl.DateTimeFormat('en-CA', { timeZone: 'America/Lima' }).format(new Date());
        } catch (_) {
            const d = new Date();
            return isoLocal(d.getFullYear(), d.getMonth(), d.getDate());
        }
    }

    function esFechaEspecialVisible(lista, fecha, sedeScope) {
        const matches = (lista || []).filter(item => item.fecha === fecha);
        if (!matches.length) return null;
        if (sedeScope === 'all') {
            const globalMatch = matches.find(m => m.sedeId === null || m.sedeId === undefined || m.sedeId === '' || m.sedeId === 'all');
            return globalMatch || matches[0];
        }
        const specific = matches.find(m => String(m.sedeId) === String(sedeScope));
        if (specific) return specific;
        return matches.find(m => m.sedeId === null || m.sedeId === undefined || m.sedeId === '' || m.sedeId === 'all') || null;
    }

    async function cargarFechasEspecialesServidor() {
        const response = await fetch('/api/horarios/fechas-especiales', { credentials: 'same-origin' });
        const data = await response.json().catch(() => ({}));
        if (!response.ok || !data.ok) {
            throw new Error(data.message || 'No se pudieron cargar las fechas especiales.');
        }
        return data;
    }

    async function abrirFechasEspecialesModal() {
        document.querySelector('.p29-sd-dialog')?.remove();
        const triggerBtn = document.querySelector('#btnSpecialDates');
        const previo = document.activeElement;
        const canManage = (typeof agendaEsAdminGeneral === 'function' && agendaEsAdminGeneral())
            || window.AGENDA_SCOPE?.role === 'rrhh';

        let serverData;
        try {
            serverData = await cargarFechasEspecialesServidor();
        } catch (error) {
            if (typeof mostrarErrorHorarios === 'function') mostrarErrorHorarios(error.message);
            return null;
        }

        let revisionActual = serverData.revision || agendaRevision || '0';
        let fechasLista = Array.isArray(serverData.fechasEspeciales) ? [...serverData.fechasEspeciales] : [];
        if (typeof agendaRevision !== 'undefined' && serverData.revision) {
            agendaRevision = serverData.revision;
        }
        if (typeof actualizarColeccion === 'function') {
            actualizarColeccion('fechasEspeciales', fechasLista);
        }

        const hoyISO = fechaHoyLima();
        const hoyDate = new Date(`${hoyISO}T12:00:00`);
        let vista = 'mensual';
        let anioActual = (typeof fechaCalendario !== 'undefined' && fechaCalendario instanceof Date)
            ? fechaCalendario.getFullYear()
            : hoyDate.getFullYear();
        let mesActual = (typeof fechaCalendario !== 'undefined' && fechaCalendario instanceof Date)
            ? fechaCalendario.getMonth()
            : hoyDate.getMonth();
        let sedeScope = canManage ? 'all' : String(window.AGENDA_SCOPE?.sedeId || obtenerFiltroAgenda?.().sedeId || '');
        let tipoActivo = 'feriado';
        const seleccionados = new Set();

        const sedesActivas = (typeof obtenerSedes === 'function' ? obtenerSedes() : []).filter(s => s.estado !== 'inactivo');
        const sedeOptionsHtml = [
            ...(canManage ? ['<option value="all">Todas las sedes</option>'] : []),
            ...sedesActivas.map(s => `<option value="${s.id}" ${String(s.id) === sedeScope ? 'selected' : ''}>${escapeHtml(s.nombre)}</option>`),
        ].join('');

        const dialog = document.createElement('dialog');
        dialog.className = 'p29-sd-dialog';
        dialog.setAttribute('aria-labelledby', 'p29SdTitle');
        dialog.innerHTML = `
            <div class="p29-sd-shell">
                <header class="p29-sd-header">
                    <div class="p29-sd-header-title">
                        <span class="p29-sd-header-icon"><svg data-lucide="star" class="ui-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><path d="m12 3 2.8 5.7 6.2.9-4.5 4.4 1.1 6.2-5.6-2.9-5.6 2.9 1.1-6.2L3 9.6l6.2-.9Z"/></svg></span>
                        <div>
                            <h2 id="p29SdTitle">Fechas especiales y Rush</h2>
                            <p>Calendario Perú 2026–2027 · Selecciona uno o varios días para aplicar cambios en lote.</p>
                        </div>
                    </div>
                    <button type="button" class="p29-sd-close" data-sd-close data-no-action-icon aria-label="Cerrar"><svg data-lucide="x" class="ui-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><path d="m18 6-12 12M6 6l12 12"/></svg></button>
                </header>

                <div class="p29-sd-toolbar">
                    <div class="p29-sd-site-wrap">
                        <label for="p29SdSite">Alcance de sede</label>
                        <select id="p29SdSite" ${canManage ? '' : 'disabled'}>${sedeOptionsHtml}</select>
                    </div>

                    <div class="p29-sd-view-toggle" role="group" aria-label="Vista del calendario">
                        <button type="button" class="p29-sd-view-btn active" data-sd-view="mensual">
                            <svg data-lucide="calendar" class="ui-icon" aria-hidden="true"><use href="#p29-icon-calendar"></use></svg> Mensual
                        </button>
                        <button type="button" class="p29-sd-view-btn" data-sd-view="anual">
                            <svg data-lucide="calendar" class="ui-icon" aria-hidden="true"><use href="#p29-icon-calendar"></use></svg> Anual
                        </button>
                    </div>

                    <div class="p29-sd-nav">
                        <button type="button" class="p29-sd-nav-btn" data-sd-prev title="Anterior" aria-label="Periodo anterior">
                            <svg data-lucide="chevron-left" class="ui-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><path d="m15 18-6-6 6-6"/></svg>
                        </button>
                        <span class="p29-sd-period-label" data-sd-period></span>
                        <button type="button" class="p29-sd-nav-btn" data-sd-next title="Siguiente" aria-label="Periodo siguiente">
                            <svg data-lucide="chevron-right" class="ui-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><path d="m9 18 6-6-6-6"/></svg>
                        </button>
                        <button type="button" class="p29-sd-today-btn" data-sd-today><svg data-lucide="calendar" class="ui-icon" aria-hidden="true"><use href="#p29-icon-calendar"></use></svg>Hoy</button>
                    </div>
                </div>

                ${canManage ? `
                <div class="p29-sd-action-bar">
                    <div class="p29-sd-selection-info">
                        <span data-sd-sel-count>0 días seleccionados</span>
                        <button type="button" class="p29-sd-clear-sel" data-sd-clear hidden><svg data-lucide="x" class="ui-icon" aria-hidden="true"><use href="#p29-icon-close"></use></svg>Limpiar</button>
                    </div>
                    <div class="p29-sd-type-group" role="group" aria-label="Tipo a aplicar">
                        <button type="button" class="p29-sd-type-btn type-feriado" data-sd-type="feriado" aria-pressed="true">
                            <svg data-lucide="flag" class="ui-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><path d="M4 22V3m0 1c4-4 12 4 16 0v12c-4 4-12-4-16 0"/></svg> Feriado nacional
                        </button>
                        <button type="button" class="p29-sd-type-btn type-rush" data-sd-type="rush" aria-pressed="false">
                            <svg data-lucide="flame" class="ui-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><path d="M12 3c1 4 6 6 6 11a6 6 0 0 1-12 0c0-3 2-5 3-6 0 3 2 3 3 3Z"/></svg> Alta demanda / Rush
                        </button>
                        <button type="button" class="p29-sd-type-btn type-domingo" data-sd-type="domingo" aria-pressed="false">
                            <svg data-lucide="star" class="ui-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><path d="m12 3 2.8 5.7 6.2.9-4.5 4.4 1.1 6.2-5.6-2.9-5.6 2.9 1.1-6.2L3 9.6l6.2-.9Z"/></svg> Domingo especial
                        </button>
                        <button type="button" class="p29-sd-type-btn type-eliminar" data-sd-type="eliminar" aria-pressed="false">
                            <svg data-lucide="trash" class="ui-icon" aria-hidden="true"><use href="#p29-icon-trash"></use></svg> Quitar fecha
                        </button>
                    </div>
                    <input type="text" class="p29-sd-name-input" data-sd-name maxlength="120" placeholder="Nombre / Evento (opcional)">
                </div>` : ''}

                <div class="p29-sd-body" data-sd-body></div>

                <div class="p29-sd-legend" aria-label="Leyenda de fechas especiales">
                    <span class="p29-sd-legend-item"><span class="p29-sd-swatch feriado"></span>Feriado nacional</span>
                    <span class="p29-sd-legend-item"><span class="p29-sd-swatch rush"></span>Alta demanda / Rush</span>
                    <span class="p29-sd-legend-item"><span class="p29-sd-swatch domingo"></span>Domingo especial</span>
                    <span class="p29-sd-legend-item"><span class="p29-sd-swatch selected"></span>Seleccionado</span>
                </div>

                <p class="p29-sd-error" role="alert" data-sd-error hidden></p>

                <footer class="p29-sd-footer">
                    <span class="p29-sd-footer-note">Los feriados, Rush y domingos especiales activan la dotación Rush automáticamente en la Agenda y el perfil de stock sugerido en Pedidos.</span>
                    <div class="p29-sd-footer-actions">
                        <button type="button" class="p29-sd-btn p29-sd-btn-secondary" data-sd-close><svg data-lucide="x" class="ui-icon" aria-hidden="true"><use href="#p29-icon-close"></use></svg>Cerrar</button>
                        ${canManage ? `<button type="button" class="p29-sd-btn p29-sd-btn-primary" data-sd-save disabled>
                            <svg data-lucide="save" class="ui-icon" aria-hidden="true"><use href="#p29-icon-save"></use></svg> Guardar cambios
                        </button>` : ''}
                    </div>
                </footer>
            </div>
        `;

        document.body.appendChild(dialog);
        triggerBtn?.classList.add('active');

        const bodyEl = dialog.querySelector('[data-sd-body]');
        const periodEl = dialog.querySelector('[data-sd-period]');
        const siteSelect = dialog.querySelector('#p29SdSite');
        const selCountEl = dialog.querySelector('[data-sd-sel-count]');
        const clearBtn = dialog.querySelector('[data-sd-clear]');
        const nameInput = dialog.querySelector('[data-sd-name]');
        const errorEl = dialog.querySelector('[data-sd-error]');
        const saveBtn = dialog.querySelector('[data-sd-save]');

        function updateSelectionUi() {
            const count = seleccionados.size;
            if (selCountEl) selCountEl.textContent = count === 1 ? '1 día seleccionado' : `${count} días seleccionados`;
            if (clearBtn) clearBtn.hidden = count === 0;
            if (saveBtn) saveBtn.disabled = count === 0;
            if (nameInput) nameInput.disabled = tipoActivo === 'eliminar';
            dialog.querySelectorAll('[data-sd-type]').forEach(btn => {
                btn.setAttribute('aria-pressed', String(btn.dataset.sdType === tipoActivo));
            });
        }

        function toggleDate(fechaISO) {
            if (!canManage) return;
            if (seleccionados.has(fechaISO)) seleccionados.delete(fechaISO);
            else seleccionados.add(fechaISO);
            if (seleccionados.size === 1 && nameInput && tipoActivo !== 'eliminar') {
                const only = [...seleccionados][0];
                const info = esFechaEspecialVisible(fechasLista, only, sedeScope);
                if (info && !nameInput.value.trim()) nameInput.placeholder = `Actual: ${info.nombre || TIPO_LABELS[info.tipo]}`;
            } else if (nameInput) {
                nameInput.placeholder = 'Nombre / Evento (opcional)';
            }
            updateSelectionUi();
            renderCalendarBody();
        }

        function renderMonthly() {
            periodEl.textContent = `${MESES[mesActual]} ${anioActual}`;
            const first = new Date(anioActual, mesActual, 1);
            const lastDay = new Date(anioActual, mesActual + 1, 0).getDate();
            const startOffset = (first.getDay() + 6) % 7;
            const prevLast = new Date(anioActual, mesActual, 0).getDate();
            const totalCells = Math.ceil((startOffset + lastDay) / 7) * 7;

            let html = `<div class="p29-sd-weekdays">${DIAS_SEMANA.map(d => `<div>${d}</div>`).join('')}</div><div class="p29-sd-month-grid">`;
            for (let i = 0; i < totalCells; i++) {
                let y = anioActual, m = mesActual, dayNum;
                let outside = false;
                if (i < startOffset) {
                    dayNum = prevLast - startOffset + i + 1;
                    m--;
                    if (m < 0) { m = 11; y--; }
                    outside = true;
                } else if (i >= startOffset + lastDay) {
                    dayNum = i - (startOffset + lastDay) + 1;
                    m++;
                    if (m > 11) { m = 0; y++; }
                    outside = true;
                } else {
                    dayNum = i - startOffset + 1;
                }
                const iso = isoLocal(y, m, dayNum);
                const isSunday = new Date(y, m, dayNum).getDay() === 0;
                const info = esFechaEspecialVisible(fechasLista, iso, sedeScope);
                const isSel = seleccionados.has(iso);
                const classes = [
                    'p29-sd-day',
                    outside ? 'is-outside' : '',
                    isSunday ? 'is-sunday' : '',
                    iso === hoyISO ? 'is-today' : '',
                    info ? `is-${info.tipo}` : '',
                    isSel ? 'is-selected' : '',
                ].filter(Boolean).join(' ');
                const scopeNote = info
                    ? (info.sedeId == null ? 'Todas' : (sedesActivas.find(s => Number(s.id) === Number(info.sedeId))?.nombre || 'Sede'))
                    : '';
                html += `<button type="button" class="${classes}" data-sd-date="${iso}" title="${escapeHtml(info ? `${TIPO_LABELS[info.tipo]}: ${info.nombre}` : iso)}">
                    <span class="p29-sd-day-top">
                        <span class="p29-sd-day-num">${dayNum}</span>
                        ${isSel ? '<span class="p29-sd-check" aria-hidden="true">✓</span>' : ''}
                    </span>
                    ${info ? `<span class="p29-sd-badge ${info.tipo}">${escapeHtml(info.tipo === 'feriado' ? 'Feriado' : info.tipo === 'rush' ? 'Rush' : 'Dom. esp.')}</span><span class="p29-sd-event-name">${escapeHtml(info.nombre || '')}</span>${scopeNote && sedeScope === 'all' ? `<span class="p29-sd-scope-tag">${escapeHtml(scopeNote)}</span>` : ''}` : ''}
                </button>`;
            }
            bodyEl.innerHTML = html + '</div>';
            bodyEl.querySelectorAll('[data-sd-date]').forEach(btn => {
                btn.addEventListener('click', () => toggleDate(btn.dataset.sdDate));
            });
        }

        function renderYearly() {
            periodEl.textContent = String(anioActual);
            let html = '<div class="p29-sd-year-grid">';
            for (let m = 0; m < 12; m++) {
                const first = new Date(anioActual, m, 1);
                const lastDay = new Date(anioActual, m + 1, 0).getDate();
                const offset = (first.getDay() + 6) % 7;
                html += `<section class="p29-sd-mini-month">
                    <div class="p29-sd-mini-month-head">
                        <span>${MESES[m]}</span>
                        <button type="button" data-sd-open-month="${m}">Ver mes</button>
                    </div>
                    <div class="p29-sd-mini-weekdays">${DIAS_CORTOS.map(d => `<div>${d}</div>`).join('')}</div>
                    <div class="p29-sd-mini-days">`;
                for (let b = 0; b < offset; b++) {
                    html += '<span class="p29-sd-mini-day is-blank"></span>';
                }
                for (let d = 1; d <= lastDay; d++) {
                    const iso = isoLocal(anioActual, m, d);
                    const info = esFechaEspecialVisible(fechasLista, iso, sedeScope);
                    const isSel = seleccionados.has(iso);
                    const cls = [
                        'p29-sd-mini-day',
                        iso === hoyISO ? 'is-today' : '',
                        info ? `is-${info.tipo}` : '',
                        isSel ? 'is-selected' : '',
                    ].filter(Boolean).join(' ');
                    html += `<button type="button" class="${cls}" data-sd-date="${iso}" title="${escapeHtml(info ? `${iso} · ${TIPO_LABELS[info.tipo]}: ${info.nombre}` : iso)}">${d}</button>`;
                }
                html += '</div></section>';
            }
            bodyEl.innerHTML = html + '</div>';
            bodyEl.querySelectorAll('[data-sd-date]').forEach(btn => {
                btn.addEventListener('click', () => toggleDate(btn.dataset.sdDate));
            });
            bodyEl.querySelectorAll('[data-sd-open-month]').forEach(btn => {
                btn.addEventListener('click', () => {
                    mesActual = Number(btn.dataset.sdOpenMonth);
                    vista = 'mensual';
                    dialog.querySelectorAll('[data-sd-view]').forEach(v => v.classList.toggle('active', v.dataset.sdView === vista));
                    renderCalendarBody();
                });
            });
        }

        function renderCalendarBody() {
            if (vista === 'anual') renderYearly();
            else renderMonthly();
        }

        dialog.querySelectorAll('[data-sd-view]').forEach(btn => {
            btn.addEventListener('click', () => {
                vista = btn.dataset.sdView;
                dialog.querySelectorAll('[data-sd-view]').forEach(v => v.classList.toggle('active', v === btn));
                renderCalendarBody();
            });
        });

        dialog.querySelector('[data-sd-prev]')?.addEventListener('click', () => {
            if (vista === 'anual') anioActual--;
            else {
                mesActual--;
                if (mesActual < 0) { mesActual = 11; anioActual--; }
            }
            renderCalendarBody();
        });

        dialog.querySelector('[data-sd-next]')?.addEventListener('click', () => {
            if (vista === 'anual') anioActual++;
            else {
                mesActual++;
                if (mesActual > 11) { mesActual = 0; anioActual++; }
            }
            renderCalendarBody();
        });

        dialog.querySelector('[data-sd-today]')?.addEventListener('click', () => {
            anioActual = hoyDate.getFullYear();
            mesActual = hoyDate.getMonth();
            renderCalendarBody();
        });

        siteSelect?.addEventListener('change', () => {
            sedeScope = siteSelect.value;
            renderCalendarBody();
        });

        dialog.querySelectorAll('[data-sd-type]').forEach(btn => {
            btn.addEventListener('click', () => {
                tipoActivo = btn.dataset.sdType;
                updateSelectionUi();
            });
        });

        clearBtn?.addEventListener('click', () => {
            seleccionados.clear();
            updateSelectionUi();
            renderCalendarBody();
        });

        return new Promise(resolve => {
            let cerrado = false;
            const cerrar = resultado => {
                if (cerrado) return;
                cerrado = true;
                triggerBtn?.classList.remove('active');
                if (dialog.open) dialog.close();
                dialog.remove();
                previo?.focus?.();
                resolve(resultado);
            };

            dialog.querySelectorAll('[data-sd-close]').forEach(btn => btn.addEventListener('click', () => cerrar(null)));
            dialog.addEventListener('cancel', event => {
                event.preventDefault();
                cerrar(null);
            });

            saveBtn?.addEventListener('click', async () => {
                if (!seleccionados.size) return;
                errorEl.hidden = true;
                saveBtn.disabled = true;
                try {
                    const response = await fetch('/api/horarios/fechas-especiales', {
                        method: 'PUT',
                        credentials: 'same-origin',
                        headers: { 'Content-Type': 'application/json' },
                        body: JSON.stringify({
                            revision: revisionActual,
                            sedeId: sedeScope === 'all' ? null : Number(sedeScope),
                            tipo: tipoActivo,
                            nombre: nameInput?.value.trim() || '',
                            fechas: [...seleccionados].sort(),
                        }),
                    });
                    const data = await response.json().catch(() => ({}));
                    if (!response.ok || !data.ok) {
                        throw new Error(data.message || 'No se pudieron guardar las fechas especiales.');
                    }
                    fechasLista = data.fechasEspeciales || [];
                    revisionActual = data.revision || revisionActual;
                    if (typeof agendaRevision !== 'undefined' && data.revision) agendaRevision = data.revision;
                    if (typeof actualizarColeccion === 'function') actualizarColeccion('fechasEspeciales', fechasLista);
                    seleccionados.clear();
                    if (nameInput) nameInput.value = '';
                    updateSelectionUi();
                    renderCalendarBody();
                    if (typeof renderizarCalendario === 'function') renderizarCalendario();
                    if (typeof mostrarNotificacionHorarios === 'function') {
                        const verb = tipoActivo === 'eliminar' ? 'quitada(s)' : 'actualizada(s)';
                        mostrarNotificacionHorarios(`${data.aplicadas || 0} fecha(s) especial(es) ${verb} correctamente.`, 'success');
                    }
                } catch (error) {
                    errorEl.textContent = error.message;
                    errorEl.hidden = false;
                } finally {
                    saveBtn.disabled = seleccionados.size === 0;
                }
            });

            updateSelectionUi();
            renderCalendarBody();
            if (typeof window.Punto29CustomSelect?.init === 'function') {
                window.Punto29CustomSelect.init(dialog);
            }
            dialog.showModal();
        });
    }

    window.abrirFechasEspecialesModal = abrirFechasEspecialesModal;
})();
