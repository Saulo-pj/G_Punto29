// Comprobaciones de auditoría: ejecutan el JS original en memoria, sin red ni BD.
// Regresiones: expectativas corregidas; la auditoria original permanece intacta.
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
  crypto: require('node:crypto').webcrypto, console, window: { AGENDA_SCOPE: { role: 'admin_general', sedeId: 1, turnoId: 1 } },
  localStorage: { getItem: key => memoria.get(key) || null, setItem: (key, value) => memoria.set(key, value) },
  document: { addEventListener() {}, querySelector() { return null; } },
  setTimeout: fn => { timers.set(++timerId, fn); return timerId; },
  clearTimeout: id => timers.delete(id),
  fetch: async (url, options) => { requests.push({ url, body: options?.body }); return { ok: true, json: async()=>({revision:"test"}) }; }
});
for (const file of ['storage', 'trabajadores', 'permisos', 'asistencia', 'horarios', 'calendario', 'reportes', 'app']) {
  vm.runInContext(fs.readFileSync(path.join(root, 'templates/horarios/js', file + '.js'), 'utf8'), contexto, { filename: file + '.js' });
}
const run = code => vm.runInContext(code, contexto);
run('renderizarDashboard = () => {};');
const base = () => {
  timers.clear(); requests.length = 0;
  run("agendaParches = {}; agendaGuardando = null;");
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
  run(`guardarDatos(normalizarDatos({
    areas:[{id:1,nombre:'COCINA 1',estado:'activo'}],
    subareas:[{id:1,nombre:'cocina_caliente',areaId:1,nombreNormalizado:'cocina_caliente',estado:'activo'}]
  }));`);
  run(`agendaParches={}; agendaRevision='revision-real-modal';`);
  await run(`(async()=>{guardarCatalogo('subareas',{id:1,nombre:'cocina_caliente',areaId:1,nombreNormalizado:'cocina_caliente',estado:'activo'},1,{nombre:'cocina caliente',areaId:1,nombreNormalizado:'cocina_caliente',estado:'activo'}); await confirmarGuardadoAgenda();})();`);
  const modalRequest = requests.filter(r => r.url.endsWith('/datos')).at(-1);
  const modalBody = JSON.parse(modalRequest.body);
  check('Payload real del modal conserva revision y subareas como lista', [modalBody.revision, Array.isArray(modalBody.patch.subareas), modalBody.patch.subareas[0].nombre, modalBody.patch.subareas[0].areaId, modalBody.patch.subareas[0].estado], ['revision-real-modal',true,'cocina caliente',1,'activo']);
  base();
  run(`registrarEstadoDia({trabajadorId:1,fecha:'2026-12-28',estado:'falta',sedeId:1,turnoId:1});
       registrarHistorialCambio({trabajadorId:1,fecha:'2026-12-28'});`);
  for (const callback of [...timers.values()]) await callback();
  check('Guarda excepcion e historial en el mismo lote', requests.filter(r => r.url.endsWith('/datos')).map(r => Object.keys(JSON.parse(r.body).patch)), [['excepciones','historial']]);
  check('Conserva la excepcion del lote', run('obtenerExcepciones().length'), 1);
  base();
  run(`registrarPermiso({trabajadorId:1,fechaInicio:'2026-12-28',fechaFin:'2026-12-30',tipo:'Vacaciones'});
       registrarEstadoDia({trabajadorId:1,fecha:'2026-12-28',estado:'trabaja',sedeId:1,turnoId:1});`);
  check('Trabajo manual prevalece sobre vacaciones', run(`obtenerHorarioReal(1,'2026-12-28').estado`), 'trabaja');
  run(`actualizarColeccion('excepciones', []); registrarApoyo({trabajadorId:1,fecha:'2026-12-28',sedeId:2,turnoId:2});`);
  check('Apoyo pendiente respeta vacaciones', run(`(()=>{const h=obtenerHorarioReal(1,'2026-12-28');return [h.estado,h.tipo,h.apoyoConfirmado]})()`), ['vacaciones', 'ausencia', null]);
  base();
  assert.throws(()=>run(`registrarPermiso({trabajadorId:999,fechaInicio:'2026-12-30',fechaFin:'2026-12-28',tipo:'Vacaciones'});`));
  check('Rechaza permiso invertido y trabajador inexistente', run('obtenerPermisos().length'), 0);
  base();
  assert.throws(()=>run(`registrarAsistencia({trabajadorId:1,fecha:'2026-12-28',turnoId:1,horaProgramadaEntrada:'12:00',horaProgramadaSalida:'17:30',horaSalida:'17:30'});`));
  check('Rechaza salida sin entrada', run(`obtenerAsistencias().map(a=>[a.horaEntrada || null,a.horaSalida,a.clasificacion.estado])`), []);
  check('Rechaza hora fuera de rango', run(`minutosDesdeMedianoche('99:99')`), null);
  check('Salida anticipada no produce extras', run(`calcularHorasExtras('17:30','16:30')`), 0);
  base();
  check('Pasado sin marcacion no inventa horas', run(`(()=>{const d=obtenerDetalleAgendaDiaria(1,'2020-01-06');return [d.entrada,d.salida,d.puntalidad.texto]})()`), ['-','-','Sin marcaci\u00f3n']);
  check('Manana cuenta como dia', run(`contarTrabajadoresDelDia('2026-12-28').dia`), 1);
  run(`registrarApoyo({trabajadorId:1,fecha:'2026-12-28',sedeId:2,turnoId:2,confirmado:true});
       window.AGENDA_SCOPE={role:'admin_sala',sedeId:2,turnoId:2};`);
  check('Incluye apoyo confirmado en destino', run('obtenerTrabajadores().length'), 1);
  base();
  run(`cambiarTurnoDia({trabajadorId:1,fecha:'2026-12-28',sedeId:1,turnoId:2});
       cambiarTurnoDia({trabajadorId:1,fecha:'2026-12-28',sedeId:2,turnoId:1});`);
  check('Actualiza cambio de turno repetido', run(`(()=>{const h=obtenerHorarioReal(1,'2026-12-28');return [h.sedeId,h.turnoId]})()`), [2,1]);
  run(`actualizarColeccion('historial',[{id:1,tipo:'cambio_permanente',trabajadorId:1,fecha:'2026-12-01',datoNuevo:{sedeId:2,turnoId:1}}]);`);
  check('Excepcion temporal prevalece sobre asignacion antigua', run(`(()=>{const h=obtenerHorarioReal(1,'2026-12-28');return [h.sedeId,h.turnoId,h.tipo]})()`), [2,1,'cambio_turno']);
  check('Etiqueta cambio de turno', run(`obtenerEtiquetaEstadoAgenda('cambio_turno')`), 'Cambio de turno');
  check('Enero 31 avanza a febrero', run(`(()=>{fechaCalendario=new Date(2026,0,31);cambiarMes(1);return formatearFechaISO(fechaCalendario)})()`), '2026-02-01');
  base();
  run(`registrarDoblete({trabajadorId:1,fecha:'2026-12-27',sedeId:1,turnoExtraId:2});`);
  check('Doblete tiene estado de trabajo', run(`(()=>{const h=obtenerHorarioReal(1,'2026-12-27');return [h.estado,obtenerEstadoVisualAgenda(h)]})()`), ['trabaja','doblete']);
  check('Mes de febrero inicia domingo en columna 6', run('obtenerDiasMes(2026,1).primerDiaSemana'), 6);
  check('Neutraliza formula CSV', run('escaparCSV("=1+1")'), '"\'=1+1"');
  check('Escapa contenido HTML', run('escaparHTML("<img src=x onerror=alert(1)>")'), '&lt;img src=x onerror=alert(1)&gt;');
  const specialDates = fs.readFileSync(path.join(root, 'templates/horarios/js/fechas-especiales.js'), 'utf8');
  check('Cierre de Fechas Especiales excluye icono automatico duplicado', /data-sd-close data-no-action-icon aria-label="Cerrar"><svg data-lucide="x"/.test(specialDates), true);
  check('Fechas Especiales informa el perfil de stock de Pedidos', specialDates.includes('perfil de stock sugerido en Pedidos'), true);
  console.log(`TOTAL: ${total} regresiones verificadas. Sin llamadas de red ni escrituras en la BD.`);
})().catch(error => { console.error(error); process.exitCode = 1; });
