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
const worker={id:991122,nombre:'Ana',apellido:'Prueba',dni:'12349876',sedeId:2,turnoId:1,cargos:[],estado:'activo'};
const calls=[];
let resolved=false, showTransfer=false, profileMode='admin';
Object.assign(w,{
    CSRF_TOKEN:'csrf-local-test', AGENDA_SCOPE:{role:'admin_general'},
    obtenerTrabajador:()=>worker, obtenerTrabajadores:()=>[worker],
    obtenerColeccion:()=>[], obtenerSede:id=>({id,nombre:`Sede ${id}`}),
    obtenerSedes:()=>[{id:1,nombre:'Sede 17',estado:'activo'},{id:2,nombre:'Sede 20',estado:'activo'}],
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
        if(url.endsWith('/perfil')) {
            const estadoHoy={code:'aun_no_llega',label:'Aún no llega',color:'#fef3c7',plan:'trabaja',marcado:false};
            const estadoHoyLocal={code:'en_descanso',label:'En descanso',color:'#e5ebf1',plan:'descanso',marcado:false};
            data=profileMode==='local'
                ? {trabajador:worker,puede_editar:false,puede_asignar:true,puede_cambiar_sede_directo:false,puede_solicitar_traslado:true,puede_confidenciales:false,hoy:'2026-12-27',revision:'r1',estado_hoy:estadoHoyLocal,traslado:null}
                : {trabajador:worker,puede_editar:true,puede_asignar:true,puede_cambiar_sede_directo:true,puede_solicitar_traslado:false,puede_confidenciales:true,hoy:'2026-12-27',revision:'r1',estado_hoy:estadoHoy,traslado:null};
        }
        else if(url.endsWith('/asignacion')) data={ok:true,revision:'r2',estado_hoy:{code:'trabajando',label:'Trabajando',color:'#d8f5e3',plan:'trabaja',marcado:true}};
        else if(url.endsWith('/traslado')) data={ok:true,revision:'r3',tipo:'traslado',traslado:{id_solicitud:77,tipo:'traslado',estado:'Enviada',sede_origen:'Sede 20',sede_destino:'Sede 17',motivo:'Necesidad operativa',motivo_resolucion:'',revisado_rol:'',pasos:[{key:'en_proceso',label:'En proceso',state:'current'},{key:'visto',label:'Visto',state:'pending'},{key:'resolucion',label:'Aprobado / Rechazado',state:'pending'}]}};
        else if(url.includes('/calendario?')) data={dias:[{fecha:'2026-12-27',temporal:'hoy',estado:'En curso',horas:'08:00–—',tardanza:0,extras:0}]};
        else if(url.endsWith('/bandeja')) {
            const items=[{id_solicitud:9,origen:'plan',tipo:'apoyo',trabajador:'Ana Prueba',sede:'Sede 20',sede_destino:'Sede 17',cargo:'Cajera',motivo:'Cobertura por falta de personal',fecha_inicio:'2026-12-27',fecha_fin:'2026-12-27',estado:resolved?'Aprobada':'Enviada',puede_resolver:true,revisado_por:resolved?'admin':'',revisado_rol:resolved?'Admin General':'',revisado_en:resolved?'2026-12-27':''}];
            if(showTransfer) items.unshift({id_solicitud:77,origen:'sql',tipo:'traslado',trabajador:'Ana Prueba',sede:'Sede 20',sede_destino:'Sede 17',cargo:'Cajera',motivo:'Necesidad operativa',fecha_inicio:'2026-12-27',fecha_fin:'2026-12-27',estado:'Enviada',puede_resolver:true,revisado_por:'',revisado_rol:'',revisado_en:'',pasos:[{key:'en_proceso',label:'En proceso',state:'current'},{key:'visto',label:'Visto',state:'pending'},{key:'resolucion',label:'Aprobado / Rechazado',state:'pending'}]});
            data={revision:'r1',solicitudes:items};
        }
        else if(url.endsWith('/resolver')) resolved=true;
        return {ok:true,headers:{get:()=> 'application/json'},json:async()=>data};
    }
});
const tick=()=>new Promise(resolve=>setImmediate(resolve));
const timeout=setTimeout(()=>{console.error('UI test timed out');process.exit(1);},10000);
(async()=>{
    // Confidential Excel is a separate role-protected toolbar action.
    assert.ok(doc.querySelector('#btnConfidentialData.admin-general-only'));
    assert.ok(doc.querySelector('#confidentialImportFile'));
    // Real action handler -> custom dialog -> JSON POST, with explicit agenda ID and CSRF.
    doc.querySelector('#attendanceDate').value='2026-12-27';
    const promise=w.registrarMarcaServidorDesdeInterfaz(worker.id,'entrada');
    await tick();
    doc.querySelector('.horarios-dialog [name=hora]').value='08:15';
    doc.querySelector('.horarios-dialog form').dispatchEvent(new w.Event('submit',{bubbles:true,cancelable:true}));
    await promise;
    const mark=calls.find(c=>c.url==='/api/asistencia/marcaciones'&&c.options.method==='POST');
    assert.equal(JSON.parse(mark.options.body).trabajadorId,worker.id);
    assert.equal(JSON.parse(mark.options.body).id_ficha,undefined);
    assert.equal(mark.options.headers.get('X-CSRFToken'),'csrf-local-test');
    await w.cargarSolicitudes();
    assert.match(doc.querySelector('#requestList').textContent,/Pendientes de aprobación/);
    // Rediseño de solicitudes: chip de tipo con icono, avatar, hechos y botones con icono.
    assert.ok(doc.querySelector('.request-card.tone-apoyo'));
    assert.ok(doc.querySelector('.request-type.tone-apoyo .fa-right-left'));
    assert.ok(doc.querySelector('.request-state.is-enviada .fa-paper-plane'));
    assert.equal(doc.querySelector('.request-avatar').textContent.trim(),'AP');
    assert.match(doc.querySelector('.request-person-copy small').textContent,/Cajera · Sede 20 → Sede 17/);
    assert.match(doc.querySelector('.request-facts').textContent,/Fecha: 27 Dic 2026 \(1 día\)/);
    assert.match(doc.querySelector('.request-facts').textContent,/Motivo: Cobertura por falta de personal/);
    assert.ok(doc.querySelector('.request-btn-approve .fa-check'));
    assert.ok(doc.querySelector('.request-btn-reject .fa-xmark'));
    assert.ok(doc.querySelector('[data-request-filter="vacaciones"] .fa-umbrella-beach'));
    doc.querySelector('[data-request-action="aprobar"]').click(); await tick(); await tick();
    assert.equal(doc.querySelector('.horarios-dialog'),null,'One click uses no extra modal');
    assert.match(doc.querySelector('#requestList').textContent,/Historial de aprobaciones \/ resueltas/);
    assert.match(doc.querySelector('#requestList').textContent,/Aprobada/);
    assert.ok(doc.querySelector('.request-card.is-resolved .request-result'));
    assert.match(doc.querySelector('.request-result').textContent,/Aprobado por Admin General/);
    assert.ok(doc.querySelector('.request-date'));
    assert.ok(doc.querySelector('#requestList .request-empty .fa-folder-open'));
    // Solicitud de traslado visible en la bandeja unificada con stepper 1 → 2 → 3.
    showTransfer=true;
    await w.cargarSolicitudes(); await tick();
    assert.ok(doc.querySelector('.request-card.tone-traslado'));
    assert.ok(doc.querySelector('.request-type.tone-traslado .fa-location-arrow'));
    assert.equal(doc.querySelectorAll('.request-card.tone-traslado .request-step').length,3);
    assert.match(doc.querySelector('.request-card.tone-traslado').textContent,/1\. En proceso/);
    assert.match(doc.querySelector('.request-card.tone-traslado').textContent,/3\. Aprobado \/ Rechazado/);
    assert.ok(doc.querySelector('.request-card.tone-traslado .request-step.is-current'));
    showTransfer=false;
    await w.abrirPerfilTrabajador(worker.id); await tick();
    assert.ok(doc.querySelector('.personal-left'));
    assert.ok(doc.querySelector('.personal-right'));
    assert.equal(doc.querySelectorAll('.personal-kpis > section').length,3);
    assert.equal(doc.querySelector('.personal-kpis .kpi-estado'),null);
    assert.match(doc.querySelector('.personal-status').textContent,/Activo/);
    assert.match(doc.querySelector('.kpi-hoy [data-estado-hoy="kpi"]').textContent,/Aún no llega/);
    assert.ok(doc.querySelector('.kpi-hoy [data-estado-hoy="kpi"]').classList.contains('tone-aun_no_llega'));
    assert.equal(doc.querySelector('.personal-calendar').hidden,true);
    // Rediseño con iconos, tarjeta de identidad y asignación editable inline.
    assert.ok(doc.querySelector('.personal-identity .personal-avatar'));
    assert.ok(doc.querySelector('.personal-identity .fa-pen-to-square'));
    assert.ok(doc.querySelector('.personal-info .fa-id-card'));
    assert.ok(doc.querySelector('.personal-confidential .fa-lock'));
    assert.ok(doc.querySelector('.personal-schedule-button .fa-calendar-days'));
    const assignForm = doc.querySelector('[data-assignment-form]');
    assert.ok(assignForm, 'Asignación laboral editable dentro del perfil');
    assert.ok(assignForm.querySelector('.fa-floppy-disk'));
    assignForm.dispatchEvent(new w.Event('submit',{bubbles:true,cancelable:true})); await tick();
    assert.match(doc.querySelector('[data-assignment-status]').textContent,/motivo/i);
    assignForm.querySelector('[name=motivo]').value='Rotación por cobertura';
    assignForm.dispatchEvent(new w.Event('submit',{bubbles:true,cancelable:true})); await tick(); await tick();
    const assignCall = calls.find(c=>c.url.endsWith('/asignacion'));
    assert.ok(assignCall && assignCall.options.method==='PUT');
    assert.equal(JSON.parse(assignCall.options.body).revision,'r1');
    assert.match(doc.querySelector('[data-assignment-status]').textContent,/guardada/i);
    assert.match(doc.querySelector('.kpi-hoy [data-estado-hoy="kpi"]').textContent,/Trabajando/);
    assert.ok(doc.querySelector('.kpi-hoy [data-estado-hoy="kpi"]').classList.contains('tone-trabajando'));
    doc.querySelector('[data-schedule]').click(); await tick();
    assert.equal(doc.querySelector('.personal-calendar').hidden,false);
    assert.equal(doc.querySelectorAll('.personal-calendar-legend .personal-legend-group').length,3);
    for(const view of ['mes','semana','quincena']) {
        doc.querySelector(`[data-view="${view}"]`).click(); await tick();
        assert.equal(doc.querySelector(`[data-view="${view}"]`).getAttribute('aria-pressed'),'true');
        assert.ok(doc.querySelector('.personal-calendar-day.hoy'));
        assert.ok(doc.querySelector('.personal-calendar-day.tone-curso'));
        assert.ok(doc.querySelector('[data-stats] .personal-stat'),'Resumen del período visible');
    }
    doc.querySelector('[data-next]').click();await tick();
    assert.match(calls.at(-1).url,/desde=2027-01-01/);
    doc.querySelector('[data-close]').click();
    assert.equal(doc.querySelector('#workerProfileModal'),null);
    // Admin de sede: turno/descanso directo, cambio de sede como solicitud con stepper 1 → 2 → 3.
    profileMode='local';
    await w.abrirPerfilTrabajador(worker.id); await tick();
    const hoyKpi=()=>doc.querySelector('.kpi-hoy [data-estado-hoy="kpi"]');
    assert.match(hoyKpi().textContent,/En descanso/);
    assert.ok(hoyKpi().classList.contains('tone-en_descanso'));
    assert.match(hoyKpi().style.getPropertyValue('--estado-bg'),/e5ebf1/i);
    const directForm=doc.querySelector('[data-assignment-form]');
    assert.ok(directForm,'Admin de sede edita turno y descanso');
    assert.equal(directForm.querySelector('[name="motivo"]'),null);
    assert.ok(directForm.querySelector('[name="diaDescanso"]'));
    assert.ok(directForm.querySelector('[name="turnoId"]'));
    directForm.dispatchEvent(new w.Event('submit',{bubbles:true,cancelable:true})); await tick(); await tick();
    assert.match(doc.querySelector('[data-assignment-status]').textContent,/guardada/i);
    const localAssign=calls.filter(c=>c.url.endsWith('/asignacion')).at(-1);
    assert.equal(JSON.parse(localAssign.options.body).revision,'r1');
    assert.match(hoyKpi().textContent,/Trabajando/);
    assert.ok(hoyKpi().classList.contains('tone-trabajando'));
    const transferForm=doc.querySelector('[data-transfer-form]');
    assert.ok(transferForm,'Admin de sede solicita traslado desde el perfil');
    assert.deepEqual([...transferForm.querySelectorAll('[name="sedeId"] option')].map(o=>o.value),['1']);
    assert.ok(transferForm.querySelector('[name="motivo"]'));
    transferForm.dispatchEvent(new w.Event('submit',{bubbles:true,cancelable:true})); await tick();
    assert.match(doc.querySelector('[data-transfer-status]').textContent,/motivo/i);
    transferForm.querySelector('[name="motivo"]').value='Necesidad operativa';
    transferForm.dispatchEvent(new w.Event('submit',{bubbles:true,cancelable:true})); await tick(); await tick();
    const transferCall=calls.filter(c=>c.url.endsWith('/traslado')).at(-1);
    assert.ok(transferCall && transferCall.options.method==='POST');
    assert.equal(JSON.parse(transferCall.options.body).revision,'r2');
    assert.equal(JSON.parse(transferCall.options.body).sedeId,'1');
    assert.ok(doc.querySelector('.personal-transfer-timeline'));
    assert.equal(doc.querySelectorAll('.personal-transfer-step').length,3);
    assert.match(doc.querySelector('.personal-transfer-timeline').textContent,/1\. En proceso/);
    assert.match(doc.querySelector('.personal-transfer-timeline').textContent,/2\. Visto/);
    assert.match(doc.querySelector('.personal-transfer-timeline').textContent,/3\. Aprobado \/ Rechazado/);
    assert.ok(doc.querySelector('.personal-transfer-step.is-current'));
    assert.equal(doc.querySelector('[data-transfer-form]'),null,'Traslado pendiente oculta formulario');
    doc.querySelector('#workerProfileModal [data-close]').click();
    assert.equal(doc.querySelector('#workerProfileModal'),null);
    profileMode='admin';
    // Pestaña "Datos confidenciales" y Excel confidencial visibles solo para Admin General y RR. HH.
    const sensitiveTab=()=>doc.querySelector('[data-worker-tab="sensitive"]');
    const sensitivePanel=()=>doc.querySelector('[data-worker-panel="sensitive"]');
    for(const role of ['admin_general','rrhh']) {
        w.AGENDA_SCOPE={role,sedeId:1,turnoId:1};
        w.aplicarPerfilAgenda();
        w.configurarTabsTrabajador();
        assert.equal(sensitiveTab().classList.contains('is-hidden'),false,`${role} ve pestaña confidencial`);
        assert.equal(sensitivePanel().classList.contains('is-hidden'),false,`${role} ve panel confidencial`);
        assert.equal(doc.querySelector('#btnConfidentialData').classList.contains('is-hidden'),false,`${role} ve Excel confidencial`);
        assert.equal(doc.querySelector('#btnWorkerTemplate').classList.contains('is-hidden'),false);
        assert.equal(doc.querySelector('#btnImportWorkers').classList.contains('is-hidden'),false);
        assert.equal(doc.querySelector('#btnExportWorkers').classList.contains('is-hidden'),false);
    }
    w.AGENDA_SCOPE={role:'admin_sala',sedeId:1,turnoId:1};
    w.aplicarPerfilAgenda();
    w.configurarTabsTrabajador();
    assert.equal(sensitiveTab().classList.contains('is-hidden'),true,'admin_sala no ve pestaña confidencial');
    assert.equal(sensitivePanel().classList.contains('is-hidden'),true);
    assert.equal(doc.querySelector('#btnConfidentialData').classList.contains('is-hidden'),true,'admin_sala no ve Excel confidencial');
    assert.equal(doc.querySelector('#btnWorkerTemplate').classList.contains('is-hidden'),false);
    assert.equal(doc.querySelector('#btnImportWorkers').classList.contains('is-hidden'),false);
    assert.equal(doc.querySelector('#btnExportWorkers').classList.contains('is-hidden'),false);
    // Molde Excel abre selector: Admin General y RR. HH. pueden elegir esencial o confidencial; admin de sede solo esencial.
    w.URL.createObjectURL=()=> 'blob:molde';
    w.URL.revokeObjectURL=()=>{};
    w.HTMLAnchorElement.prototype.click=function(){};
    w.fetch=async(url,options={})=>{
        calls.push({url,options});
        return {ok:true,headers:{get:()=> 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'},blob:async()=>new w.Blob(['x']),json:async()=>({})};
    };
    for(const role of ['admin_general','rrhh']) {
        w.AGENDA_SCOPE={role,sedeId:1,turnoId:1};
        const pending=w.elegirMoldeTrabajadores();
        await tick();
        const options=[...doc.querySelectorAll('.horarios-dialog [name=molde] option')].map(o=>o.value);
        assert.deepEqual(options,['esencial','confidencial'],`${role} elige molde confidencial`);
        doc.querySelector('.horarios-dialog [name=molde]').value='confidencial';
        doc.querySelector('.horarios-dialog form').dispatchEvent(new w.Event('submit',{bubbles:true,cancelable:true}));
        await pending; await new Promise(r=>setTimeout(r,0));
        assert.ok(calls.some(c=>c.url==='/api/horarios/molde-confidenciales'),`${role} descarga molde confidencial`);
    }
    w.AGENDA_SCOPE={role:'admin_sala',sedeId:1,turnoId:1};
    const pendingLocal=w.elegirMoldeTrabajadores();
    await tick();
    const localOptions=[...doc.querySelectorAll('.horarios-dialog [name=molde] option')].map(o=>o.value);
    assert.deepEqual(localOptions,['esencial'],'admin_sala solo ve molde esencial');
    doc.querySelector('.horarios-dialog form').dispatchEvent(new w.Event('submit',{bubbles:true,cancelable:true}));
    await pendingLocal; await new Promise(r=>setTimeout(r,0));
    assert.ok(calls.some(c=>c.url==='/api/horarios/molde-trabajadores'),'admin_sala descarga molde esencial');
    w.AGENDA_SCOPE={role:'admin_general'};
    // Session expiry yields a useful message rather than a JSON parser error.
    w.fetch=async()=>({ok:false,redirected:true,headers:{get:()=> 'text/html'}});
    await assert.rejects(()=>w.horariosJson('/api/asistencia/marcaciones'),/sesión/);
    console.log('Personal UI: attendance action + CSRF, one-click inbox, profile, role tabs and 3 calendar views: OK');
    clearTimeout(timeout);w.close();
})().catch(error=>{console.error(error);clearTimeout(timeout);w.close();process.exitCode=1;});
