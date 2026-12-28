// Comprobaciones de auditoría: ejecutan el JS original en memoria, sin red ni BD.
// No son pruebas de aceptación: documentan el comportamiento actual, incluidos fallos.
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const assert = require('node:assert/strict');
const root = path.resolve(__dirname, '..');
const memoria = new Map();
const timers = new Map();
const requests = [];
let timerId = 0;
const contexto = vm.createContext({
  console, window: { AGENDA_SCOPE: { role: 'admin_general', sedeId: 1, turnoId: 1 } },
  localStorage: { getItem: key => memoria.get(key) || null, setItem: (key, value) => memoria.set(key, value) },
  document: { addEventListener() {}, querySelector() { return null; } },
  setTimeout: fn => { timers.set(++timerId, fn); return timerId; },
  clearTimeout: id => timers.delete(id),
  fetch: async (url, options) => { requests.push({ url, body: options?.body }); return { ok: true }; }
});
for (const file of ['storage', 'trabajadores', 'permisos', 'asistencia', 'horarios', 'calendario', 'app']) {
  vm.runInContext(fs.readFileSync(path.join(root, 'templates/horarios/js', file + '.js'), 'utf8'), contexto, { filename: file + '.js' });
}
const run = code => vm.runInContext(code, contexto);
run('renderizarDashboard = () => {};');
const base = () => {
  timers.clear(); requests.length = 0;
  run(`window.AGENDA_SCOPE = {role: 'admin_general', sedeId: 1, turnoId: 1};
    guardarDatos(normalizarDatos({
      sedes: [{id:1,nombre:'Origen',estado:'activo'},{id:2,nombre:'Destino',estado:'activo'}],
      turnos: [{id:1,nombre:'Mañana',horaInicio:'12:00',horaFin:'17:30',estado:'activo',toleranciaMinutos:10},
               {id:2,nombre:'Noche',horaInicio:'18:30',horaFin:'00:30',estado:'activo',toleranciaMinutos:10}],
      trabajadores: [{id:1,nombre:'Persona',apellido:'Prueba',dni:'00000001',sedeId:1,turnoId:1,diaDescanso:0,estado:'activo',cargos:[]}]
    }));`);
};
let total = 0;
const check = (label, actual, expected) => { assert.deepEqual(JSON.parse(JSON.stringify(actual)), expected); total++; console.log(`OK ${total}: ${label} => ${JSON.stringify(actual)}`); };
(async () => {
  base();
  run(`registrarEstadoDia({trabajadorId:1,fecha:'2026-12-28',estado:'falta',sedeId:1,turnoId:1});
       registrarHistorialCambio({trabajadorId:1,fecha:'2026-12-28'});`);
  for (const callback of [...timers.values()]) await callback();
  check('Dos cambios consecutivos envían solo historial', requests.filter(r => r.url.endsWith('/datos')).map(r => Object.keys(JSON.parse(r.body).patch)), [['historial']]);
  check('La excepción permanece únicamente en la copia local', run('obtenerExcepciones().length'), 1);
  base();
  run(`registrarPermiso({trabajadorId:1,fechaInicio:'2026-12-28',fechaFin:'2026-12-30',tipo:'Vacaciones'});
       registrarEstadoDia({trabajadorId:1,fecha:'2026-12-28',estado:'trabaja',sedeId:1,turnoId:1});`);
  check('Trabajo manual no elimina vacaciones preexistentes', run(`obtenerHorarioReal(1,'2026-12-28').estado`), 'vacaciones');
  run(`registrarApoyo({trabajadorId:1,fecha:'2026-12-28',sedeId:2,turnoId:2});`);
  check('Apoyo no confirmado reemplaza vacaciones', run(`(()=>{const h=obtenerHorarioReal(1,'2026-12-28');return [h.estado,h.tipo,h.apoyoConfirmado]})()`), ['trabaja', 'apoyo', false]);
  base();
  run(`registrarPermiso({trabajadorId:999,fechaInicio:'2026-12-30',fechaFin:'2026-12-28',tipo:'Vacaciones'});`);
  check('Acepta permiso invertido para trabajador inexistente', run('obtenerPermisos().length'), 1);
  base();
  run(`registrarAsistencia({trabajadorId:1,fecha:'2026-12-28',turnoId:1,horaProgramadaEntrada:'12:00',horaProgramadaSalida:'17:30',horaSalida:'17:30'});`);
  check('Registrar asistencia permite salida sin entrada', run(`obtenerAsistencias().map(a=>[a.horaEntrada || null,a.horaSalida,a.clasificacion.estado])`), [[null,'17:30','a_tiempo']]);
  check('Parser acepta hora fuera de rango', run(`minutosDesdeMedianoche('99:99')`), 6039);
  check('Función auxiliar de extras interpreta salida anticipada como 23 horas', run(`calcularHorasExtras('17:30','16:30')`), 1380);
  base();
  check('Día pasado sin marcación muestra horas y Temprano', run(`(()=>{const d=obtenerDetalleAgendaDiaria(1,'2020-01-06');return [d.entrada,d.salida,d.puntalidad.texto]})()`), ['12:00','17:30','Temprano']);
  check('Mañana no incrementa contador llamado día', run(`contarTrabajadoresDelDia('2026-12-28').dia`), 0);
  run(`registrarApoyo({trabajadorId:1,fecha:'2026-12-28',sedeId:2,turnoId:2});
       window.AGENDA_SCOPE={role:'admin_sala',sedeId:2,turnoId:2};`);
  check('Filtro local excluye trabajador que llega como apoyo', run('obtenerTrabajadores().length'), 0);
  base();
  run(`cambiarTurnoDia({trabajadorId:1,fecha:'2026-12-28',sedeId:1,turnoId:2});
       cambiarTurnoDia({trabajadorId:1,fecha:'2026-12-28',sedeId:2,turnoId:1});`);
  check('Repetir cambio de turno mantiene la primera excepción', run(`(()=>{const h=obtenerHorarioReal(1,'2026-12-28');return [h.sedeId,h.turnoId]})()`), [1,2]);
  run(`actualizarColeccion('historial',[{id:1,tipo:'cambio_permanente',trabajadorId:1,fecha:'2026-12-01',datoNuevo:{sedeId:2,turnoId:1}}]);`);
  check('Cambio permanente sobrescribe cambio temporal posterior', run(`(()=>{const h=obtenerHorarioReal(1,'2026-12-28');return [h.sedeId,h.turnoId,h.tipo]})()`), [2,1,'cambio_turno']);
  check('Etiqueta individual de cambio_turno cae a Trabajo', run(`obtenerEtiquetaEstadoAgenda('cambio_turno')`), 'Trabajo');
  check('Navegación mensual desde enero 31 salta febrero', run(`(()=>{const d=new Date(2026,0,31);d.setMonth(d.getMonth()+1);return formatearFechaISO(d)})()`), '2026-03-03');
  base();
  run(`registrarDoblete({trabajadorId:1,fecha:'2026-12-27',sedeId:1,turnoExtraId:2});`);
  check('Doblete en descanso conserva descanso pero pinta doblete', run(`(()=>{const h=obtenerHorarioReal(1,'2026-12-27');return [h.estado,obtenerEstadoVisualAgenda(h)]})()`), ['descanso','doblete']);
  console.log(`TOTAL: ${total} comprobaciones reproducidas. Sin llamadas de red ni escrituras en la BD.`);
})().catch(error => { console.error(error); process.exitCode = 1; });
