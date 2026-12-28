/* Planificación y proyección de asistencia separadas. */
const ESTADOS_PLAN = { trabaja: 'Trabajo', descanso: 'Descanso', permiso: 'Permiso', vacaciones: 'Vacaciones', doblete: 'Dobleteo', apoyo: 'Apoyo' };
const ICONOS_ESTADOS_PLAN = {
    trabaja: 'fa-briefcase',
    descanso: 'fa-mug-hot',
    permiso: 'fa-file-signature',
    vacaciones: 'fa-umbrella-beach',
    doblete: 'fa-layer-group',
    apoyo: 'fa-people-carry-box'
};
const ESTADOS_APROBACION_PLAN = { en_proceso: 'En proceso', visto: 'Visto', aprobado: 'Aprobado', rechazado: 'Rechazado' };
let contextoAgenda = { asistencia: [], feriados: [], hoy: '' };
let renderAgendaVersion = 0;

function obtenerTurnoOpuesto(turnoId) {
    const activos = obtenerTurnos().filter(t => (t.estado || 'activo') !== 'inactivo');
    const actual = activos.find(t => String(t.id) === String(turnoId)) || obtenerTurno(turnoId);
    if (!actual) return null;
    const esNoche = typeof esTurnoNoche === 'function' ? esTurnoNoche(actual) : (/noche|tarde/i.test(actual.nombre || '') || String(actual.id_global || '').toUpperCase() === 'NOCHE');
    const otros = activos.filter(t => String(t.id) !== String(actual.id));
    const mismoBloque = t => (typeof esTurnoNoche === 'function' ? esTurnoNoche(t) : /noche|tarde/i.test(t.nombre || '')) === esNoche;
    const canonicoOpuesto = otros.find(t => typeof esTurnoCanonico === 'function' && esTurnoCanonico(t) && !mismoBloque(t));
    const opuesto = otros.find(t => !mismoBloque(t));
    return canonicoOpuesto || opuesto || otros[0] || null;
}

function renderizarStepperAprobacion(estadoActual = 'en_proceso') {
    const actual = Object.hasOwn(ESTADOS_APROBACION_PLAN, estadoActual) ? estadoActual : 'en_proceso';
    const step1 = actual === 'en_proceso' ? 'is-active' : 'is-done';
    const step2 = actual === 'visto' ? 'is-active' : (actual === 'aprobado' || actual === 'rechazado' ? 'is-done' : 'is-pending');
    const step3 = actual === 'aprobado' ? 'is-approved' : (actual === 'rechazado' ? 'is-rejected' : 'is-pending');
    const step3Label = actual === 'rechazado' ? 'Rechazado' : (actual === 'aprobado' ? 'Aprobado' : 'Aprobado / Rechazado');
    const step3Icon = actual === 'rechazado' ? 'fa-xmark' : 'fa-check';
    return `<div class="plan-approval-wrap" data-approval-stepper>
        <span class="plan-approval-title"><i class="fa-solid fa-route" aria-hidden="true"></i> Seguimiento de aprobación RR. HH.</span>
        <ol class="plan-approval-stepper" aria-label="Flujo de aprobación de RR. HH.">
            <li class="stepper-item ${step1}">
                <span class="stepper-dot"><i class="fa-solid fa-clock" aria-hidden="true"></i></span>
                <span class="stepper-label">1. En proceso</span>
            </li>
            <li class="stepper-item ${step2}">
                <span class="stepper-dot"><i class="fa-solid fa-eye" aria-hidden="true"></i></span>
                <span class="stepper-label">2. Visto</span>
            </li>
            <li class="stepper-item ${step3}">
                <span class="stepper-dot"><i class="fa-solid ${step3Icon}" aria-hidden="true"></i></span>
                <span class="stepper-label">3. ${step3Label}</span>
            </li>
        </ol>
    </div>`;
}

function diasPeriodoAgenda(fecha, modo) {
    const inicio = modo === 'quincena' ? new Date(fecha.getFullYear(), fecha.getMonth(), fecha.getDate() <= 15 ? 1 : 16) : obtenerInicioSemana(fecha);
    const cantidad = modo === 'quincena' ? (inicio.getDate() === 1 ? 15 : new Date(inicio.getFullYear(), inicio.getMonth() + 1, 0).getDate() - 15) : 7;
    return Array.from({ length: cantidad }, (_, i) => { const dia = new Date(inicio); dia.setDate(inicio.getDate() + i); return formatearFechaISO(dia); });
}

function horarioDesdePlan(plan, trabajador) {
    const turno = obtenerTurno(plan.turnoId);
    const sedeId = plan.estado === 'apoyo' ? plan.sedeDestinoId : plan.sedeId;
    return { ...plan, trabajadorId: trabajador.id, sedeId, sede: obtenerSede(sedeId)?.nombre || '', turno: turno?.nombre || '',
        horaInicio: turno?.horaInicio || '', horaFin: turno?.horaFin || '',
        estado: ['doblete', 'apoyo'].includes(plan.estado) ? 'trabaja' : plan.estado,
        tipo: plan.estado, doblete: plan.estado === 'doblete', turnoExtraId: plan.segundoTurnoId, apoyoConfirmado: plan.estado === 'apoyo' };
}

