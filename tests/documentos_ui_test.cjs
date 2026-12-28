const assert = require('node:assert/strict');
const fs = require('fs');
const { JSDOM } = require('../.codex-test-deps/node/node_modules/jsdom');
const dom = new JSDOM(fs.readFileSync('templates/horarios/agenda.html','utf8'), {runScripts:'outside-only',url:'http://localhost/horarios'});
const w=dom.window, doc=w.document;
const listen=doc.addEventListener.bind(doc);
doc.addEventListener=(type,...args)=>{if(type!=='DOMContentLoaded') listen(type,...args);};
w.Headers=Headers;
w.HTMLDialogElement.prototype.showModal=function(){this.open=true;};
w.HTMLDialogElement.prototype.close=function(){this.open=false;};
w.HTMLElement.prototype.scrollIntoView=function(){};
for(const file of ['trabajadores','dialogos','asistencia','app','personal-perfil']) w.eval(fs.readFileSync(`templates/horarios/js/${file}.js`,'utf8'));
const clone = value => JSON.parse(JSON.stringify(value));
const basePasos = () => [
    {key:'registrada',label:'Registrada / En proceso',icon:'fa-file-lines',state:'done',done:true,resultado:'',fecha:'28/12/2026 13:15',actor:'local',rol:'Admin Sala',detalle:''},
    {key:'vista',label:'Vista por RR. HH. / Admin',icon:'fa-eye',state:'pending',done:false,resultado:'',fecha:'',actor:'',rol:'',detalle:''},
    {key:'resolucion',label:'Resuelta: Aprobada / Rechazada',icon:'fa-circle-check',state:'pending',done:false,resultado:'',fecha:'',actor:'',rol:'',detalle:''},
];
let incDoc={
    tipo:'incidencia',tipo_label:'Incidencia',es_documento:true,origen:'incidencia',
    id_solicitud:5,id:5,codigo:'INC-00005',titulo:'Tardanza',trabajador:'Ana Uno',cargo:'Cajera',
    sede:'Sede Centro',fecha:'2026-12-28',fecha_texto:'28/12/2026',fecha_hora_texto:'28/12/2026 13:15',
    hora:'13:15',turno:'Mañana',encargado:'local',registrado_por:'local',registrado_rol:'Admin Sala',
    estado:'Registrada',estado_key:'registrada',resuelto:false,visto:false,
    visto_actor:'',visto_rol:'',visto_en:'',revisado_por:'',revisado_rol:'',revisado_en:'',
    motivo:'Tardanza',motivo_resolucion:'',descripcion:'Llegó tarde sin aviso.',observaciones:'Llegó tarde sin aviso.',
    pasos:basePasos(),
    involucrados:[{nombre:'Ana Uno',cargo:'Cajera',monto:0.75,monto_texto:'S/ 0.75'},{nombre:'Beto Dos',cargo:'Ayudante',monto:0.75,monto_texto:'S/ 0.75'}],
    personas:2,descuento:true,monto:1.5,monto_texto:'S/ 1.50',monto_por_persona:'S/ 0.75 c/u',
    clasificacion:{tipo:'Tardanza',gravedad:'Media',area:'Sala',subarea:'Caja'},producto:null,
    evidencia_url:'/incidencias/5/evidencia',evidencias:[{url:'/incidencias/5/evidencia',nombre:'Evidencia fotográfica'}],
    tiene_foto:true,puede_resolver:true
};
let merDoc={
    tipo:'merma',tipo_label:'Merma',es_documento:true,origen:'merma',
    id_solicitud:8,id:8,codigo:'MER-00008',titulo:'Deteriorado',trabajador:'Ana Uno',cargo:'Cajera',
    sede:'Sede Centro',fecha:'2026-12-28',fecha_texto:'28/12/2026',fecha_hora_texto:'28/12/2026 13:20',
    hora:'13:20',turno:'Mañana',encargado:'local',registrado_por:'local',registrado_rol:'Admin Sala',
    estado:'Registrada',estado_key:'registrada',resuelto:false,visto:false,
    visto_actor:'',visto_rol:'',visto_en:'',revisado_por:'',revisado_rol:'',revisado_en:'',
    motivo:'Deteriorado · Papa',motivo_resolucion:'',descripcion:'Papa malograda en cámara.',observaciones:'Papa malograda en cámara.',
    pasos:basePasos(),
    involucrados:[{nombre:'Ana Uno',cargo:'Cajera',monto:1.5,monto_texto:'S/ 1.50'},{nombre:'Beto Dos',cargo:'Ayudante',monto:1.5,monto_texto:'S/ 1.50'}],
    personas:2,descuento:true,monto:3.0,monto_texto:'S/ 3.00',monto_por_persona:'S/ 1.50 c/u',
    clasificacion:{tipo:'Deteriorado',gravedad:'',area:'Cocina',subarea:'Cocina caliente'},
    producto:{nombre:'Papa',cantidad:2,unidad:'kg',costo_unitario:1.5,costo_total:3.0,costo_unitario_texto:'S/ 1.50',costo_total_texto:'S/ 3.00',tipo_merma:'Deteriorado'},
    evidencia_url:'/mermas/8/evidencia',evidencias:[{url:'/mermas/8/evidencia',nombre:'Evidencia fotográfica'}],
    tiene_foto:true,puede_resolver:true
};
const markVista = target => {
    if (!target.resuelto && !target.visto) {
        target.visto = true; target.estado = 'Vista'; target.estado_key = 'vista';
        target.visto_actor = 'admin'; target.visto_rol = 'Admin General'; target.visto_en = '2026-12-28T19:05:00Z';
        target.pasos[1] = {...target.pasos[1],state:'done',done:true,fecha:'28/12/2026 14:05',actor:'admin',rol:'Admin General'};
    }
    return clone(target);
};
const resolveDoc = (target, body) => {
    const aprobado = body.accion === 'aprobar';
    const motivo = String(body.motivo || '').trim() || (aprobado ? 'Aprobado por RR. HH. / Admin General.' : '');
    target.resuelto = true; target.visto = true;
    target.estado = aprobado ? 'Aprobada' : 'Rechazada'; target.estado_key = aprobado ? 'aprobada' : 'rechazada';
    target.puede_resolver = false;
    target.revisado_por = 'admin'; target.revisado_rol = 'Admin General'; target.revisado_en = '2026-12-28T19:10:00Z';
    target.motivo_resolucion = motivo;
    target.pasos[1] = {...target.pasos[1],state:'done',done:true,fecha:'28/12/2026 14:05',actor:'admin',rol:'Admin General'};
    target.pasos[2] = {...target.pasos[2],icon:aprobado?'fa-circle-check':'fa-circle-xmark',state:aprobado?'done':'rejected',done:true,
        resultado:aprobado?'Aprobada':'Rechazada',fecha:'28/12/2026 14:10',actor:'admin',rol:'Admin General',detalle:motivo};
    return clone(target);
};
const calls=[];
Object.assign(w,{
    CSRF_TOKEN:'csrf-local-test', AGENDA_SCOPE:{role:'admin_general'},
    obtenerTrabajador:()=>null, obtenerTrabajadores:()=>[],
    obtenerColeccion:()=>[], obtenerSede:id=>({id,nombre:`Sede ${id}`}),
    obtenerSedes:()=>[{id:1,nombre:'Sede Centro',estado:'activo'}],
    obtenerTurnos:()=>[{id:1,nombre:'Mañana',estado:'activo'}],
    obtenerTurno:()=>({id:1,nombre:'Mañana',horaInicio:'08:00',horaFin:'17:00'}),
    obtenerHorarioReal:()=>({sedeId:1,turnoId:1,horaInicio:'08:00',horaFin:'17:00'}),
    NOMBRES_DIAS:['Domingo','Lunes','Martes','Miércoles','Jueves','Viernes','Sábado'],
    formatearFechaISO:d=>`${d.getFullYear()}-${String(d.getMonth()+1).padStart(2,'0')}-${String(d.getDate()).padStart(2,'0')}`,
    obtenerInicioSemana:d=>{const x=new Date(d);x.setDate(x.getDate()-(x.getDay()+6)%7);return x;},
    renderizarAsistencia:()=>{}, sincronizarAgendaConServidor:async()=>{}, mostrarNotificacionHorarios:()=>{},
    fetch:async(url,options={})=>{
        calls.push({url,options});
        let data={ok:true};
        if(url==='/api/horarios/bandeja') data={revision:'r1',solicitudes:[clone(incDoc),clone(merDoc)]};
        else if(url.endsWith('/ver')) {
            if(url.includes('/incidencia/5/ver')) data={ok:true,ya_vista:incDoc.visto,documento:markVista(incDoc)};
            else if(url.includes('/merma/8/ver')) data={ok:true,ya_vista:merDoc.visto,documento:markVista(merDoc)};
        } else if(url.endsWith('/resolver')) {
            const body=JSON.parse(options.body||'{}');
            if(url.includes('/incidencia/5/resolver')) data={ok:true,documento:resolveDoc(incDoc,body)};
            else if(url.includes('/merma/8/resolver')) data={ok:true,documento:resolveDoc(merDoc,body)};
        }
        return {ok:true,redirected:false,status:200,headers:{get:()=> 'application/json'},json:async()=>data};
    }
});
const tick=()=>new Promise(resolve=>setImmediate(resolve));
const flush=async(n=4)=>{for(let i=0;i<n;i++) await tick();};
const timeout=setTimeout(()=>{console.error('UI test timed out');process.exit(1);},10000);
(async()=>{
    assert.ok(doc.querySelector('[data-request-filter="incidencia"] .fa-triangle-exclamation'));
    assert.ok(doc.querySelector('[data-request-filter="merma"] .fa-arrow-trend-down'));
    await w.cargarSolicitudes(); await tick();
    const incCard=()=>doc.querySelector('.request-card.request-doc.tone-incidencia');
    const merCard=()=>doc.querySelector('.request-card.request-doc.tone-merma');
    assert.ok(incCard() && merCard(),'Incidencias y mermas visibles en Solicitudes');
    assert.equal(doc.querySelector('.request-doc [data-request-action]'),null,'Las tarjetas de documento no aprueban/rechazan a ciegas');
    assert.equal(doc.querySelectorAll('.request-doc .request-btn-approve,.request-doc .request-btn-reject').length,0);
    assert.ok(incCard().querySelector('.request-type.tone-incidencia .fa-triangle-exclamation'));
    assert.match(incCard().querySelector('.request-type').textContent,/Incidencia/);
    assert.ok(incCard().querySelector('.request-state.is-registrada .fa-file-lines'));
    assert.ok(merCard().querySelector('.request-type.tone-merma .fa-arrow-trend-down'));
    assert.match(merCard().querySelector('.request-type').textContent,/Merma/);
    assert.equal(incCard().querySelector('.doc-mini-steps'),null,'La tarjeta no muestra la línea de tiempo en Solicitudes');
    assert.equal(merCard().querySelector('.doc-mini-steps'),null);
    assert.match(incCard().querySelector('.request-doc-hint').textContent,/Vista/);
    assert.match(incCard().querySelector('.request-btn-doc').textContent,/Ver documento/);
    assert.match(incCard().querySelector('.request-facts').textContent,/28\/12\/2026 13:15/);
    assert.match(incCard().querySelector('.request-facts').textContent,/Motivo: Tardanza/);
    assert.match(incCard().querySelector('.request-facts').textContent,/S\/ 0\.75 c\/u/);
    assert.match(merCard().querySelector('.request-facts').textContent,/Papa · 2 kg/);
    // Abrir incidencia: primero POST /ver (Vista), luego documento completo.
    incCard().click(); await flush();
    const verCall=calls.find(c=>c.url==='/api/horarios/bandeja/incidencia/5/ver');
    assert.ok(verCall && verCall.options.method==='POST','Abrir tarjeta marca Vista en el servidor');
    assert.equal(verCall.options.headers.get('X-CSRFToken'),'csrf-local-test');
    assert.equal(verCall.options.body,'{}');
    let modal=doc.querySelector('#documentoModal');
    assert.ok(modal && modal.classList.contains('active'));
    assert.ok(modal.querySelector('.doc-modal[role=dialog]'));
    assert.equal(modal.querySelector('.doc-code').textContent.trim(),'INC-00005');
    assert.match(modal.querySelector('.doc-head .request-type').textContent,/Incidencia/);
    assert.equal(modal.querySelector('.doc-title').textContent.trim(),'Tardanza');
    assert.match(modal.querySelector('.doc-subtitle').textContent,/Reporte de incidencia · Sede Centro/);
    assert.match(modal.querySelector('.doc-head .request-state').textContent,/Vista/);
    assert.ok(modal.querySelector('.doc-head .request-state.is-vista .fa-eye'));
    const steps=modal.querySelectorAll('.doc-steps .doc-step');
    assert.equal(steps.length,3);
    assert.ok(steps[0].classList.contains('is-done'));
    assert.ok(steps[1].classList.contains('is-done'));
    assert.equal(steps[1].dataset.step,'vista');
    assert.equal(steps[1].querySelector('.doc-step-check').textContent,'✓');
    assert.match(steps[1].textContent,/Vista por RR\. HH\. \/ Admin/);
    assert.match(steps[1].textContent,/28\/12\/2026 14:05/);
    assert.match(steps[1].textContent,/admin · Admin General/);
    assert.ok(steps[1].querySelector('.fa-eye'));
    assert.ok(steps[2].classList.contains('is-pending'));
    assert.equal(steps[2].querySelector('.doc-step-check'),null);
    assert.match(modal.querySelector('.doc-meta-grid').textContent,/INC-00005/);
    assert.match(modal.querySelector('.doc-meta-grid').textContent,/28\/12\/2026 13:15/);
    assert.match(modal.querySelector('.doc-meta-grid').textContent,/Sede Centro/);
    assert.match(modal.querySelector('.doc-meta-grid').textContent,/Mañana/);
    assert.match(modal.querySelector('.doc-meta-grid').textContent,/local · Admin Sala/);
    const people=modal.querySelectorAll('.doc-people li');
    assert.equal(people.length,2);
    assert.match(people[0].textContent,/Ana Uno/);
    assert.match(people[0].textContent,/Cajera · S\/ 0\.75/);
    assert.match(people[1].textContent,/Beto Dos/);
    assert.match(people[1].textContent,/Ayudante · S\/ 0\.75/);
    const highlight=modal.querySelector('.doc-discount-highlight').textContent;
    assert.match(highlight,/Descuento total: S\/ 1\.50/);
    assert.match(highlight,/S\/ 0\.75 c\/u/);
    const modalText=modal.textContent;
    assert.match(modalText,/Clasificación/);
    assert.match(modalText,/Media/);
    assert.match(modalText,/Sala/);
    assert.match(modalText,/Caja/);
    assert.match(modal.querySelector('.doc-description').textContent,/Llegó tarde sin aviso/);
    assert.equal(modal.querySelector('.doc-evidence-item img').getAttribute('src'),'/incidencias/5/evidencia');
    assert.ok(modal.querySelector('#docMotivo'));
    assert.ok(modal.querySelector('[data-doc-action="rechazar"] .fa-xmark'));
    assert.ok(modal.querySelector('[data-doc-action="aprobar"] .fa-check'));
    assert.ok(incCard().querySelector('.request-state.is-vista'),'Tarjeta refrescada muestra Vista');
    assert.equal(incCard().querySelector('.doc-mini-steps'),null,'La tarjeta sigue sin línea de tiempo tras marcar Vista');
    // Ampliar evidencia con zoom y cerrar.
    modal.querySelector('.doc-evidence-item').click();
    let zoom=doc.querySelector('#docZoomOverlay');
    assert.ok(zoom && zoom.classList.contains('active'));
    assert.equal(zoom.querySelector('img').getAttribute('src'),'/incidencias/5/evidencia');
    zoom.querySelector('.doc-zoom-close').click();
    assert.equal(doc.querySelector('#docZoomOverlay'),null);
    // Rechazar exige motivo.
    modal.querySelector('[data-doc-action="rechazar"]').click(); await tick();
    assert.match(modal.querySelector('#docStatus').textContent,/motivo/i);
    assert.equal(calls.some(c=>c.url.endsWith('/resolver')),false,'Sin motivo no envía rechazo');
    modal.querySelector('#docMotivo').value='No cumple sustento.';
    modal.querySelector('[data-doc-action="rechazar"]').click(); await flush();
    const resolveInc=calls.filter(c=>c.url==='/api/horarios/bandeja/incidencia/5/resolver').at(-1);
    assert.ok(resolveInc && resolveInc.options.method==='POST');
    assert.deepEqual(JSON.parse(resolveInc.options.body),{accion:'rechazar',motivo:'No cumple sustento.',revision:'r1'});
    assert.equal(doc.querySelector('#documentoModal'),null,'Documento se cierra tras resolver');
    assert.match(doc.querySelector('#requestList').textContent,/Historial de aprobaciones \/ resueltas/);
    let resolvedInc=doc.querySelector('.request-card.request-doc.tone-incidencia.is-resolved');
    assert.ok(resolvedInc,'Incidencia rechazada pasa al historial');
    assert.match(resolvedInc.querySelector('.request-result').textContent,/Rechazada por Admin General/);
    assert.ok(resolvedInc.querySelector('.request-result .fa-circle-xmark'));
    const resolvedDate=resolvedInc.querySelector('.request-date');
    assert.ok(resolvedDate && resolvedDate.textContent.trim().length>0,'Historial muestra fecha de resolución');
    assert.equal(resolvedDate.getAttribute('datetime'),'2026-12-28T19:10:00Z');
    assert.equal(resolvedInc.querySelector('.doc-mini-steps'),null,'La tarjeta resuelta no muestra el bloque de 3 pasos');
    assert.match(resolvedInc.querySelector('.request-btn-doc').textContent,/Ver documento/);
    assert.ok(resolvedInc.querySelector('.request-state.is-rechazada .fa-circle-xmark'));
    assert.equal(resolvedInc.querySelector('[data-request-action]'),null);
    assert.equal(doc.querySelectorAll('.request-section')[0].querySelector('.request-card.tone-incidencia'),null,'Resuelta sale de pendientes');
    // Abrir merma: POST /ver y documento con producto y descuento por persona.
    merCard().click(); await flush();
    const verMer=calls.find(c=>c.url==='/api/horarios/bandeja/merma/8/ver');
    assert.ok(verMer && verMer.options.method==='POST');
    modal=doc.querySelector('#documentoModal'); assert.ok(modal);
    assert.equal(modal.querySelector('.doc-code').textContent.trim(),'MER-00008');
    assert.ok(modal.querySelector('.doc-head .request-type.tone-merma .fa-arrow-trend-down'));
    assert.match(modal.querySelector('.doc-title').textContent,/Deteriorado/);
    assert.match(modal.querySelector('.doc-subtitle').textContent,/Reporte de merma · Sede Centro/);
    assert.ok(modal.querySelector('.doc-head .request-state.is-vista'));
    const productSection=[...modal.querySelectorAll('.doc-section')].find(section=>/Producto afectado/.test(section.querySelector('h3')?.textContent||''));
    assert.ok(productSection,'Sección Producto afectado en merma');
    const productText=productSection.textContent;
    assert.match(productText,/Papa/);
    assert.match(productText,/2 kg/);
    assert.match(productText,/S\/ 1\.50/);
    assert.match(productText,/S\/ 3\.00/);
    assert.match(productText,/S\/ 1\.50 c\/u/);
    assert.match(modal.querySelector('.doc-description').textContent,/Papa malograda en cámara/);
    assert.equal(modal.querySelector('.doc-evidence-item img').getAttribute('src'),'/mermas/8/evidencia');
    assert.ok(merCard().querySelector('.request-state.is-vista'),'Merma refrescada muestra Vista');
    modal.querySelector('#docMotivo').value='Conforme';
    modal.querySelector('[data-doc-action="aprobar"]').click(); await flush();
    const resolveMer=calls.filter(c=>c.url==='/api/horarios/bandeja/merma/8/resolver').at(-1);
    assert.ok(resolveMer && resolveMer.options.method==='POST');
    assert.deepEqual(JSON.parse(resolveMer.options.body),{accion:'aprobar',motivo:'Conforme',revision:'r1'});
    assert.equal(doc.querySelector('#documentoModal'),null);
    const resolvedMer=doc.querySelector('.request-card.request-doc.tone-merma.is-resolved');
    assert.ok(resolvedMer,'Merma aprobada pasa al historial');
    assert.match(resolvedMer.querySelector('.request-result').textContent,/Aprobada por Admin General/);
    assert.ok(resolvedMer.querySelector('.request-result .fa-circle-check'));
    assert.equal(resolvedMer.querySelector('.doc-mini-steps'),null,'La tarjeta resuelta no muestra el bloque de 3 pasos');
    assert.match(resolvedMer.querySelector('.request-btn-doc').textContent,/Ver documento/);
    // Reabrir documento resuelto: solo lectura, con fecha/responsable/motivo y botón Cerrar.
    resolvedMer.click(); await flush();
    modal=doc.querySelector('#documentoModal'); assert.ok(modal);
    const resolution=modal.querySelector('.doc-resolution.is-aprobada');
    assert.ok(resolution);
    assert.match(resolution.textContent,/Admin General/);
    assert.match(resolution.textContent,/Conforme/);
    assert.equal(modal.querySelector('[data-doc-action]'),null,'Documento resuelto no permite resolver de nuevo');
    const closeBtn=modal.querySelector('.doc-foot-readonly [data-doc-close]');
    assert.ok(closeBtn);
    assert.match(closeBtn.textContent,/Cerrar/);
    closeBtn.click();
    assert.equal(doc.querySelector('#documentoModal'),null);
    // Reabrir rechazo: motivo visible, zoom y Escape cierran ampliación y luego documento.
    resolvedInc=doc.querySelector('.request-card.request-doc.tone-incidencia.is-resolved');
    resolvedInc.click(); await flush();
    modal=doc.querySelector('#documentoModal'); assert.ok(modal);
    const rejectedResolution=modal.querySelector('.doc-resolution.is-rechazada');
    assert.ok(rejectedResolution);
    assert.match(rejectedResolution.textContent,/No cumple sustento/);
    assert.equal(modal.querySelector('[data-doc-action]'),null);
    assert.ok(modal.querySelectorAll('.doc-step')[2].classList.contains('is-rejected'));
    modal.querySelector('.doc-evidence-item').click();
    assert.ok(doc.querySelector('#docZoomOverlay'));
    doc.dispatchEvent(new w.KeyboardEvent('keydown',{key:'Escape',bubbles:true}));
    assert.equal(doc.querySelector('#docZoomOverlay'),null,'Escape cierra primero la ampliación');
    assert.ok(doc.querySelector('#documentoModal'));
    doc.dispatchEvent(new w.KeyboardEvent('keydown',{key:'Escape',bubbles:true}));
    assert.equal(doc.querySelector('#documentoModal'),null,'Escape cierra el documento');
    console.log('Documentos UI: solicitudes con Incidencia/Merma, Vista automática, documento con evidencias, zoom, Aprobar/Rechazar e historial: OK');
    clearTimeout(timeout);w.close();
})().catch(error=>{console.error(error);clearTimeout(timeout);w.close();process.exitCode=1;});
