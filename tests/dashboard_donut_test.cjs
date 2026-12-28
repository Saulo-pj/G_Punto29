const assert = require('node:assert/strict');
const fs = require('node:fs');
const { JSDOM } = require('../.codex-test-deps/node/node_modules/jsdom');

const root = require('node:path').resolve(__dirname, '..');
const html = fs.readFileSync(root + '/templates/horarios/agenda.html', 'utf8');
const dom = new JSDOM(html, { runScripts: 'outside-only', url: 'http://localhost/horarios' });
const w = dom.window, doc = w.document;
const listen = doc.addEventListener.bind(doc);
doc.addEventListener = (type, ...args) => { if (type !== 'DOMContentLoaded') listen(type, ...args); };
for (const file of ['trabajadores', 'dialogos', 'asistencia', 'app']) {
    w.eval(fs.readFileSync(`${root}/templates/horarios/js/${file}.js`, 'utf8'));
}

const turnos = [
    { id: 1, nombre: 'Mañana', horaInicio: '08:00', horaFin: '17:00', estado: 'activo' },
    { id: 2, nombre: 'Noche', horaInicio: '18:00', horaFin: '02:00', estado: 'activo' }
];
const sedes = [{ id: 1, nombre: 'Sede 1', estado: 'activo' }];
const workers = Array.from({ length: 7 }, (_, index) => ({
    id: index + 1, nombre: `Trabajador${index + 1}`, apellido: 'Prueba', dni: `0000000${index + 1}`,
    sedeId: 1, turnoId: index < 5 ? (index < 3 ? 1 : 2) : 1, estado: 'activo', cargos: [], areaId: 1, subareaId: 1
}));
const horarios = workers.map((worker, index) => {
    if (index < 3) return { estado: 'trabaja', horaInicio: '08:00', horaFin: '17:00', turnoId: 1, sedeId: 1 };
    if (index < 5) return { estado: 'trabaja', horaInicio: '18:00', horaFin: '02:00', turnoId: 2, sedeId: 1 };
    return { estado: 'descanso', turnoId: 1, sedeId: 1 };
});
const items = workers.map((worker, index) => ({ trabajador: worker, horario: horarios[index] }));

Object.assign(w, {
    NOMBRES_DIAS: ['Domingo', 'Lunes', 'Martes', 'Miércoles', 'Jueves', 'Viernes', 'Sábado'],
    NOMBRES_MESES: ['Enero', 'Febrero', 'Marzo', 'Abril', 'Mayo', 'Junio', 'Julio', 'Agosto', 'Setiembre', 'Octubre', 'Noviembre', 'Diciembre'],
    AGENDA_SCOPE: { role: 'admin_general', sedeId: 1, turnoId: 1 },
    obtenerTrabajadores: () => workers,
    obtenerTrabajadoresDelDia: () => items,
    obtenerSedes: () => sedes,
    obtenerSede: id => sedes.find(sede => Number(sede.id) === Number(id)),
    obtenerTurnos: () => turnos,
    obtenerTurno: id => turnos.find(turno => Number(turno.id) === Number(id)),
    obtenerColeccion: () => [],
    obtenerAsistencias: () => [],
    formatearFechaISO: fecha => `${fecha.getFullYear()}-${String(fecha.getMonth() + 1).padStart(2, '0')}-${String(fecha.getDate()).padStart(2, '0')}`,
    obtenerAlertasPlanificacion: () => [],
    contarTrabajadoresDelDia: () => ({ dobletes: 0 }),
    dashboardHoyISO: () => '2026-12-28',
    dashboardHoraActualMinutos: () => 600,
    mostrarNotificacionHorarios: () => {}
});

w.pintarDashboard();

const wrap = doc.querySelector('#dashAttendanceDonut');
const groups = [...doc.querySelectorAll('#dashDonutSegments .dash-donut-segment-group')];
const circles = [...doc.querySelectorAll('#dashDonutSegments .dash-donut-segment')];
const counts = [...doc.querySelectorAll('#dashDonutSegments .dash-donut-segment-count')];
const rows = [...doc.querySelectorAll('#dashAttendanceStates .dash-state-row')];