function configuracionPuestos(sedeId, turnoId) {
    const lista = obtenerColeccion('asignacionesCatalogo').filter(a => Number(a.sedeId) === Number(sedeId));
    if (!turnoId) {
        return {
            subareaIds: [...new Set(lista.flatMap(a => a.subareaIds || []).map(Number))],
            puestos: lista.flatMap(a => a.puestos || [])
        };
    }
    const turno = obtenerTurno(turnoId);
    return lista.find(a => String(a.turnoId) === String(turno?.id_global || turnoId));
}

function configuracionPuesto(sedeId, turnoId, puestoId) {
    if (!turnoId) {
        const matches = obtenerColeccion('asignacionesCatalogo')
            .filter(a => Number(a.sedeId) === Number(sedeId))
            .flatMap(a => (a.puestos || []).filter(p => Number(p.subareaId) === Number(puestoId)));
        if (!matches.length) return { prioridad: 9999, minimoNormal: 0, minimoRush: 0 };
        return {
            prioridad: Math.min(...matches.map(p => Number(p.prioridad ?? 9999))),
            minimoNormal: matches.reduce((sum, p) => sum + Number(p.minimoNormal || 0), 0),
            minimoRush: matches.reduce((sum, p) => sum + Number(p.minimoRush || 0), 0)
        };
    }
    return configuracionPuestos(sedeId, turnoId)?.puestos?.find(p => Number(p.subareaId) === Number(puestoId)) || { prioridad: 9999, minimoNormal: 0, minimoRush: 0 };
}

function fechaDemanda(fecha, sedeId, areaId = null) {
    const especiales = obtenerColeccion('fechasEspeciales').filter(f => f.fecha === fecha && (f.sedeId == null || f.sedeId === '' || f.sedeId === 'all' || Number(f.sedeId) === Number(sedeId)));
    const feriados = contextoAgenda.feriados.filter(f => f.fecha === fecha && (!f.sedeId || Number(f.sedeId) === Number(sedeId)) && (!areaId || !f.areaId || Number(f.areaId) === Number(areaId)));
    const domingo = new Date(fecha + 'T12:00:00').getDay() === 0;
    return { rush: domingo || especiales.length > 0 || feriados.length > 0,
        etiqueta: [...new Set([...(domingo ? ['Domingo'] : []), ...especiales.map(e => e.nombre || e.tipo), ...feriados.map(f => f.nombre || 'Feriado')])].join(' · ') };
}

function estadoPlan(horario) {
    if (horario?.doblete) return 'doblete';
    if (horario?.tipo === 'apoyo') return 'apoyo';
    // Una falta heredada se muestra solo como resultado de asistencia, nunca como opción futura.
    return Object.hasOwn(ESTADOS_PLAN, horario?.estado) ? horario.estado : 'trabaja';
}

function resultadoAsistencia(trabajadorId, fecha) {
    const hoy = contextoAgenda.hoy || new Intl.DateTimeFormat('en-CA', { timeZone: 'America/Lima' }).format(new Date());
    return fecha < hoy ? contextoAgenda.asistencia.find(r => String(r.trabajadorId) === String(trabajadorId) && r.fecha === fecha) : null;
}

function cubreTurno(horario, sedeId, turnoId, turnoFiltro) {
    if (horario?.estado !== 'trabaja' || Number(horario.sedeId) !== Number(sedeId)) return false;
    const ids = [horario.turnoId];
    if (horario.doblete) ids.push(horario.turnoExtraId || horario.segundoTurnoId || horario.doblete?.turnoExtraId);
    const activos = ids.filter(v => v !== null && v !== undefined && v !== '' && Number(v) !== 0);
    if (turnoFiltro && turnoFiltro !== 'all') {
        return activos.some(id => turnoPerteneceFiltroAgenda(id, turnoFiltro));
    }
    if (!turnoId) return true;
    return activos.some(id => Number(id) === Number(turnoId));
}

function coberturaPuesto(trabajadores, puestoId, fecha, sedeId, turnoId, turnoFiltro) {
    const puesto = obtenerColeccion('subareas').find(p => Number(p.id) === Number(puestoId));
    const config = configuracionPuesto(sedeId, turnoId, puestoId);
    const rush = fechaDemanda(fecha, sedeId, puesto?.areaId).rush;
    const minimo = Number(rush ? config.minimoRush : config.minimoNormal);
    const disponibles = trabajadores.filter(w => Number(w.subareaId) === Number(puestoId) && cubreTurno(obtenerHorarioReal(w.id, fecha), sedeId, turnoId, turnoFiltro) && resultadoAsistencia(w.id, fecha)?.estado !== 'falta').length;
    return { minimo, disponibles, deficit: Math.max(0, minimo - disponibles), rush };
}

function resumenHorasPlan(trabajador, fechas) {
    let manana = 0, noche = 0, minutos = 0;
    fechas.forEach(fecha => {
        const h = obtenerHorarioReal(trabajador.id, fecha);
        if (h?.estado !== 'trabaja') return;
        const ids = [h.turnoId];
        if (h.doblete) ids.push(h.turnoExtraId || h.segundoTurnoId || h.doblete?.turnoExtraId);
        [...new Set(ids.filter(Boolean))].forEach(id => {
            const t = obtenerTurno(id);
            if (!t) return;
            if (typeof esTurnoNoche === 'function' ? esTurnoNoche(t) : /tarde|noche/i.test(t.nombre)) noche++; else manana++;
            minutos += Math.max(0, diferenciaMinutos(t.horaInicio, t.horaFin) - Number(t.refrigerioMinutos || 0));
        });
    });
    const pactadas = Number(trabajador.jornadaSemanalHoras) || null;
    return { manana, noche, horas: minutos / 60, pactadas: pactadas ? pactadas * fechas.length / 7 : null };
}

