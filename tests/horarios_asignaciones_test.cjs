const assert = require('node:assert/strict');
const fs = require('node:fs');
const { JSDOM } = require('../.codex-test-deps/node/node_modules/jsdom');
const dom = new JSDOM('<body><button id="open">Abrir</button></body>', { runScripts: 'outside-only', url: 'http://localhost' });
const w = dom.window, d = w.document;
w.HTMLDialogElement.prototype.showModal = function () { this.open = true; };
w.HTMLDialogElement.prototype.close = function () { this.open = false; this.dispatchEvent(new w.Event('close')); };
const data = { areas: [{id:1,nombre:'Sala'},{id:2,nombre:'Cocina'}], subareas:[{id:11,areaId:1,nombre:'Mesero'},{id:22,areaId:2,nombre:'Cocinero'}], asignacionesCatalogo:[] };
let requests = [], pendingPut, fail = false, delayed = false, pendingGets = [];
Object.assign(w, {
    agendaEsAdminGeneral: () => true,
    escaparHTML: value => String(value).replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('"','&quot;'),
    formatearNombreCatalogo: v => v,
    obtenerSedes: () => [{id:1,nombre:'Sede 1',estado:'activo'},{id:2,nombre:'Sede 2',estado:'activo'}],
    obtenerTurnos: () => [{id_global:'AM',nombre:'Mañana',estado:'activo'}],
    generarId: () => 99, mostrarNotificacionHorarios: () => {},
    sincronizarAgendaConServidor: async () => {}, renderizarTodo: () => {},
    fetch: async (url, options) => {
        requests.push({url,options});
        if (options.method === 'PUT') return new Promise(resolve => { pendingPut = resolve; });
        if (delayed) return new Promise(resolve => pendingGets.push(resolve));
        return {ok:!fail,json:async () => ({revision:'r1',datos:data})};
    }
});
w.eval(fs.readFileSync('static/js/horarios-asignaciones.js','utf8'));
w.eval(fs.readFileSync('templates/horarios/js/custom-select.js','utf8'));
const template = fs.readFileSync('templates/horarios/agenda.html','utf8');
assert.match(template, /static', filename='js\/horarios-asignaciones.js/);
assert.match(template, /static', filename='css\/horarios-asignaciones.css/);
const tick = () => new Promise(resolve => setImmediate(resolve));
const input = (selector,value) => { const el=d.querySelector(selector);el.value=value;el.dispatchEvent(new w.Event('input',{bubbles:true}));return el; };
const submit = () => d.querySelector('form').dispatchEvent(new w.Event('submit',{bubbles:true,cancelable:true}));
(async () => {
    d.querySelector('#open').focus();
    await w.abrirAsignacionesHorarios();
    assert.ok(d.querySelector('dialog').open);
    assert.equal(d.querySelectorAll('dialog .p29-cs').length,2,'CustomSelect en ambos filtros');
    d.querySelector('[data-view-area]').click();
    d.querySelector('[name=subareaIds]').click();
    input('[data-position-normal]',2);
    assert.equal(d.querySelector('[data-position-rush]').value,'3','Rush inmediato al escribir');
    d.querySelector('[data-step="1"]').click();
    assert.equal(d.querySelector('[data-position-rush]').value,'4','Rush inmediato con +');
    input('[data-position-rush]',8);
    input('[data-position-normal]',4);
    assert.equal(d.querySelector('[data-position-rush]').value,'8','Respeta override manual');
    d.querySelector('[data-view-area]').click();
    assert.ok(d.querySelector('[name=subareaIds]').checked,'Navegar al área no desmarca puestos');
    d.querySelector('[data-view-area="2"]').click();
    assert.equal(d.querySelectorAll('[data-position-row]:not([hidden])').length,2);
    assert.equal(d.querySelectorAll('[data-area-group]:not([hidden])').length,2);
    d.querySelector('[name=subareaIds][value="22"]').click();
    input('[data-position-normal="22"]',2);
    submit(); submit();
    assert.equal(requests.filter(r=>r.options.method==='PUT').length,1,'Evita doble envío');
    assert.ok(d.querySelector('[type=submit]').disabled);
    const payload=JSON.parse(requests.at(-1).options.body);
    assert.equal(payload.revision,'r1');
    assert.deepEqual(payload.patch.asignacionesCatalogo[0].puestos,[{subareaId:11,prioridad:1,minimoNormal:4,minimoRush:8},{subareaId:22,prioridad:2,minimoNormal:2,minimoRush:3}]);
    pendingPut({ok:false,status:409,json:async()=>({})});await tick();
    assert.ok(d.querySelector('dialog'),'Conflicto conserva modal');
    assert.equal(d.querySelector('[data-position-rush]').value,'8');
    assert.match(d.querySelector('[data-status]').textContent,/cambiaron/);
    submit(); data.asignacionesCatalogo=payload.patch.asignacionesCatalogo; pendingPut({ok:true,json:async()=>({ok:true,revision:'r2'})});await tick();
    assert.equal(d.querySelector('dialog'),null);
    assert.equal(d.activeElement.id,'open','Restaura foco');
    await w.abrirAsignacionesHorarios();
    assert.equal(d.querySelectorAll('[name=areaIds]:checked').length,2);
    assert.equal(d.querySelectorAll('[name=subareaIds]:checked').length,2);
    assert.equal(d.querySelector('[data-position-rush="11"]').value,'8');
    const before=requests.length;
    d.querySelector('[data-close]').click();
    assert.equal(requests.length,before,'Cancelar no escribe');
    assert.equal(d.body.style.overflow,'');
    await w.abrirAsignacionesHorarios();
    delayed=true;
    const site=d.querySelector('[name=sedeId]');
    site.value='2';site.dispatchEvent(new w.Event('change',{bubbles:true}));
    site.value='1';site.dispatchEvent(new w.Event('change',{bubbles:true}));
    pendingGets[1]({ok:true,json:async()=>({revision:'new',datos:data})});await tick();
    pendingGets[0]({ok:true,json:async()=>({revision:'old',datos:{areas:[],subareas:[]}})});await tick();
    assert.ok(d.querySelector('[data-view-area]'),'Respuesta obsoleta no reemplaza selección actual');
    delayed=false;fail=true;
    site.dispatchEvent(new w.Event('change',{bubbles:true}));await tick();
    assert.ok(d.querySelector('[type=submit]').disabled,'Fallo de carga impide guardar datos antiguos');
    d.querySelector('[data-close]').click();
    console.log('Asignaciones: +1, override, navegación, payload, doble envío, conflicto, cancelación, foco y carreras fetch: OK');
})().catch(e=>{console.error(e);process.exitCode=1;});
