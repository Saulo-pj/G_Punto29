const assert = require('node:assert/strict');
const fs = require('node:fs');
const { JSDOM } = require('../.codex-test-deps/node/node_modules/jsdom');
const html = fs.readFileSync('templates/horarios/agenda.html', 'utf8');
const dom = new JSDOM(html, { runScripts: 'outside-only', url: 'http://localhost/horarios' });
const w = dom.window, doc = w.document;
w.Headers = Headers;
// Initialization is exercised separately; these checks target real form handlers.
const listen = doc.addEventListener.bind(doc);
doc.addEventListener = (type, ...args) => { if (type !== 'DOMContentLoaded') listen(type, ...args); };
w.HTMLDialogElement.prototype.showModal = function () { this.open = true; };
w.HTMLDialogElement.prototype.close = function () { this.open = false; };
for (const file of ['trabajadores', 'dialogos', 'asistencia', 'app']) w.eval(fs.readFileSync(`templates/horarios/js/${file}.js`, 'utf8'));
const data = {
    areas: [{ id: 1, nombre: 'Cocina', estado: 'activo' }, { id: 2, nombre: 'Salón', estado: 'activo' }],
    subareas: [{ id: 11, nombre: 'Cocina caliente', areaId: 1, estado: 'activo' }, { id: 22, nombre: 'Barra', areaId: 2, estado: 'activo' }],
    cargos: [{ id: 31, nombre: 'Cocinero', areaId: 1, subareaId: 11, estado: 'activo' }, { id: 32, nombre: 'Bartender', areaId: 2, subareaId: 22, estado: 'activo' }],
    asignacionesCatalogo: [{ id: 1, sedeId: 1, turnoId: 'AM', areaIds: [2], subareaIds: [22] }]
};
const sedes = [{ id: 1, nombre: 'Sede 1', estado: 'activo' }, { id: 2, nombre: 'Sede 2', estado: 'activo' }];
const turnos = [{ id: 1, id_global: 'AM', nombre: 'Mañana', estado: 'activo', toleranciaMinutos: 10 }];
const trabajador = { id: 1, nombre: 'Ana', apellido: 'Prueba', sedeId: 1, turnoId: 1, areaId: 1, subareaId: 11, cargos: [31], otrosCargos: [32] };
Object.assign(w, {
    obtenerColeccion: name => data[name] || [], obtenerSedes: () => sedes, obtenerTurnos: () => turnos,
    obtenerSede: id => sedes.find(s => s.id === Number(id)), obtenerTurno: () => turnos[0],
    obtenerTrabajador: () => trabajador, obtenerTrabajadores: () => [trabajador],
    obtenerHorarioReal: () => ({ estado: 'trabaja', horaInicio: '08:00', horaFin: '17:00', sedeId: 1, turnoId: 1 }),
    nombreCompleto: t => `${t.nombre} ${t.apellido}`, agendaEsAdminGeneral: () => true,
    generarId: () => 2, actualizarColeccion: (name, value) => { data[name] = value; },
    confirmarGuardadoAgenda: async () => {}, renderizarTodo: () => {}, renderizarAsistencia: () => {},
    mostrarNotificacionHorarios: () => {}, formatearFechaISO: () => '2026-12-27'
});
const change = (id, value) => { const el = doc.getElementById(id); el.value = value; el.dispatchEvent(new w.Event('change', { bubbles: true })); };
const tick = () => new Promise(resolve => setImmediate(resolve));
const submit = () => doc.querySelector('.horarios-dialog form').dispatchEvent(new w.Event('submit', { bubbles: true, cancelable: true }));