async function cargarContextoAgenda(desde, hasta) {
    const response = await fetch('/api/horarios/agenda-contexto?' + new URLSearchParams({ desde, hasta }));
    const data = await response.json();
    if (!response.ok) throw new Error(data.message || 'No se pudo verificar asistencia. Recarga antes de editar.');
    return data;
}

function formatearTituloPeriodoAgenda(dias) {
    if (!dias?.length) return '';
    const inicio = new Date(dias[0] + 'T12:00:00');
    const fin = new Date(dias.at(-1) + 'T12:00:00');
    const mesInicio = NOMBRES_MESES[inicio.getMonth()];
    const mesFin = NOMBRES_MESES[fin.getMonth()];
    if (inicio.getFullYear() === fin.getFullYear()) {
        if (inicio.getMonth() === fin.getMonth()) {
            return `${inicio.getDate()} – ${fin.getDate()} ${mesFin} ${fin.getFullYear()}`;
        }
        return `${inicio.getDate()} ${mesInicio} – ${fin.getDate()} ${mesFin} ${fin.getFullYear()}`;
    }
    return `${inicio.getDate()} ${mesInicio} ${inicio.getFullYear()} – ${fin.getDate()} ${mesFin} ${fin.getFullYear()}`;
}

function actualizarTituloPeriodoAgenda(dias) {
    const titulo = document.querySelector('#calendarMonth') || document.querySelector('#calendarTitle');
    if (titulo && dias?.length) titulo.textContent = formatearTituloPeriodoAgenda(dias);
}

async function renderizarAgendaMatriz() {
    const container = document.querySelector('#weeklyCalendar');
    if (!container) return;
    const version = ++renderAgendaVersion;
    const dias = diasPeriodoAgenda(fechaCalendario, modoCalendario);
    actualizarTituloPeriodoAgenda(dias);
    container.innerHTML = '<p role="status">Cargando planificación y asistencia…</p>';
    try {
        const contexto = await cargarContextoAgenda(dias[0], dias.at(-1));
        if (version !== renderAgendaVersion) return;
        contextoAgenda = contexto;
        pintarAgendaMatriz(container, dias);
    } catch (error) {
        if (version === renderAgendaVersion) container.innerHTML = `<p role="alert">${escaparHTML(error.message)}</p><button class="btn btn-secondary" type="button" onclick="renderizarAgendaMatriz()">Reintentar</button>`;
    }
}

function infoTurnoMatriz(nombreTurno) {
    const norm = String(nombreTurno || '').toLowerCase().normalize('NFD').replace(/[\u0300-\u036f]/g, '');
    if (/\b(dia|manana)\b/.test(norm)) return { clase: 'shift-day', icono: 'fa-sun' };
    if (/\bnoche\b/.test(norm)) return { clase: 'shift-night', icono: 'fa-moon' };
    return { clase: 'shift-custom', icono: 'fa-clock' };
}

function formatearHorasResumen(minutos) {
    const m = Number(minutos || 0);
    if (m <= 0) return '';
    const h = m / 60;
    return Number.isInteger(h) ? `${h}h` : `${h.toFixed(1)}h`;
}

const ICONOS_ESTADOS_MATRIZ = { trabaja: 'fa-briefcase', asistio: 'fa-briefcase', descanso: 'fa-bed', permiso: 'fa-file-medical', vacaciones: 'fa-umbrella-beach', doblete: 'fa-bolt', apoyo: 'fa-right-left', falta: 'fa-triangle-exclamation', tardanza: 'fa-triangle-exclamation', incompleto: 'fa-triangle-exclamation', sin_marca: 'fa-triangle-exclamation' };

function turnoObjetivoCobertura(trabajadores, puestoId, fecha, sedeId, turnoId, turnoFiltro) {
    if (turnoId) return obtenerTurno(turnoId) || null;
    const activos = obtenerTurnos().filter(t => t.estado !== 'inactivo');
    return activos.find(t => coberturaPuesto(trabajadores, puestoId, fecha, sedeId, t.id, turnoFiltro).deficit > 0) || activos[0] || null;
}