assert.equal(groups.length, 3, '3 arcos para 3 estados con valor');
assert.deepEqual(circles.map(c => c.getAttribute('stroke')), ['#16A34A', '#D97706', '#64748B']);
assert.deepEqual(counts.map(t => t.textContent.trim()), ['3', '2', '2']);
assert.deepEqual(counts.map(t => t.getAttribute('fill')), ['#FFFFFF', '#FFFFFF', '#FFFFFF']);
assert.deepEqual(rows.map(row => row.querySelector('.dash-state-count strong').textContent), ['3', '2', '2', '0', '0']);
assert.equal(rows.length, 5);
assert.equal(doc.querySelector('#dashAttendancePct').textContent, '71%');
assert.equal(doc.querySelector('#dashAttendanceDetail').textContent, '5 de 7');
assert.equal(groups[0].getAttribute('data-tooltip'), 'Trabajando: 3 trabajadores (43%)');
assert.equal(groups[1].getAttribute('data-tooltip'), 'Por ingresar · Turno Noche: 2 trabajadores (29%)');
assert.equal(groups[2].getAttribute('data-tooltip'), 'En descanso: 2 trabajadores (29%)');
assert.equal(rows[0].querySelector('.dash-state-dot').style.background, 'rgb(22, 163, 74)');
assert.equal(rows[1].querySelector('.dash-state-dot').style.background, 'rgb(217, 119, 6)');
assert.equal(rows[2].querySelector('.dash-state-dot').style.background, 'rgb(100, 116, 139)');
assert.equal(rows[3].querySelector('.dash-state-dot').style.background, 'rgb(154, 161, 167)');
assert.equal(rows[4].querySelector('.dash-state-dot').style.background, 'rgb(124, 58, 237)');

// La suma de arcos coincide con la circunferencia (proporciones exactas).
const circumference = 2 * Math.PI * 50;
const arcs = circles.map(c => parseFloat(c.getAttribute('stroke-dasharray').split(' ')[0]));
assert.ok(Math.abs(arcs.reduce((a, b) => a + b, 0) - circumference) < 0.05);
assert.ok(Math.abs(arcs[0] - circumference * 3 / 7) < 0.05);

// Hover en la leyenda resalta su arco y muestra tooltip.
rows[1].dispatchEvent(new w.MouseEvent('mouseenter', { clientX: 120, clientY: 220, bubbles: false }));
assert.ok(groups[1].classList.contains('is-active'));
assert.equal(groups[0].classList.contains('is-active'), false);
assert.ok(doc.querySelector('#dashAttendanceStates').classList.contains('has-active'));
assert.ok(doc.querySelector('#dashDonutSegments').classList.contains('has-active'));
const tooltip = doc.querySelector('#dashDonutTooltip');
assert.ok(tooltip.classList.contains('is-visible'));
assert.equal(tooltip.textContent, 'Por ingresar · Turno Noche: 2 trabajadores (29%)');
rows[1].dispatchEvent(new w.MouseEvent('mouseleave', { bubbles: false }));
assert.equal(tooltip.classList.contains('is-visible'), false);
assert.equal(groups[1].classList.contains('is-active'), false);

// Hover en el arco resalta su fila de leyenda.
groups[0].dispatchEvent(new w.MouseEvent('mouseenter', { clientX: 300, clientY: 300, bubbles: false }));
assert.ok(rows[0].classList.contains('is-active'));
assert.equal(tooltip.textContent, 'Trabajando: 3 trabajadores (43%)');
groups[0].dispatchEvent(new w.MouseEvent('mouseleave', { bubbles: false }));
assert.equal(rows[0].classList.contains('is-active'), false);

// El aria-label del donut conserva el resumen central.
assert.equal(wrap.getAttribute('aria-label'), '71% de asistencia hoy (5 de 7)');

console.log('Donut: 3/2/2, colores, 71% (5 de 7), tooltips y hover cruzado OK');