(async () => {
    assert.ok(doc.getElementById('btnFortnightView'), 'Botón Quincenal disponible');
    assert.equal(doc.querySelector('#incidentType option[value="absence"]'), null, 'Falta no se programa como incidencia');
    const matrixCss = fs.readFileSync('templates/horarios/css/agenda-matriz.css', 'utf8');
    assert.match(matrixCss, /\.plan-trabaja/);
    assert.match(matrixCss, /\.plan-descanso/);
    assert.match(matrixCss, /\.plan-permiso/);
    assert.match(matrixCss, /\.plan-vacaciones/);
    assert.match(matrixCss, /\.plan-doblete/);
    assert.match(matrixCss, /\.plan-apoyo/);
    assert.match(matrixCss, /border-collapse:\s*collapse/);
    assert.match(matrixCss, /#f4eee1/i);
    assert.match(matrixCss, /#e5c77f/i);
    assert.match(matrixCss, /#333333/i);
    assert.match(matrixCss, /\.matrix-today/);
    assert.match(matrixCss, /\.matrix-day-past/);
    assert.ok(doc.querySelector('.calendar-legend .legend-shift-day .fa-sun'));
    assert.ok(doc.querySelector('.calendar-legend .legend-shift-night .fa-moon'));
    assert.ok(doc.querySelector('.calendar-legend .legend-shift-custom .fa-clock'));
    assert.ok(doc.querySelector('.calendar-legend .legend-vacation'));
    assert.ok(doc.querySelector('.calendar-legend .legend-double'));
    assert.ok(doc.querySelector('.calendar-legend .legend-support'));
    w.cargarOpcionesTrabajador(trabajador);
    assert.deepEqual(['workerLocation', 'workerShift', 'workerArea', 'workerSubarea', 'workerPosition'].map(id => doc.getElementById(id).value), ['1', '1', '1', '11', '31']);
    assert.equal(doc.querySelector('#workerOtherPositions input[value="31"]'), null);
    assert.equal(doc.querySelector('#workerOtherPositions input[value="32"]').checked, true);
    assert.equal(doc.querySelector('#workerPositionLink').hidden, false);
    assert.equal(doc.querySelector('#workerArea option:nth-child(2)').value, '2', 'Prioriza áreas habilitadas');
    change('workerArea', '2');
    assert.equal(doc.querySelector('#workerSubarea option[value="11"]'), null);
    assert.equal(doc.querySelector('#workerPosition').value, '');
    change('workerSubarea', '22');
    assert.equal(doc.querySelector('#workerPosition').value, '32');
    assert.equal(doc.querySelector('#workerOtherPositions input[value="32"]'), null);
    change('workerLocation', '2');
    assert.equal(doc.querySelector('#workerArea').options.length, 3, 'Cambiar a sede sin configuración no deja filtros obsoletos');
    w.cargarOpcionesTrabajador(); w.cargarOpcionesTrabajador(trabajador);
    assert.equal(doc.querySelector('#workerPosition').value, '31', 'Reabrir no acumula handlers ni pierde cargo');
    assert.equal(doc.querySelectorAll('#workerArea').length, 1);
    assert.ok(doc.querySelector('#workerArea').closest('.worker-assignment-cascade'));

    w.renderizarCatalogoCargosAreas();
    w.eval(fs.readFileSync('static/js/horarios-asignaciones.js', 'utf8'));
    w.fetch = async () => ({ok: true, json: async () => ({revision: 'test', datos: data})});
    await w.abrirAsignacionesHorarios();
    const assignment = doc.querySelector('#assignmentCatalogForm');
    assert.equal(assignment.querySelector('.assignment-scroll-body .assignment-footer'), null);
    assert.ok(assignment.querySelector(':scope > .assignment-footer'));
    assert.equal(assignment.querySelector('[data-parent-area="1"]').hidden, true);
    assert.equal(assignment.querySelector('[data-parent-area="2"]').hidden, false);
    const area2 = assignment.querySelector('[name=areaIds][value="2"]');
    area2.checked = false; area2.dispatchEvent(new w.Event('change', { bubbles: true }));
    assert.equal(assignment.querySelector('[name=subareaIds][value="22"]').checked, false);
    assert.equal(assignment.querySelector('[data-position-count]').textContent, '0 seleccionados');
    assert.ok(assignment.querySelector('[data-position-priority="22"]'));
    assert.ok(assignment.querySelector('[data-position-normal="22"]'));
    assert.ok(assignment.querySelector('[data-position-rush="22"]'));

    doc.querySelector('#assignmentCatalogModal').remove();
    let saves = 0;
    let promise = w.abrirMarcacionHorarios({ trabajador, fecha: '2026-12-27', tipo: 'entrada', sedeId: 1, guardar: () => saves++ });
    assert.equal(doc.querySelector('.horarios-dialog input[type=time]').value, '08:00');
    assert.ok(doc.querySelector('.horarios-dialog').textContent.includes('Ana Prueba'));
    const time = doc.querySelector('[name=hora]'); time.value = '08:30'; time.dispatchEvent(new w.Event('input'));
    assert.equal(doc.querySelector('.horarios-tolerance-badge').hidden, false);
    doc.querySelector('[data-cancel]').click();
    assert.equal(await promise, null); assert.equal(saves, 0);
    for (const tipo of ['entrada', 'refrigerio_salida', 'refrigerio_retorno', 'salida']) {
        promise = w.abrirMarcacionHorarios({ trabajador, fecha: '2026-12-27', tipo, sedeId: 1, guardar: () => saves++ });
        assert.ok(doc.querySelector('input[type=time]').value);
        doc.querySelector('[name=motivo]').value = 'Nota de prueba';
        submit(); assert.equal((await promise).motivo, 'Nota de prueba');
    }
    assert.equal(saves, 4);
    promise = w.abrirMarcacionHorarios({ trabajador, fecha: '2026-12-27', sedeId: 1,
        marcas: [{ id_marcacion: 7, tipo: 'salida', timestamp: '2026-12-27T17:00:00' }],
        guardar: async () => { throw new Error('Error de servidor'); } });
    submit(); await tick();
    assert.equal(doc.querySelector('.horarios-dialog-error').hidden, false, 'Motivo obligatorio');
    doc.querySelector('[name=motivo]').value = 'Corregir hora';
    doc.querySelector('[name=hora]').value = '17:15';
    doc.querySelector('[name=hora]').dispatchEvent(new w.Event('input'));
    assert.match(doc.querySelector('.horarios-value-comparison').textContent, /17:00:00.*17:15/);
    submit(); await tick();
    assert.equal(doc.querySelector('.horarios-dialog-error').textContent, 'Error de servidor');
    assert.equal(doc.querySelector('[name=hora]').value, '17:15', 'Error conserva los datos');
    doc.querySelector('[data-cancel]').click(); await promise;

    const calls = [];
    doc.querySelector('#attendanceDate').value = '2026-12-27';
    w.fetch = async (url, options) => {
        calls.push({ url, options });
        return { ok: true, headers: { get: () => 'application/json' }, json: async () => options ? { ok: true } : { asistencia: [{ id_ficha: 1, tipos: [{ id_marcacion: 9, tipo: 'refrigerio_retorno', timestamp: '2026-12-27T13:00:00' }] }] } };
    };
    promise = w.proponerCorreccionDesdeInterfaz(1); await tick();
    doc.querySelector('[name=hora]').value = '13:05'; doc.querySelector('[name=motivo]').value = 'Hora verificada';
    submit(); await promise;
    const payload = JSON.parse(calls.at(-1).options.body);
    assert.equal(payload.id_marcacion, 9);
    assert.equal(payload.valor_propuesto.tipo, 'refrigerio_retorno');
    assert.equal(payload.valor_propuesto.marca_timestamp, '2026-12-27T13:05:00');
    assert.ok(calls[0].url.includes('fecha=2026-12-27'));

    // Parte 1: Asistencia orden de columnas, badges de turno, botones en una fila y acciones >=32px
    const attHeaders = [...doc.querySelectorAll('#attendanceDataTable thead th')].map(th => th.textContent.trim());
    assert.deepEqual(attHeaders, ['Puesto', 'Trabajador', 'Turno', 'Prog.', 'Entrada real', 'Salida ref.', 'Regreso ref.', 'Salida real', 'Cálculo', 'Estado', 'Acciones']);
    const exportButton = doc.querySelector('.attendance-filter-bar #exportAttendance');
    assert.ok(exportButton.querySelector('.fa-file-excel'));
    assert.match(exportButton.textContent, /Exportar Excel/);
    assert.doesNotMatch(exportButton.textContent, /CSV/);
    const reportesJs = fs.readFileSync('templates/horarios/js/reportes.js', 'utf8');
    assert.match(reportesJs, /\/api\/asistencia\/exportar/);
    assert.match(reportesJs, /exportarAsistenciaExcel/);
    const appJs = fs.readFileSync('templates/horarios/js/app.js', 'utf8');
    for (const label of ['Entrada', 'Refrigerio', 'Salida', 'Editar']) assert.match(appJs, new RegExp(`<span>${label}</span>`));
    for (const cls of ['att-badge-presente', 'att-badge-pendiente', 'att-badge-tardanza', 'att-badge-apoyo']) assert.match(appJs, new RegExp(cls));
    assert.match(appJs, /attendance-kpi-icon/);
    assert.ok(doc.querySelector('.attendance-filter-bar #attendanceDate'));
    assert.ok(doc.querySelector('.attendance-filter-bar #attendanceSedeFilter'));
    assert.ok(doc.querySelector('.attendance-filter-bar #attendanceTurnoFilter'));
    assert.ok(doc.querySelector('.attendance-filter-bar #exportAttendance'));
    assert.ok(doc.querySelector('.attendance-filter-bar #btnConfirmAttendance'));
    assert.match(w.renderizarBadgeTurno('Día'), /shift-day.*fa-sun/);
    assert.match(w.renderizarBadgeTurno('Mañana'), /shift-day.*fa-sun/);
    assert.match(w.renderizarBadgeTurno('Noche'), /shift-night.*fa-moon/);
    assert.match(w.renderizarBadgeTurno('Intermedio'), /shift-custom.*fa-clock/);
    const dialogosCss = fs.readFileSync('templates/horarios/css/dialogos.css', 'utf8');
    assert.match(dialogosCss, /min-width:\s*32px/);
    assert.match(dialogosCss, /min-height:\s*32px/);
    assert.match(dialogosCss, /\.attendance-data-table thead th[\s\S]*?background:\s*#333333/i);
    assert.match(dialogosCss, /border-bottom:\s*2px solid #E5C77F/i);
    assert.match(dialogosCss, /border-top-left-radius:\s*10px/);
    assert.match(dialogosCss, /#FAF7F0/i);
    assert.match(dialogosCss, /#ECE5D8/i);
    assert.match(dialogosCss, /\.att-badge-apoyo[^}]*#ccfbf1/i);
    for (const color of ['#333333', '#16a34a', '#d97706', '#ea580c', '#dc2626', '#2563eb']) assert.ok(dialogosCss.includes(color), color);

    // Parte 2: Trabajadores botones limpios, filtros en una fila, Subárea dinámica y Descanso sin undefined
    for (const id of ['btnAddWorker', 'btnWorkerTemplate', 'btnImportWorkers', 'btnExportWorkers']) {
        const btn = doc.getElementById(id);
        assert.ok(btn, `Falta botón ${id}`);
        assert.equal(btn.classList.contains('p29-download-button'), false);
        assert.equal(btn.classList.contains('p29-upload-picker'), false);
    }
    for (const id of ['workerSearch', 'workerFilterSede', 'workerFilterTurno', 'workerFilterArea', 'workerFilterSubarea', 'workerFilterStatus']) {
        assert.ok(doc.querySelector(`.workers-filter-bar #${id}`), `Falta filtro ${id}`);
    }
    assert.equal(w.formatearDescansoTrabajador(undefined).texto, 'Sin asignar');
    assert.equal(w.formatearDescansoTrabajador(null).texto, 'Sin asignar');
    assert.equal(w.formatearDescansoTrabajador('undefined').texto, 'Sin asignar');
    assert.equal(w.formatearDescansoTrabajador(1).texto, 'Lunes');
    w.renderizarCalendario = () => {};
    w.inicializarFiltros();
    change('workerFilterArea', '2');
    assert.equal(doc.querySelector('#workerFilterSubarea option[value="11"]'), null, 'Subárea debe filtrarse por Área');
    assert.ok(doc.querySelector('#workerFilterSubarea option[value="22"]'));
    w.renderizarTrabajadores();
    assert.doesNotMatch(doc.querySelector('#workersTableBody').textContent, /undefined/i);

    // Modal resumen de importación
    const summaryPromise = w.abrirResumenImportacionHorarios({ creados: 2, actualizados: 3, errores: [{ fila: 4, columna: 'DNI', dni: '', nombre: 'Sin DNI', motivo: 'DNI vacío' }] });
    const summaryDialog = doc.querySelector('.import-summary-dialog');
    assert.ok(summaryDialog);
    assert.match(summaryDialog.textContent, /Creados/);
    assert.match(summaryDialog.textContent, /Actualizados/);
    assert.match(summaryDialog.textContent, /Columna/);
    assert.match(summaryDialog.textContent, /DNI vacío/);
    summaryDialog.querySelector('[data-close]').click();
    await summaryPromise;

    // Pulido Agenda: contraste thead, flex column en celdas, filtro Turno (Todos/Día/Noche), sin caption y #calendarMonth
    assert.match(matrixCss, /\.agenda-matrix thead th[\s\S]*?color:\s*#f4eee1\s*!important/);
    assert.match(matrixCss, /\.agenda-matrix thead th\.matrix-today[\s\S]*?background:\s*#e5c77f\s*!important[\s\S]*?color:\s*#333333\s*!important/);
    assert.match(matrixCss, /\.plan-cell\s*\{[\s\S]*?flex-direction:\s*column/);
    assert.match(matrixCss, /\[data-agenda-turno="day"\][\s\S]*?#e5c77f/i);
    assert.match(matrixCss, /\[data-agenda-turno="night"\][\s\S]*?#1e40af/i);
    assert.ok(doc.querySelector('.shift-switch-button[data-agenda-turno="all"]'), 'Botón Todos disponible');
    assert.ok(doc.querySelector('.shift-switch-button[data-agenda-turno="day"] .fa-sun'), 'Icono sol en turno Día');
    assert.ok(doc.querySelector('.shift-switch-button[data-agenda-turno="night"] .fa-moon'), 'Icono luna en turno Noche');
    const matrizJs = fs.readFileSync('templates/horarios/js/agenda-matriz.js', 'utf8');
    assert.doesNotMatch(matrizJs, /<caption/, 'Caption innecesario eliminado');
    assert.match(matrizJs, /#calendarMonth/, 'Actualiza #calendarMonth al paginar');
    assert.match(matrizJs, /mostrarBadgeTurno\s*=\s*!turnoId/, 'Badge de turno condicional al filtro');

    // Cascada sigue funcionando tras renombrar un cargo (y conserva cargo asignado si se desactiva)
    data.cargos[0].nombre = 'Maestro Cocinero';
    data.cargos[0].estado = 'inactivo';
    w.cargarOpcionesTrabajador(trabajador);
    assert.equal(doc.getElementById('workerPosition').value, '31', 'Cargo asignado sigue seleccionado tras renombrar/desactivar');
    assert.match(doc.querySelector('#workerPosition option[value="31"]').textContent, /Maestro Cocinero/);
    data.cargos[0].nombre = 'Cocinero';
    data.cargos[0].estado = 'activo';

    // Modal compartido sin alert/prompt/confirm nativos
    const sharedModalJs = fs.readFileSync('static/js/role-cargo-modal.js', 'utf8');
    assert.doesNotMatch(sharedModalJs, /\b(?:prompt|alert|confirm)\s*\(/, 'role-cargo-modal.js');
    assert.ok(fs.readFileSync('templates/admin/permisos.html', 'utf8').includes('role-cargo-modal.js'));
    assert.ok(html.includes('role-cargo-modal.js'));

    // Modal Configurar día compacto con 6 iconos, flujo 1->2->3 y Dobleteo automático
    assert.match(matrizJs, /fa-briefcase/);
    assert.match(matrizJs, /fa-mug-hot/);
    assert.match(matrizJs, /fa-file-signature/);
    assert.match(matrizJs, /fa-umbrella-beach/);
    assert.match(matrizJs, /fa-layer-group/);
    assert.match(matrizJs, /fa-people-carry-box/);
    assert.match(matrizJs, /1\. En proceso/);
    assert.match(matrizJs, /2\. Visto/);
    assert.match(matrizJs, /obtenerTurnoOpuesto/);
    assert.match(matrizJs, /plan-dual-shifts/);
    assert.match(matrixCss, /\.plan-approval-stepper/);
    assert.match(matrixCss, /\.plan-double-banner/);

    // Botón Fechas especiales con estrella y calendario interactivo mensual/anual
    assert.ok(doc.querySelector('#btnSpecialDates .fa-star'), 'Botón Fechas especiales debe tener icono de estrella');
    const sdJs = fs.readFileSync('templates/horarios/js/fechas-especiales.js', 'utf8');
    const sdCss = fs.readFileSync('templates/horarios/css/fechas-especiales.css', 'utf8');
    assert.match(sdJs, /data-sd-view="mensual"/);
    assert.match(sdJs, /data-sd-view="anual"/);
    assert.match(sdJs, /Todas las sedes/);
    assert.match(sdJs, /\/api\/horarios\/fechas-especiales/);
    assert.match(sdCss, /\.p29-sd-year-grid/);
    assert.match(sdCss, /#e5c77f/i);
    assert.match(sdCss, /#f4eee1/i);

    for (const file of fs.readdirSync('templates/horarios/js').filter(f => f.endsWith('.js'))) {
        assert.doesNotMatch(fs.readFileSync(`templates/horarios/js/${file}`, 'utf8'), /\b(?:prompt|alert|confirm)\s*\(/, file);
    }
    console.log('Horarios UI: cascada, precarga, cargos únicos, asignaciones, 4 marcaciones, cancelación, validación, errores y corrección por fecha/tipo: OK');
    dom.window.close();
})().catch(error => { console.error(error); dom.window.close(); process.exitCode = 1; });