function pintarAgendaMatriz(container, dias) {
    const { sedeId, turnoId, turnoFiltro } = obtenerFiltroAgenda();
    const mostrarBadgeTurno = !turnoId;
    const hoy = contextoAgenda.hoy || new Intl.DateTimeFormat('en-CA', { timeZone: 'America/Lima' }).format(new Date());
    const todos = obtenerTrabajadores().filter(w => w.estado === 'activo');
    const areaFiltro = document.querySelector('#filterArea')?.value;
    const buscar = document.querySelector('#searchWorker')?.value.trim().toLowerCase() || '';
    const filtroTurnoActivo = Boolean(turnoFiltro && turnoFiltro !== 'all');
    const coincideTurnoHabitual = w => filtroTurnoActivo
        ? turnoPerteneceFiltroAgenda(w.turnoId, turnoFiltro)
        : (!turnoId || Number(w.turnoId) === Number(turnoId));
    const visibles = todos.filter(w => (!areaFiltro || areaFiltro === 'all' || String(w.areaId) === areaFiltro) && nombreCompleto(w).toLowerCase().includes(buscar)
        && ((Number(w.sedeId) === sedeId && coincideTurnoHabitual(w)) || dias.some(d => cubreTurno(obtenerHorarioReal(w.id, d), sedeId, turnoId, turnoFiltro))));
    const ids = new Set([...(configuracionPuestos(sedeId, turnoId)?.subareaIds || []), ...visibles.map(w => w.subareaId || 0)].map(Number));
    const puestos = [...ids].map(id => ({ id, ...(obtenerColeccion('subareas').find(p => Number(p.id) === id) || { nombre: 'Sin puesto' }), ...configuracionPuesto(sedeId, turnoId, id) }))
        .filter(p => !areaFiltro || areaFiltro === 'all' || String(p.areaId) === areaFiltro)
        .sort((a, b) => a.prioridad - b.prioridad || a.nombre.localeCompare(b.nombre));
    const etiquetas = { asistio: 'Asistió', tardanza: 'Tardanza', falta: 'Falta', incompleto: 'Incompleto', descanso: 'Descanso', sin_marca: 'Sin marca' };
    let html = `<table class="agenda-matrix"><thead><tr><th class="matrix-position">Puesto</th><th class="matrix-worker">Trabajador</th>${dias.map(d => {
        const demanda = fechaDemanda(d, sedeId);
        const esHoy = d === hoy;
        const esPasado = d < hoy;
        const thClasses = [demanda.rush ? 'matrix-rush' : '', esHoy ? 'matrix-today' : '', esPasado ? 'matrix-header-past' : ''].filter(Boolean).join(' ');
        const diaCorto = NOMBRES_DIAS[new Date(d + 'T12:00:00').getDay()].slice(0, 3);
        return `<th class="${thClasses}">${d.slice(8)}/${d.slice(5, 7)}<small>${diaCorto}</small>${esHoy ? '<span class="today-pill">Hoy</span>' : ''}${esPasado ? '<span class="past-head-tag"><i class="fa-solid fa-lock" aria-hidden="true"></i> Cumplido</span>' : ''}${demanda.rush ? `<span class="rush-tag" title="${escaparHTML(demanda.etiqueta)}">✦ ${escaparHTML(demanda.etiqueta)}</span>` : ''}</th>`;
    }).join('')}<th class="matrix-summary-start matrix-count-col">T. Mañanas</th><th class="matrix-count-col">T. Tardes/Noches</th><th>Total horas / Pactadas</th></tr></thead><tbody>`;
    puestos.forEach(puesto => {
        const puestoNombreBase = formatearNombreCatalogo(puesto.nombre);
        const puestoNombreEsc = escaparHTML(puestoNombreBase);
        const sedeNombreEsc = escaparHTML(obtenerSede(sedeId)?.nombre || '');
        html += `<tr class="matrix-coverage"><th class="matrix-position">${puestoNombreEsc}</th><th class="matrix-worker">Cobertura por día</th>${dias.map(d => {
            const c = coberturaPuesto(todos, puesto.id, d, sedeId, turnoId, turnoFiltro);
            if (!c.deficit) return `<td class="coverage-ok" title="Dotación cubierta">${c.disponibles}/${c.minimo}${c.rush ? ' ✦' : ''}</td>`;
            const objetivo = turnoObjetivoCobertura(todos, puesto.id, d, sedeId, turnoId, turnoFiltro);
            const cupo = objetivo ? coberturaPuesto(todos, puesto.id, d, sedeId, objetivo.id, turnoFiltro) : null;
            const turnoDestino = objetivo?.id || turnoId || '';
            const deficitDestino = cupo && cupo.deficit ? cupo.deficit : c.deficit;
            const dataCubrir = `data-cubrir-puesto="${escaparHTML(String(puesto.id))}" data-cubrir-puesto-nombre="${puestoNombreEsc}" data-cubrir-sede="${escaparHTML(String(sedeId))}" data-cubrir-sede-nombre="${sedeNombreEsc}" data-cubrir-fecha="${escaparHTML(d)}" data-cubrir-turno="${escaparHTML(String(turnoDestino))}" data-cubrir-deficit="${escaparHTML(String(deficitDestino))}"`;
            return `<td class="coverage-low${c.disponibles === 0 ? ' coverage-critical' : ''}" title="Faltan ${c.deficit} personas; haz clic para buscar personal disponible de otras sedes"><span class="coverage-ratio">${c.disponibles}/${c.minimo}${c.rush ? ' ✦' : ''}</span><button type="button" class="coverage-alert" data-cubrir-falta ${dataCubrir} aria-label="Cubrir falta de ${puestoNombreEsc}: faltan ${c.deficit} personas"><i class="fa-solid fa-triangle-exclamation" aria-hidden="true"></i> Faltan ${c.deficit}</button></td>`;
        }).join('')}<td class="matrix-summary-col matrix-summary-start" colspan="3">${puesto.prioridad === 9999 ? 'Sin prioridad' : 'Prioridad ' + puesto.prioridad}</td></tr>`;
        const workers = visibles.filter(w => Number(w.subareaId || 0) === puesto.id).sort((a, b) => nombreCompleto(a).localeCompare(nombreCompleto(b)));
        workers.forEach((w, index) => {
            const resumen = resumenHorasPlan(w, dias);
            const rowClass = `matrix-worker-row${index % 2 === 1 ? ' matrix-row-alt' : ''}`;
            const avatarWorker = typeof renderizarAvatarTrabajador === 'function' ? renderizarAvatarTrabajador(w, 'matrix-worker-avatar') : '';
            html += `<tr class="${rowClass}">${index === 0 ? `<th class="matrix-position" rowspan="${workers.length}">${escaparHTML(formatearNombreCatalogo(puesto.nombre))}</th>` : ''}<th class="matrix-worker"><div class="matrix-worker-card">${avatarWorker}<div class="matrix-worker-copy"><strong>${escaparHTML(nombreCompleto(w))}</strong><small>${escaparHTML(obtenerNombresCargos(w))}</small></div></div></th>`;
            html += dias.map(d => {
                const h = obtenerHorarioReal(w.id, d);
                const planState = estadoPlan(h);
                const esPasado = d < hoy;
                const esHoy = d === hoy;
                const real = esPasado ? resultadoAsistencia(w.id, d) : null;
                const tdClass = esPasado ? 'matrix-day-past' : esHoy ? 'matrix-day-today' : '';
                const turnoTxt = h?.turno ? formatearNombreCatalogo(h.turno) : '';
                const turnoMeta = infoTurnoMatriz(turnoTxt);
                let shiftBadgeHtml = '';
                if (mostrarBadgeTurno && planState === 'doblete') {
                    const turno2Obj = obtenerTurno(h?.turnoExtraId || h?.segundoTurnoId || h?.doblete?.turnoExtraId);
                    const turno2Txt = turno2Obj?.nombre ? formatearNombreCatalogo(turno2Obj.nombre) : '';
                    const turno2Meta = infoTurnoMatriz(turno2Txt);
                    shiftBadgeHtml = `<span class="plan-dual-shifts">${turnoTxt ? `<span class="cell-shift-line ${turnoMeta.clase}"><i class="fa-solid ${turnoMeta.icono}" aria-hidden="true"></i>${escaparHTML(turnoTxt)}</span>` : ''}${turno2Txt ? `<span class="cell-shift-line ${turno2Meta.clase}"><i class="fa-solid ${turno2Meta.icono}" aria-hidden="true"></i>${escaparHTML(turno2Txt)}</span>` : ''}</span>`;
                } else if (mostrarBadgeTurno && turnoTxt) {
                    shiftBadgeHtml = `<span class="cell-shift-line ${turnoMeta.clase}"><i class="fa-solid ${turnoMeta.icono}" aria-hidden="true"></i>${escaparHTML(turnoTxt)}</span>`;
                }

                if (esPasado) {
                    let pastState = real ? real.estado : (planState === 'descanso' ? 'descanso' : 'sin_marca');
                    let pastLabel = etiquetas[pastState] || 'Sin marca';
                    if (pastState === 'asistio' && real?.minutosTrabajados) {
                        pastLabel = `Asistió · ${formatearHorasResumen(real.minutosTrabajados)}`;
                    } else if (pastState === 'tardanza') {
                        pastLabel = `Tardanza ${real?.tardanza || 0}m`;
                    } else if (pastState === 'incompleto') {
                        pastLabel = 'Sin marca completa';
                    }
                    const lockedByReal = Boolean(real && !agendaEsAdminGeneral());
                    const planNote = `Plan: ${ESTADOS_PLAN[planState]}`;
                    return `<td class="${tdClass}"><button type="button" class="plan-cell is-past plan-${pastState}" data-plan-worker="${w.id}" data-plan-date="${d}" ${lockedByReal ? 'disabled' : ''} title="${real ? 'Resultado real de Asistencia; planificación bloqueada' : 'Día cumplido sin marcación registrada'}"><span class="past-state-line"><i class="fa-solid ${ICONOS_ESTADOS_MATRIZ[pastState] || 'fa-triangle-exclamation'}" aria-hidden="true"></i>${escaparHTML(pastLabel)}</span>${shiftBadgeHtml}<small class="past-plan-note">${escaparHTML(planNote)}</small></button></td>`;
                }

                const label = ESTADOS_PLAN[planState];
                const turnoExtraObj = planState === 'doblete'
                    ? obtenerTurno(h?.turnoExtraId || h?.segundoTurnoId || h?.doblete?.turnoExtraId)
                    : null;
                const horasExtra = turnoExtraObj?.horaInicio && turnoExtraObj?.horaFin
                    ? ` · ${turnoExtraObj.horaInicio}–${turnoExtraObj.horaFin}`
                    : '';
                const hoursText = planState === 'doblete'
                    ? (h?.horaInicio ? `${h.horaInicio}–${h.horaFin}${horasExtra}` : (mostrarBadgeTurno ? 'Día y Noche' : ''))
                    : (['trabaja', 'apoyo'].includes(planState) && h?.horaInicio ? `${h.horaInicio}–${h.horaFin}` : '');
                return `<td class="${tdClass}"><button type="button" class="plan-cell plan-${planState}" data-plan-worker="${w.id}" data-plan-date="${d}" title="Editar planificación"><span class="cell-state-label"><i class="fa-solid ${ICONOS_ESTADOS_MATRIZ[planState]}" aria-hidden="true"></i> ${escaparHTML(label)}</span>${shiftBadgeHtml}${hoursText ? `<small>${escaparHTML(hoursText)}</small>` : ''}${planState === 'apoyo' && h?.sede ? `<small class="cell-support-tag">${escaparHTML(h.sede)}</small>` : ''}</button></td>`;
            }).join('');
            html += `<td class="matrix-summary-col matrix-summary-start matrix-count-col${resumen.manana === 0 ? ' is-zero' : ''}">${resumen.manana}</td><td class="matrix-summary-col matrix-count-col${resumen.noche === 0 ? ' is-zero' : ''}">${resumen.noche}</td><td class="matrix-summary-col ${resumen.pactadas && resumen.horas > resumen.pactadas ? 'coverage-low' : ''}"><strong>${resumen.horas.toFixed(1)} h</strong><small>${resumen.pactadas ? '/ ' + resumen.pactadas.toFixed(1) + ' h pactadas' : 'Jornada sin definir'}</small></td></tr>`;
        });
    });
    container.innerHTML = html + '</tbody></table>' + (!puestos.length ? '<p>No hay puestos o trabajadores para este filtro.</p>' : '');
    container.querySelectorAll('[data-plan-worker]').forEach(button => button.onclick = () => abrirDiaPlanificado(button.dataset.planWorker, button.dataset.planDate));
    container.querySelectorAll('[data-cubrir-falta]').forEach(button => button.addEventListener('click', event => {
        event.stopPropagation();
        const params = {
            puestoId: button.dataset.cubrirPuesto,
            puestoNombre: button.dataset.cubrirPuestoNombre,
            sedeId: button.dataset.cubrirSede,
            sedeNombre: button.dataset.cubrirSedeNombre,
            fecha: button.dataset.cubrirFecha,
            turnoId: button.dataset.cubrirTurno,
            deficit: button.dataset.cubrirDeficit
        };
        if (typeof window.abrirCubrirFalta === 'function') window.abrirCubrirFalta(params);
        else if (typeof mostrarNotificacionHorarios === 'function') mostrarNotificacionHorarios('El panel Cubrir falta aún no está disponible. Recarga la página.', 'warning');
    }));
    actualizarTituloPeriodoAgenda(dias);
}

async function abrirDiaPlanificado(trabajadorId, fecha) {
    const trabajador = obtenerTrabajador(trabajadorId);
    if (!trabajador) return;
    try {
        contextoAgenda = await cargarContextoAgenda(fecha, fecha);
        const real = resultadoAsistencia(trabajadorId, fecha);
        if (real && !agendaEsAdminGeneral()) { mostrarNotificacionHorarios('Día cumplido con asistencia. Solo Admin General puede desbloquearlo.', 'warning'); return; }
        const horario = obtenerHorarioReal(trabajadorId, fecha);
        const puesto = obtenerColeccion('subareas').find(p => Number(p.id) === Number(trabajador.subareaId));
        const turnoHabitual = obtenerTurno(trabajador.turnoId) || obtenerTurno(horario?.turnoId);
        const turnoOpuesto = obtenerTurnoOpuesto(turnoHabitual?.id || trabajador.turnoId);
        const sedeOrigenId = Number(trabajador.sedeId || 0);
        const turnosActivos = obtenerTurnos().filter(t => t.estado !== 'inactivo').map(t => {
            const etiqueta = formatearNombreCatalogo(t.nombre);
            const horarioTexto = t.horaInicio && t.horaFin ? ` · ${t.horaInicio}–${t.horaFin}` : '';
            return [String(t.id), `${etiqueta}${horarioTexto}`];
        });
        const sedesDestino = obtenerSedes()
            .filter(s => s.estado !== 'inactivo' && Number(s.id) !== sedeOrigenId)
            .map(s => [String(s.id), formatearNombreCatalogo(s.nombre)]);
        const sedeDestinoInicial = (horario?.tipo === 'apoyo' && Number(horario.sedeId) !== sedeOrigenId)
            ? String(horario.sedeId)
            : '';
        const estadoInicial = estadoPlan(horario);
        const estadoAprobacionActual = horario?.estadoAprobacion || 'en_proceso';

        await abrirDialogoHorarios({
            titulo: 'Configurar día',
            clase: 'plan-modal-dialog',
            texto: real
                ? 'Día cumplido con asistencia registrada. Solo Admin General puede modificar la planificación indicando motivo.'
                : 'Elige el estado planificado. Solo se muestran los campos necesarios.',
            contexto: [
                ['Trabajador', nombreCompleto(trabajador)],
                ['Puesto', puesto?.nombre ? formatearNombreCatalogo(puesto.nombre) : 'Sin puesto'],
                ['Fecha', fecha],
                ['Turno habitual', turnoHabitual?.nombre ? formatearNombreCatalogo(turnoHabitual.nombre) : 'Sin turno'],
            ],
            campos: [
                { nombre: 'estado', label: 'Estado planificado', tipo: 'select', valor: estadoInicial, opciones: Object.entries(ESTADOS_PLAN), obligatorio: true },
                { nombre: 'fechaInicio', label: 'Fecha inicio *', tipo: 'date', valor: horario?.fechaInicio || fecha },
                { nombre: 'fechaFin', label: 'Fecha fin *', tipo: 'date', valor: horario?.fechaFin || fecha },
                { nombre: 'fechaApoyo', label: 'Día / Fecha *', tipo: 'date', valor: fecha },
                { nombre: 'turnoId', label: 'Turno *', tipo: 'select', valor: String(horario?.turnoId || trabajador.turnoId || ''), opciones: turnosActivos },
                { nombre: 'sedeDestinoId', label: 'Sede destino *', tipo: 'select', valor: sedeDestinoInicial, opciones: [['', 'Seleccionar sede de destino'], ...sedesDestino] },
                { nombre: 'motivo', label: 'Motivo', tipo: 'textarea', valor: horario?.motivo || '', obligatorio: Boolean(real) },
            ],
            montar(form) {
                const fieldsWrap = form.querySelector('.horarios-dialog-fields');
                const selector = form.elements.estado;
                const stateLabel = selector.closest('label');
                stateLabel.classList.add('plan-state-select');

                // Encabezado + paleta de 6 botones compactos con iconos
                const heading = document.createElement('span');
                heading.className = 'plan-state-heading';
                heading.textContent = 'Estado planificado';
                const paleta = document.createElement('div');
                paleta.className = 'plan-state-palette';
                paleta.setAttribute('role', 'group');
                paleta.setAttribute('aria-label', 'Estado planificado');
                Object.entries(ESTADOS_PLAN).forEach(([id, texto]) => {
                    const boton = document.createElement('button');
                    boton.type = 'button';
                    boton.className = `plan-state plan-${id}`;
                    boton.dataset.state = id;
                    boton.innerHTML = `<i class="fa-solid ${ICONOS_ESTADOS_PLAN[id] || 'fa-circle'}" aria-hidden="true"></i><span>${escaparHTML(texto)}</span>`;
                    boton.onclick = () => {
                        selector.value = id;
                        actualizar();
                    };
                    paleta.append(boton);
                });
                stateLabel.after(heading, paleta);

                // Aviso corto automático para Dobleteo
                const dobleteBanner = document.createElement('div');
                dobleteBanner.className = 'plan-double-banner';
                dobleteBanner.setAttribute('role', 'status');
                const turnoTxtA = turnoHabitual?.nombre ? formatearNombreCatalogo(turnoHabitual.nombre) : 'Día';
                const turnoTxtB = turnoOpuesto?.nombre ? formatearNombreCatalogo(turnoOpuesto.nombre) : 'el turno opuesto';
                dobleteBanner.innerHTML = `<i class="fa-solid fa-layer-group" aria-hidden="true"></i><div><strong>Dobleteo automático</strong><p>Se asignará automáticamente en <b>Día y Noche</b> para este día (${escaparHTML(turnoTxtA)} + ${escaparHTML(turnoTxtB)}).</p></div>`;
                paleta.after(dobleteBanner);

                // Agrupar fechas de vacaciones en una fila compacta de 2 columnas
                const fechaIniLabel = form.elements.fechaInicio.closest('label');
                const fechaFinLabel = form.elements.fechaFin.closest('label');
                const vacDatesRow = document.createElement('div');
                vacDatesRow.className = 'plan-date-pair';
                vacDatesRow.append(fechaIniLabel, fechaFinLabel);
                dobleteBanner.after(vacDatesRow);

                // Agrupar Día + Turno de apoyo en fila compacta de 2 columnas
                const fechaApoyoLabel = form.elements.fechaApoyo.closest('label');
                const turnoLabel = form.elements.turnoId.closest('label');
                const apoyoTopRow = document.createElement('div');
                apoyoTopRow.className = 'plan-date-pair';
                apoyoTopRow.append(fechaApoyoLabel, turnoLabel);
                vacDatesRow.after(apoyoTopRow);

                const sedeDestinoLabel = form.elements.sedeDestinoId.closest('label');
                const placeholderDestino = form.elements.sedeDestinoId.querySelector('option[value=""]');
                if (placeholderDestino) {
                    placeholderDestino.hidden = true;
                    placeholderDestino.disabled = true;
                    placeholderDestino.dataset.placeholder = 'true';
                }
                const motivoLabel = form.elements.motivo.closest('label');
                const motivoInput = form.elements.motivo;
                apoyoTopRow.after(sedeDestinoLabel, motivoLabel);

                // Stepper horizontal 1 -> 2 -> 3 de aprobación RR. HH.
                const stepperWrap = document.createElement('div');
                stepperWrap.innerHTML = renderizarStepperAprobacion(estadoAprobacionActual);
                const stepperEl = stepperWrap.firstElementChild;
                fieldsWrap.append(stepperEl);

                const setLabelText = (input, text) => {
                    const label = input.closest('label');
                    const textNode = [...label.childNodes].find(n => n.nodeType === 3);
                    if (textNode) textNode.textContent = text;
                };

                const actualizar = () => {
                    const state = selector.value;
                    paleta.querySelectorAll('button').forEach(b => b.setAttribute('aria-pressed', String(b.dataset.state === state)));

                    // Ocultar todo por defecto y mostrar únicamente lo necesario según estado
                    dobleteBanner.hidden = state !== 'doblete';
                    vacDatesRow.hidden = state !== 'vacaciones';
                    fechaIniLabel.hidden = state !== 'vacaciones';
                    fechaFinLabel.hidden = state !== 'vacaciones';
                    form.elements.fechaInicio.required = state === 'vacaciones';
                    form.elements.fechaFin.required = state === 'vacaciones';

                    const mostrarTurno = ['trabaja', 'apoyo'].includes(state);
                    apoyoTopRow.hidden = !mostrarTurno;
                    fechaApoyoLabel.hidden = state !== 'apoyo';
                    turnoLabel.hidden = !mostrarTurno;
                    apoyoTopRow.classList.toggle('plan-single-field', state === 'trabaja');
                    sedeDestinoLabel.hidden = state !== 'apoyo';
                    form.elements.fechaApoyo.required = state === 'apoyo';
                    form.elements.turnoId.required = state === 'apoyo';
                    form.elements.sedeDestinoId.required = state === 'apoyo';

                    const showMotivo = Boolean(real) || ['permiso', 'vacaciones', 'apoyo'].includes(state);
                    motivoLabel.hidden = !showMotivo;
                    motivoInput.required = Boolean(real) || ['permiso', 'apoyo'].includes(state);
                    if (real && ['trabaja', 'descanso', 'doblete'].includes(state)) {
                        setLabelText(motivoInput, 'Motivo obligatorio de desbloqueo *');
                        motivoInput.placeholder = 'Explica por qué modificas un día ya cumplido';
                    } else if (state === 'permiso') {
                        setLabelText(motivoInput, 'Motivo del permiso *');
                        motivoInput.placeholder = 'Describe brevemente el motivo del permiso';
                    } else if (state === 'vacaciones') {
                        setLabelText(motivoInput, 'Motivo / Observación (opcional)');
                        motivoInput.placeholder = 'Observación adicional (opcional)';
                    } else if (state === 'apoyo') {
                        setLabelText(motivoInput, 'Motivo del apoyo *');
                        motivoInput.placeholder = 'Ej. Cobertura por ausencia o refuerzo en hora punta';
                    }

                    stepperEl.hidden = !['permiso', 'vacaciones', 'apoyo'].includes(state);

                    // Actualizar estado de CustomSelect si está presente
                    if (typeof window.Punto29CustomSelect?.refresh === 'function') {
                        window.Punto29CustomSelect.refresh();
                    }
                };
                selector.onchange = actualizar;
                actualizar();
            },
            guardar: async valores => {
                const state = valores.estado;
                const payloadDia = {
                    trabajadorId: trabajador.id,
                    fecha: state === 'apoyo' ? (valores.fechaApoyo || fecha) : fecha,
                    estado: state,
                    turnoId: ['trabaja', 'apoyo'].includes(state)
                        ? Number(valores.turnoId || horario?.turnoId || trabajador.turnoId)
                        : Number(horario?.turnoId || trabajador.turnoId),
                    motivo: valores.motivo || '',
                };

                if (state === 'doblete') {
                    if (!turnoOpuesto) throw new Error('No se encontró un segundo turno (Día/Noche) activo para asignar Dobleteo.');
                    payloadDia.segundoTurnoId = Number(turnoOpuesto.id);
                } else if (state === 'apoyo') {
                    if (!valores.sedeDestinoId) throw new Error('Selecciona la sede destino.');
                    if (Number(valores.sedeDestinoId) === sedeOrigenId) throw new Error('La sede destino del apoyo debe ser distinta a la sede actual del trabajador.');
                    if (!valores.motivo?.trim()) throw new Error('Indica el motivo del apoyo.');
                    payloadDia.sedeDestinoId = Number(valores.sedeDestinoId);
                    payloadDia.estadoAprobacion = estadoAprobacionActual;
                } else if (state === 'permiso') {
                    if (!valores.motivo?.trim()) throw new Error('Indica el motivo del permiso.');
                    payloadDia.estadoAprobacion = estadoAprobacionActual;
                } else if (state === 'vacaciones') {
                    if (!valores.fechaInicio || !valores.fechaFin) throw new Error('Indica la fecha inicio y fin de vacaciones.');
                    if (valores.fechaFin < valores.fechaInicio) throw new Error('La fecha fin no puede ser menor a la fecha inicio.');
                    payloadDia.fechaInicio = valores.fechaInicio;
                    payloadDia.fechaFin = valores.fechaFin;
                    payloadDia.fecha = valores.fechaInicio;
                    payloadDia.estadoAprobacion = estadoAprobacionActual;
                }

                await confirmarGuardadoAgenda();
                const response = await fetch('/api/horarios/agenda-dia', {
                    method: 'PUT',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({
                        revision: agendaRevision,
                        dia: payloadDia,
                        motivoDesbloqueo: real ? valores.motivo : '',
                    }),
                });
                const data = await response.json();
                if (!response.ok) throw new Error(data.message || 'No se guardó el día. Recarga para revisar los cambios.');
                agendaRevision = data.revision;
                await sincronizarAgendaConServidor();
                renderizarTodo();
            }
        });
    } catch (error) { mostrarErrorHorarios(error.message); }
}

async function abrirListaDiaPlanificado(fecha) {
    const trabajadores = obtenerTrabajadoresAgendaDelDia(fecha);
    const seleccion = await abrirDialogoHorarios({ titulo: 'Planificar día', texto: `Fecha: ${fecha}. Elige el trabajador para abrir su único editor.`, campos: [{ nombre: 'trabajador', label: 'Trabajador', tipo: 'select', obligatorio: true, opciones: [['', 'Seleccionar trabajador'], ...trabajadores.map(({ trabajador }) => [String(trabajador.id), nombreCompleto(trabajador)])] }] });
    if (seleccion) abrirDiaPlanificado(seleccion.trabajador, fecha);
}

async function abrirFechasEspeciales() {
    if (typeof window.abrirFechasEspecialesModal === 'function') {
        return window.abrirFechasEspecialesModal();
    }
}

function inicializarAgendaMatriz() {
    document.querySelector('#btnFortnightView')?.addEventListener('click', () => cambiarModoCalendario('quincena'));
    const especiales = document.querySelector('#btnSpecialDates');
    if (especiales) {
        const puedeVer = agendaEsAdminGeneral() || window.AGENDA_SCOPE?.role === 'rrhh';
        especiales.hidden = !puedeVer;
        especiales.onclick = abrirFechasEspeciales;
    }
    // La vista mensual se conserva como navegación; semanal y quincenal comparten matriz.
    cambiarModoCalendario('semana');
}
