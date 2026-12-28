/* Perfil y calendario individual; todas las mutaciones se validan en servidor. */
async function abrirPerfilPersonal(id) {
    try {
        const profile = await horariosJson(`/api/horarios/trabajadores/${id}/perfil`);
        const w = profile.trabajador;
        document.querySelector('#workerProfileModal')?.remove();
        const modal = document.createElement('dialog');
        modal.id = 'workerProfileModal';
        modal.className = 'personal-profile';
        modal.setAttribute('aria-labelledby', 'personalProfileTitle');
        const safe = escaparHTML;
        const fotoOficial = String(w.fotoOficial || '').trim();
        const site = obtenerSede(w.sedeId);
        const shift = obtenerTurno(w.turnoId);
        const puesto = obtenerColeccion('subareas').find(p => String(p.id) === String(w.subareaId))?.nombre;
        const cargo = obtenerNombresCargos({...w, cargos: w.cargos || []}) || puesto || 'Sin cargo';
        const estado = String(w.estado || 'activo');
        const estadoLabel = estado.charAt(0).toUpperCase() + estado.slice(1);
        const sedeTurno = [site?.nombre, shift?.nombre ? `Turno ${shift.nombre}` : ''].filter(Boolean).join(' · ') || 'Sin sede';
        const MESES = ['Enero','Febrero','Marzo','Abril','Mayo','Junio','Julio','Agosto','Septiembre','Octubre','Noviembre','Diciembre'];
        const mesBase = new Date(profile.hoy + 'T12:00:00');
        const mesLabel = `${MESES[mesBase.getMonth()]} ${mesBase.getFullYear()}`;
        const detail = (icon, label, value) => `<div class="personal-detail"><dt><i class="fa-solid ${icon}" aria-hidden="true"></i>${safe(label)}</dt><dd>${safe(value || 'Sin registrar')}</dd></div>`;
        const estadoHoyMeta = estadoHoy => {
            const source = estadoHoy && typeof estadoHoy === 'object' ? estadoHoy : {};
            const map = {
                en_descanso: { label: 'En descanso', color: '#e5ebf1', icon: 'fa-bed' },
                permiso: { label: 'Permiso', color: '#dbeafe', icon: 'fa-file-lines' },
                vacaciones: { label: 'Vacaciones', color: '#ede9fe', icon: 'fa-umbrella-beach' },
                trabajando: { label: 'Trabajando', color: '#d8f5e3', icon: 'fa-user-check' },
                aun_no_llega: { label: 'Aún no llega', color: '#fef3c7', icon: 'fa-hourglass-half' },
            };
            const key = map[source.code] ? source.code : 'aun_no_llega';
            const base = map[key];
            return { code: key, label: source.label || base.label, color: source.color || base.color, icon: base.icon, plan: source.plan || 'trabaja', marcado: Boolean(source.marcado) };
        };
        const estadoHoyInner = estadoHoy => {
            const meta = estadoHoyMeta(estadoHoy);
            return `<i class="fa-solid ${meta.icon}" aria-hidden="true"></i><span>${safe(meta.label)}</span>`;
        };
        const estadoHoyStyle = estadoHoy => `--estado-bg:${estadoHoyMeta(estadoHoy).color}`;
        const estadoHoyClass = (estadoHoy, extra = '') => {
            const meta = estadoHoyMeta(estadoHoy);
            return `personal-estado-hoy tone-${meta.code}${extra ? ' ' + extra : ''}`;
        };
        const inicialHoy = profile.estado_hoy || { code: 'aun_no_llega' };
        const applyEstadoHoy = estadoHoy => {
            const meta = estadoHoyMeta(estadoHoy);
            modal.querySelectorAll('[data-estado-hoy]').forEach(element => {
                element.className = estadoHoyClass(estadoHoy, element.dataset.estadoHoy === 'kpi' ? 'personal-estado-hoy-kpi' : '');
                element.style.setProperty('--estado-bg', meta.color);
                element.dataset.estadoCode = meta.code;
                element.innerHTML = estadoHoyInner(estadoHoy);
            });
            modal.querySelectorAll('[data-estado-hoy-sub]').forEach(element => {
                element.textContent = meta.code === 'aun_no_llega' ? 'Hoy · sin marcación aún'
                    : meta.code === 'trabajando' ? 'Hoy · asistencia registrada'
                    : meta.code === 'en_descanso' ? 'Hoy · día de descanso'
                    : `Hoy · ${meta.label.toLowerCase()}`;
            });
        };
        const puedeEditarAsignacion = profile.puede_asignar ?? profile.puede_editar;
        const puedeCambiarSedeDirecto = profile.puede_cambiar_sede_directo ?? profile.puede_editar;
        const puedeSolicitarTraslado = profile.puede_solicitar_traslado ?? false;
        const descansoOptions = [['', 'Sin asignar'], ...NOMBRES_DIAS.map((d, i) => [i, d])]
            .map(([value, label]) => `<option value="${safe(String(value))}" ${String(w.diaDescanso ?? '') === String(value) ? 'selected' : ''}>${safe(label)}</option>`).join('');
        const sedesActivas = obtenerSedes().filter(s => s.estado === 'activo');
        const sedeOptions = sedesActivas
            .map(s => `<option value="${safe(String(s.id))}" ${String(w.sedeId) === String(s.id) ? 'selected' : ''}>${safe(s.nombre)}</option>`).join('');
        const otherSites = sedesActivas.filter(s => String(s.id) !== String(w.sedeId));
        const turnoOptions = obtenerTurnos().filter(t => t.estado === 'activo')
            .map(t => `<option value="${safe(String(t.id))}" ${String(w.turnoId) === String(t.id) ? 'selected' : ''}>${safe(t.nombre)}</option>`).join('');
        const hrAssignment = `<form class="personal-assignment-form" data-assignment-form>
                <label><span>Días de descanso</span><select name="diaDescanso" aria-label="Día de descanso">${descansoOptions}</select></label>
                <label><span>Nueva sede</span><select name="sedeId" aria-label="Sede">${sedeOptions}</select></label>
                <label><span>Turno</span><select name="turnoId" aria-label="Turno">${turnoOptions}</select></label>
                <label><span>Fecha de vigencia</span><input type="date" name="fecha" value="${safe(profile.hoy)}"></label>
                <label class="personal-assignment-motivo"><span>Motivo del cambio</span><input type="text" name="motivo" placeholder="Ej.: rotación de sede por cobertura" autocomplete="off"></label>
                <div class="personal-assignment-actions"><span class="personal-assignment-status" data-assignment-status role="status"></span><button type="submit" class="personal-btn-save"><i class="fa-solid fa-floppy-disk" aria-hidden="true"></i> Guardar asignación</button></div>
              </form>`;
        const directAssignment = `<form class="personal-assignment-form personal-assignment-direct" data-assignment-form>
                <label><span>Días de descanso</span><select name="diaDescanso" aria-label="Día de descanso">${descansoOptions}</select></label>
                <label><span>Turno</span><select name="turnoId" aria-label="Turno">${turnoOptions}</select></label>
                <input type="hidden" name="sedeId" value="${safe(String(w.sedeId))}">
                <div class="personal-assignment-actions"><span class="personal-assignment-status" data-assignment-status role="status"></span><button type="submit" class="personal-btn-save"><i class="fa-solid fa-floppy-disk" aria-hidden="true"></i> Guardar turno y descanso</button></div>
              </form>
              <p class="personal-assignment-hint"><i class="fa-solid fa-bolt" aria-hidden="true"></i> El turno y los días de descanso se guardan y aplican al instante. El cambio de sede requiere aprobación de RR. HH. / Admin General.</p>`;
        const transferFormHTML = () => {
            if (!otherSites.length) return '<p class="personal-muted">No hay otra sede activa disponible para solicitar el traslado.</p>';
            const options = otherSites.map(s => `<option value="${safe(String(s.id))}">${safe(s.nombre)}</option>`).join('');
            return `<form class="personal-assignment-form personal-transfer-form" data-transfer-form>
                <label><span>Sede de destino</span><select name="sedeId" aria-label="Sede de destino">${options}</select></label>
                <label class="personal-assignment-motivo"><span>Motivo del traslado</span><input type="text" name="motivo" placeholder="Ej.: necesidad operativa en otra sede" autocomplete="off"></label>
                <div class="personal-assignment-actions"><span class="personal-assignment-status" data-transfer-status role="status"></span><button type="submit" class="personal-btn-save"><i class="fa-solid fa-paper-plane" aria-hidden="true"></i> Solicitar traslado</button></div>
              </form>`;
        };
        const transferTimelineHTML = traslado => {
            if (!traslado) return '';
            const stepIcons = { done: 'fa-circle-check', current: 'fa-circle-half-stroke', pending: 'fa-circle', rejected: 'fa-circle-xmark' };
            const pasos = traslado.pasos?.length ? traslado.pasos : [
                { key: 'en_proceso', label: 'En proceso', state: 'current' },
                { key: 'visto', label: 'Visto', state: 'pending' },
                { key: 'resolucion', label: 'Aprobado / Rechazado', state: 'pending' },
            ];
            const steps = pasos.map((paso, index) => `<li class="personal-transfer-step is-${safe(paso.state || 'pending')}" data-step="${safe(paso.key || index)}"><span class="personal-transfer-dot" aria-hidden="true"><i class="fa-solid ${stepIcons[paso.state] || stepIcons.pending}"></i></span><span class="personal-transfer-step-copy"><em>${index + 1}.</em> ${safe(paso.label || '')}</span></li>`).join('<li class="personal-transfer-arrow" aria-hidden="true"><i class="fa-solid fa-arrow-right"></i></li>');
            const reviewer = traslado.revisado_rol || (traslado.revisado_por ? 'RR. HH. / Admin General' : '');
            const meta = reviewer ? `<p class="personal-transfer-meta"><i class="fa-solid fa-user-shield" aria-hidden="true"></i>${safe(reviewer)} · ${safe(traslado.estado || '')}${traslado.motivo_resolucion ? ' · ' + safe(traslado.motivo_resolucion) : ''}</p>` : '';
            const pendiente = ['Borrador', 'Enviada', 'Observada'].includes(String(traslado.estado || ''));
            const note = pendiente ? `<p class="personal-transfer-note"><i class="fa-solid fa-hourglass-half" aria-hidden="true"></i> Solicitud enviada a RR. HH. / Admin General. El traslado se aplicará al ser aprobado.</p>` : '';
            return `<div class="personal-transfer-timeline" data-transfer-timeline>
                <p class="personal-transfer-head"><i class="fa-solid fa-location-arrow" aria-hidden="true"></i> Traslado de sede: ${safe(traslado.sede_origen || 'Sede actual')} <i class="fa-solid fa-arrow-right" aria-hidden="true"></i> ${safe(traslado.sede_destino || 'Nueva sede')}</p>
                <ol class="personal-transfer-steps" aria-label="Línea de tiempo del traslado">${steps}</ol>
                ${note}${meta}
              </div>`;
        };
        const transferSlotContent = traslado => {
            if (!puedeEditarAsignacion && !puedeSolicitarTraslado) return transferTimelineHTML(traslado);
            if (!traslado) return puedeSolicitarTraslado ? transferFormHTML() : '';
            const pendiente = ['Borrador', 'Enviada', 'Observada'].includes(String(traslado.estado || ''));
            const timeline = transferTimelineHTML(traslado);
            return puedeSolicitarTraslado && !pendiente ? timeline + transferFormHTML() : timeline;
        };
        const transferBlock = puedeSolicitarTraslado
            ? `<div class="personal-transfer-block" data-transfer-block>
                <h4><i class="fa-solid fa-location-arrow" aria-hidden="true"></i> Cambio de sede <span class="personal-transfer-tag">Con aprobación de RR. HH. / Admin General</span></h4>
                <div data-transfer-slot></div>
              </div>`
            : '';
        const assignment = puedeCambiarSedeDirecto
            ? `${hrAssignment}<div data-transfer-slot></div>`
            : puedeEditarAsignacion || puedeSolicitarTraslado
                ? `${directAssignment}${transferBlock}`
                : `<dl class="personal-details personal-details-compact">${detail('fa-building', 'Sede', site?.nombre)}${detail('fa-clock', 'Turno', shift?.nombre)}${detail('fa-bed', 'Descanso', NOMBRES_DIAS[w.diaDescanso] || 'Sin asignar')}</dl><p class="personal-muted">Solo RR. HH., Administración General o el administrador de tu sede puede editar la asignación.</p><div data-transfer-slot></div>`;
        const views = [['mes', 'Mensual', 'fa-calendar-days'], ['semana', 'Semanal', 'fa-calendar-week'], ['quincena', 'Quincenal', 'fa-calendar-alt']];
        modal.innerHTML = `<div class="personal-shell">
          <div class="personal-view-profile" data-profile-view>
            <nav class="personal-crumb"><button type="button" class="personal-back" data-close><i class="fa-solid fa-chevron-left" aria-hidden="true"></i> Volver a trabajadores</button></nav>
            <header class="personal-header">
              <div class="personal-heading"><h2 id="personalProfileTitle">Perfil del Trabajador</h2><p class="personal-subtitle"><i class="fa-solid fa-id-badge" aria-hidden="true"></i>${safe(nombreCompleto(w))} <span class="personal-dot">·</span> ${safe(cargo)}</p></div>
              <button type="button" class="personal-close" data-close aria-label="Cerrar perfil"><i class="fa-solid fa-xmark" aria-hidden="true"></i></button>
            </header>
            <div class="personal-columns">
              <div class="personal-left">
                <section class="personal-card personal-identity" style="--i:0">
                  <div class="personal-avatar-wrap">${fotoOficial ? `<img class="personal-avatar personal-avatar-photo" src="${safe(fotoOficial)}" alt="Foto oficial de ${safe(nombreCompleto(w))}" loading="lazy" decoding="async">` : `<div class="personal-avatar" aria-hidden="true">${safe(obtenerInicialesTrabajador(w))}</div>`}</div>
                  <h3>${safe(nombreCompleto(w))}</h3>
                  <p class="personal-role">${safe(cargo)}</p>
                  <span class="personal-chip"><i class="fa-solid fa-location-dot" aria-hidden="true"></i>${safe(sedeTurno)}</span>
                  <span class="personal-status ${estado === 'activo' ? 'is-active' : 'is-inactive'}"><i class="fa-solid fa-circle" aria-hidden="true"></i>${safe(estadoLabel)}</span>
                  <span class="${estadoHoyClass(inicialHoy)}" data-estado-hoy="badge" data-estado-code="${estadoHoyMeta(inicialHoy).code}" style="${estadoHoyStyle(inicialHoy)}">${estadoHoyInner(inicialHoy)}</span>
                  ${profile.puede_editar ? '<button type="button" class="personal-btn-gold" data-edit><i class="fa-solid fa-pen-to-square" aria-hidden="true"></i> Editar / Actualizar</button>' : ''}
                  ${profile.puede_editar_foto_real === true ? `<div class="personal-photo-control" data-photo-control><input type="file" accept="image/jpeg,image/png,image/webp" data-photo-input hidden><button type="button" class="personal-btn-outline" data-photo-upload><i class="fa-solid fa-camera" aria-hidden="true"></i> Subir / editar foto real</button><span class="personal-photo-status" data-photo-status role="status" aria-live="polite"></span></div>` : ''}
                </section>
                <section class="personal-card personal-info" style="--i:1">
                  <h3><i class="fa-solid fa-address-card" aria-hidden="true"></i> Información general</h3>
                  <dl class="personal-details">
                    ${detail('fa-id-card', 'DNI', w.dni)}
                    ${detail('fa-calendar-days', 'Fecha de ingreso', w.fechaIngreso)}
                    ${detail('fa-phone', 'Teléfono', w.telefono)}
                    ${detail('fa-envelope', 'Correo', w.email || w.correoPersonal)}
                    ${detail('fa-location-dot', 'Dirección', w.direccion)}
                    ${detail('fa-clock', 'Tipo de jornada', w.tipoJornada || (w.jornadaSemanalHoras ? w.jornadaSemanalHoras + ' h semanales' : ''))}
                    ${detail('fa-file-contract', 'Estado', estadoLabel)}
                  </dl>
                </section>
              </div>
              <div class="personal-right">
                <div class="personal-kpis">
                  <section class="personal-card personal-kpi kpi-hoy" style="--i:2"><small>Estado de hoy <i class="fa-solid fa-tower-broadcast" aria-hidden="true"></i></small><strong class="${estadoHoyClass(inicialHoy, 'personal-estado-hoy-kpi')}" data-estado-hoy="kpi" data-estado-code="${estadoHoyMeta(inicialHoy).code}" style="${estadoHoyStyle(inicialHoy)}">${estadoHoyInner(inicialHoy)}</strong><span class="personal-kpi-sub" data-estado-hoy-sub>Hoy · en vivo</span></section>
                  <section class="personal-card personal-kpi" style="--i:3"><small>Sede base <i class="fa-solid fa-location-dot" aria-hidden="true"></i></small><strong>${safe(site?.nombre || 'Sin sede')}</strong><span class="personal-kpi-sub">${safe(shift?.nombre ? 'Turno ' + shift.nombre : 'Sin turno')}</span></section>
                  <section class="personal-card personal-kpi" style="--i:4"><small>Resumen del mes <i class="fa-solid fa-clock" aria-hidden="true"></i></small><strong data-kpi>Cargando…</strong><span class="personal-kpi-sub">${safe(mesLabel)}</span></section>
                </div>
                <section class="personal-card personal-assignment" style="--i:6">
                  <h3><i class="fa-solid fa-sliders" aria-hidden="true"></i> Asignación laboral</h3>
                  ${assignment}
                </section>
                <section class="personal-card personal-confidential" style="--i:7">
                  <span class="personal-lock" aria-hidden="true"><i class="fa-solid fa-lock"></i></span>
                  <div class="personal-confidential-copy">
                    <h3>Datos confidenciales / Información bancaria</h3>
                    <p>Información sensible (cuentas bancarias, remuneración, pensión).</p>
                    ${profile.puede_confidenciales ? '<button type="button" class="personal-btn-outline" data-private><i class="fa-solid fa-lock" aria-hidden="true"></i> Ver / Editar datos confidenciales</button>' : '<p class="personal-muted">Acceso exclusivo de Administración General y RR. HH. No se incluyen en el Excel de datos esenciales.</p>'}
                  </div>
                </section>
                <button type="button" class="personal-schedule-button" data-schedule style="--i:8">
                  <span class="personal-schedule-icon" aria-hidden="true"><i class="fa-solid fa-calendar-days"></i></span>
                  <span class="personal-schedule-copy"><strong>Mi horario</strong><small>Ver programación, asistencia, descansos y horas trabajadas</small></span>
                  <i class="fa-solid fa-arrow-right personal-schedule-arrow" aria-hidden="true"></i>
                </button>
              </div>
            </div>
          </div>
          <section class="personal-calendar" hidden aria-label="Mi horario">
            <div class="personal-calendar-top">
              <button type="button" class="personal-back" data-back-profile><i class="fa-solid fa-arrow-left" aria-hidden="true"></i> Volver al perfil</button>
              <span class="personal-calendar-chip"><i class="fa-solid fa-user" aria-hidden="true"></i>${safe(nombreCompleto(w))} · ${safe(cargo)} · ${safe(sedeTurno)}</span>
            </div>
            <header class="personal-calendar-head">
              <h2>Mi horario <span class="personal-calendar-name">— ${safe(nombreCompleto(w))}</span></h2>
              <button type="button" class="personal-close" data-close aria-label="Cerrar horario"><i class="fa-solid fa-xmark" aria-hidden="true"></i></button>
            </header>
            <div class="personal-calendar-toolbar">
              <div class="personal-calendar-modes" role="group" aria-label="Vista del calendario">
                ${views.map(([key, label, icon]) => `<button type="button" class="personal-mode-btn" data-view="${key}" aria-pressed="${key === 'mes'}"><i class="fa-solid ${icon}" aria-hidden="true"></i>${label}</button>`).join('')}
              </div>
              <div class="personal-calendar-period">
                <button type="button" class="personal-nav-btn" data-prev aria-label="Período anterior"><i class="fa-solid fa-chevron-left" aria-hidden="true"></i></button>
                <h4 data-period></h4>
                <button type="button" class="personal-today-btn" data-today><i class="fa-solid fa-crosshairs" aria-hidden="true"></i>Hoy</button>
                <button type="button" class="personal-nav-btn" data-next aria-label="Período siguiente"><i class="fa-solid fa-chevron-right" aria-hidden="true"></i></button>
              </div>
              <div class="personal-calendar-stats" data-stats aria-live="polite"></div>
            </div>
            <div class="personal-calendar-grid" data-calendar role="list"></div>
            <div class="personal-calendar-legend" aria-label="Leyenda del calendario">
              <div class="personal-legend-group"><span class="personal-legend-title">Pasado <em>asistencia real</em></span>
                <span class="personal-legend-item"><i class="personal-legend-dot tone-ok"></i>Temprano</span>
                <span class="personal-legend-item"><i class="personal-legend-dot tone-tardanza"></i>Tardanza</span>
                <span class="personal-legend-item"><i class="personal-legend-dot tone-falta"></i>Falta</span>
                <span class="personal-legend-item"><i class="personal-legend-dot tone-descanso"></i>Descanso</span>
                <span class="personal-legend-item"><i class="personal-legend-dot tone-doblete"></i>Doblete</span>
                <span class="personal-legend-item"><i class="personal-legend-dot tone-apoyo"></i>Apoyo</span>
              </div>
              <div class="personal-legend-group personal-legend-today"><span class="personal-legend-title">Hoy <em>en vivo</em></span><span class="personal-legend-hoy"><i class="fa-solid fa-sun" aria-hidden="true"></i>Día actual</span></div>
              <div class="personal-legend-group"><span class="personal-legend-title">Futuro <em>planificación</em></span>
                <span class="personal-legend-item"><i class="personal-legend-ghost"></i>Trabajo programado</span>
                <span class="personal-legend-item"><i class="personal-legend-dot tone-vacaciones"></i>Vacaciones / Permiso</span>
              </div>
            </div>
          </section>
        </div>`;
        document.body.append(modal);
        let statusTimer;
        const close = () => { clearInterval(statusTimer); modal.close(); modal.remove(); };
        modal.querySelectorAll('[data-close]').forEach(button => button.addEventListener('click', close));
        modal.addEventListener('cancel', event => { event.preventDefault(); close(); });
        modal.querySelector('[data-edit]')?.addEventListener('click', () => { close(); abrirEditarTrabajador(id); });
        const photoInput = modal.querySelector('[data-photo-input]');
        const photoButton = modal.querySelector('[data-photo-upload]');
        const photoStatus = modal.querySelector('[data-photo-status]');
        photoButton?.addEventListener('click', () => photoInput?.click());
        photoInput?.addEventListener('change', async () => {
            const file = photoInput.files && photoInput.files[0];
            if (!file) return;
            const setPhotoStatus = (text, type = '') => {
                if (!photoStatus) return;
                photoStatus.textContent = text;
                photoStatus.className = `personal-photo-status${type ? ' ' + type : ''}`;
            };
            if (!/^image\/(jpeg|png|webp)$/i.test(file.type)) {
                setPhotoStatus('Formato no permitido. Usa JPG, PNG o WebP.', 'is-error');
                photoInput.value = '';
                return;
            }
            if (file.size > 8 * 1024 * 1024) {
                setPhotoStatus('La imagen supera el límite de 8 MB.', 'is-error');
                photoInput.value = '';
                return;
            }
            photoButton.disabled = true;
            setPhotoStatus('Subiendo foto real…');
            try {
                const body = new FormData();
                body.append('archivo', file);
                body.append('revision', profile.revision);
                const result = await horariosJson(`/api/horarios/trabajadores/${id}/foto-real`, { method: 'POST', body });
                profile.revision = result.revision;
                w.fotoOficial = result.fotoOficial;
                const wrap = modal.querySelector('.personal-avatar-wrap');
                if (wrap) wrap.innerHTML = `<img class="personal-avatar personal-avatar-photo" src="${safe(result.fotoOficial)}" alt="Foto oficial de ${safe(nombreCompleto(w))}" loading="lazy" decoding="async">`;
                setPhotoStatus('Foto real actualizada.', 'is-ok');
                mostrarNotificacionHorarios('Foto real del trabajador actualizada', 'success');
                if (typeof sincronizarAgendaConServidor === 'function') await sincronizarAgendaConServidor();
                if (typeof renderizarTodo === 'function') renderizarTodo();
                if (typeof renderizarAgendaMatriz === 'function') renderizarAgendaMatriz();
            } catch (error) {
                setPhotoStatus(error.message || 'No se pudo actualizar la foto real.', 'is-error');
            } finally {
                photoButton.disabled = false;
                photoInput.value = '';
            }
        });
        modal.querySelector('[data-back-profile]')?.addEventListener('click', () => {
            modal.classList.remove('is-calendar');
            modal.querySelector('.personal-calendar').hidden = true;
            modal.querySelector('[data-profile-view]').hidden = false;
        });
        const assignmentForm = modal.querySelector('[data-assignment-form]');
        assignmentForm?.addEventListener('submit', async event => {
            event.preventDefault();
            const status = modal.querySelector('[data-assignment-status]');
            const values = Object.fromEntries(new FormData(assignmentForm).entries());
            const motiveField = assignmentForm.querySelector('[name="motivo"]');
            if (motiveField && !String(values.motivo || '').trim()) {
                status.textContent = 'Indica el motivo del cambio.';
                status.className = 'personal-assignment-status is-error';
                motiveField.focus();
                return;
            }
            const button = assignmentForm.querySelector('button[type="submit"]');
            button.disabled = true;
            button.classList.add('is-loading');
            try {
                const result = await horariosJson(`/api/horarios/trabajadores/${id}/asignacion`, { method: 'PUT', headers: {'Content-Type':'application/json'}, body: JSON.stringify({...values, revision: profile.revision}) });
                profile.revision = result.revision;
                if (result.estado_hoy) { profile.estado_hoy = result.estado_hoy; applyEstadoHoy(result.estado_hoy); }
                await sincronizarAgendaConServidor();
                status.textContent = `Asignación guardada desde ${values.fecha || profile.hoy}.`;
                status.className = 'personal-assignment-status is-ok';
                mostrarNotificacionHorarios('Asignación laboral guardada', 'success');
            } catch (error) {
                status.textContent = error.message || 'No se pudo guardar la asignación.';
                status.className = 'personal-assignment-status is-error';
            } finally { button.disabled = false; button.classList.remove('is-loading'); }
        });
        const renderTransferSlot = traslado => {
            const slot = modal.querySelector('[data-transfer-slot]');
            if (!slot) return;
            slot.innerHTML = transferSlotContent(traslado);
            const form = slot.querySelector('[data-transfer-form]');
            form?.addEventListener('submit', async event => {
                event.preventDefault();
                const status = form.querySelector('[data-transfer-status]');
                const values = Object.fromEntries(new FormData(form).entries());
                if (!String(values.motivo || '').trim()) {
                    status.textContent = 'Indica el motivo del traslado.';
                    status.className = 'personal-assignment-status is-error';
                    form.querySelector('[name="motivo"]')?.focus();
                    return;
                }
                const button = form.querySelector('button[type="submit"]');
                button.disabled = true;
                button.classList.add('is-loading');
                try {
                    const result = await horariosJson(`/api/horarios/trabajadores/${id}/traslado`, { method: 'POST', headers: {'Content-Type':'application/json'}, body: JSON.stringify({ sedeId: values.sedeId, motivo: values.motivo, revision: profile.revision }) });
                    profile.revision = result.revision;
                    profile.traslado = result.traslado || result.solicitud || null;
                    renderTransferSlot(profile.traslado);
                    mostrarNotificacionHorarios('Solicitud de traslado enviada a RR. HH. / Admin General', 'success');
                } catch (error) {
                    status.textContent = error.message || 'No se pudo solicitar el traslado.';
                    status.className = 'personal-assignment-status is-error';
                    if (/traslado en proceso/i.test(String(error.message || ''))) refreshProfile();
                } finally { button.disabled = false; button.classList.remove('is-loading'); }
            });
        };
        renderTransferSlot(profile.traslado);
        let statusRefreshing = false;
        const refreshProfile = async () => {
            if (!modal.isConnected || statusRefreshing) return;
            statusRefreshing = true;
            try {
                const fresh = await horariosJson(`/api/horarios/trabajadores/${id}/perfil`);
                if (!modal.isConnected) return;
                profile.revision = fresh.revision;
                if (fresh.estado_hoy) { profile.estado_hoy = fresh.estado_hoy; applyEstadoHoy(fresh.estado_hoy); }
                const signature = item => item ? `${item.id_solicitud}|${item.estado}|${item.revisado_rol || ''}|${item.sede_destino_id || ''}` : '';
                if (signature(fresh.traslado) !== signature(profile.traslado)) {
                    profile.traslado = fresh.traslado || null;
                    renderTransferSlot(profile.traslado);
                }
            } catch (error) { /* el estado se reintenta en el siguiente ciclo */ }
            finally { statusRefreshing = false; }
        };
        statusTimer = setInterval(refreshProfile, 15000);
        modal.querySelector('[data-private]')?.addEventListener('click', async () => {
            try {
                const result = await horariosJson(`/api/horarios/trabajadores/${id}/confidenciales`);
                modal.close();
                await abrirDialogoHorarios({ titulo: 'Datos confidenciales', texto: 'Acceso validado en servidor. Estos datos no forman parte del Excel de datos esenciales.', campos: [['banco','Banco'],['numeroCuenta','Número de cuenta'],['cci','CCI'],['pension','Pensión'],['sueldo','Sueldo'],['cts','CTS']].map(([nombre,label]) => ({nombre, label, valor: result.datos[nombre] || ''})), guardar: async values => {
                    const saved = await horariosJson(`/api/horarios/trabajadores/${id}/confidenciales`, { method:'PUT', headers:{'Content-Type':'application/json'}, body:JSON.stringify({...values, revision:result.revision}) });
                    profile.revision = saved.revision;
                    mostrarNotificacionHorarios('Datos confidenciales guardados', 'success');
                }});
            } catch (error) { mostrarNotificacionHorarios(error.message, 'error'); }
            if (modal.isConnected && !modal.open) modal.showModal();
        });
        let selected = new Date(profile.hoy + 'T12:00:00'), mode = 'mes', sequence = 0, liveTimer;
        const range = () => {
            let start, end;
            if (mode === 'mes') { start = new Date(selected.getFullYear(),selected.getMonth(),1); end = new Date(selected.getFullYear(),selected.getMonth()+1,0); }
            else if (mode === 'semana') { start = obtenerInicioSemana(selected); end = new Date(start); end.setDate(start.getDate()+6); }
            else { start = new Date(selected.getFullYear(),selected.getMonth(),selected.getDate() <= 15 ? 1 : 16); end = new Date(selected.getFullYear(),selected.getMonth()+(selected.getDate() <= 15 ? 0 : 1),selected.getDate() <= 15 ? 15 : 0); }
            return {desde:formatearFechaISO(start), hasta:formatearFechaISO(end)};
        };
        const periodLabel = () => {
            if (mode === 'mes') return `${MESES[selected.getMonth()]} ${selected.getFullYear()}`;
            const span = range(), start = new Date(span.desde + 'T12:00:00'), end = new Date(span.hasta + 'T12:00:00');
            const short = date => `${date.getDate()} ${MESES[date.getMonth()].slice(0,3).toLowerCase()}`;
            return `${short(start)} — ${short(end)} ${end.getFullYear()}`;
        };
        const ICONS = { ok: 'fa-solid fa-circle-check', tardanza: 'fa-solid fa-clock', falta: 'fa-solid fa-circle-xmark', sinmarca: 'fa-solid fa-circle-minus', incompleto: 'fa-solid fa-triangle-exclamation', descanso: 'fa-solid fa-bed', vacaciones: 'fa-solid fa-umbrella-beach', permiso: 'fa-solid fa-file-lines', doblete: 'fa-solid fa-bolt', apoyo: 'fa-solid fa-right-left', curso: 'fa-solid fa-hourglass-half', futuro: 'fa-regular fa-circle' };
        const PLAN_LABEL = { trabaja: 'Trabajo', descanso: 'Descanso', vacaciones: 'Vacaciones', permiso: 'Permiso', doblete: 'Doblete', apoyo: 'Apoyo' };
        const toneFor = d => {
            const text = String(d.estado || ''), plan = d.plan || 'trabaja';
            if (d.temporal === 'futuro') {
                if (plan === 'descanso') return 'descanso';
                if (plan === 'vacaciones') return 'vacaciones';
                if (plan === 'permiso') return 'permiso';
                if (plan === 'apoyo') return 'apoyo';
                if (plan === 'doblete') return 'doblete';
                return 'futuro';
            }
            if (text.startsWith('Faltó')) return 'falta';
            if (text.startsWith('Sin marcación')) return 'sinmarca';
            if (plan === 'apoyo' || text.includes('Apoyo')) return 'apoyo';
            if (plan === 'doblete' || text.includes('Doblete')) return 'doblete';
            if (text.startsWith('Tarde') || text.startsWith('Tolerancia')) return 'tardanza';
            if (text.startsWith('Marca incompleta')) return 'incompleto';
            if (text.startsWith('En curso')) return 'curso';
            if (text.startsWith('Descanso')) return 'descanso';
            if (text.startsWith('Vacaciones')) return 'vacaciones';
            if (text.startsWith('Permiso')) return 'permiso';
            return 'ok';
        };
        const resultFor = d => {
            const base = String(d.estado || '').split(' · ')[0];
            const minutes = Number(d.tardanza) > 0 ? ` (${Number(d.tardanza)}m)` : '';
            const map = { 'Temprano': 'Temprano', 'Tolerancia': `Tolerancia${minutes}`, 'Tarde': `Tardanza${minutes}`, 'Faltó': 'Faltó', 'Sin marcación': 'Sin marcación', 'Marca incompleta': 'Marca incompleta', 'En curso': 'En curso' };
            return map[base] || '';
        };
        const formatHours = value => String(value || '').replace('–', ' – ');
        const dayCell = (d, index) => {
            const tone = toneFor(d), future = d.temporal === 'futuro', plan = d.plan || 'trabaja';
            const rest = ['descanso', 'vacaciones', 'permiso'].includes(plan);
            const title = `${PLAN_LABEL[plan] || d.estado || 'Trabajo'}${!rest && d.turno ? ' · ' + d.turno : ''}`;
            const secondary = future ? formatHours(d.horas) : (formatHours(d.horas) || (rest && d.turno ? d.turno : ''));
            const result = future ? '' : resultFor(d);
            return `<article role="listitem" class="personal-calendar-day ${safe(d.temporal)} tone-${tone}" style="--i:${index}">
              <header class="personal-day-head"><time datetime="${safe(d.fecha)}">${Number(String(d.fecha).slice(8))}</time>${d.temporal === 'hoy' ? '<span class="personal-day-hoy"><i class="fa-solid fa-sun" aria-hidden="true"></i> HOY</span>' : `<i class="${ICONS[tone] || ICONS.futuro} personal-day-icon" aria-hidden="true"></i>`}</header>
              <div class="personal-day-body">
                ${future ? '<em class="personal-day-programado"><i class="fa-regular fa-clock" aria-hidden="true"></i>Programado</em>' : ''}
                <strong class="personal-day-title">${safe(title)}</strong>
                ${secondary ? `<small class="personal-day-hours">${safe(secondary)}</small>` : ''}
                ${result ? `<span class="personal-day-pill ${tone === 'curso' ? 'is-live' : ''}"><i class="${ICONS[tone] || ICONS.ok}" aria-hidden="true"></i>${safe(result)}</span>` : ''}
              </div>
            </article>`;
        };
        const updateStats = dias => {
            const stats = modal.querySelector('[data-stats]');
            if (!stats) return;
            const asist = dias.filter(d => d.marcado === true || (d.marcado === undefined && d.temporal !== 'futuro' && d.horas && d.horas !== '—–—')).length;
            const tard = dias.filter(d => Number(d.tardanza) > 0).length;
            const desc = dias.filter(d => d.plan === 'descanso').length;
            const minutes = dias.reduce((sum, d) => sum + Number(d.efectivas || 0), 0);
            const worked = minutes >= 60 ? `${Math.round(minutes / 60)} h` : `${minutes} min`;
            stats.innerHTML = [['fa-user-check', 'Asistencias', asist], ['fa-clock', 'Tardanzas', tard], ['fa-bed', 'Descansos', desc], ['fa-hourglass-half', 'Horas trabajadas', worked]]
                .map(([icon, label, value]) => `<span class="personal-stat"><i class="fa-solid ${icon}" aria-hidden="true"></i>${label}: <b>${value}</b></span>`).join('');
        };
        const render = async () => {
            const seq = ++sequence, dates = range(), grid = modal.querySelector('[data-calendar]');
            modal.querySelector('[data-period]').textContent = periodLabel();
            modal.querySelectorAll('[data-view]').forEach(b => b.setAttribute('aria-pressed', String(b.dataset.view === mode)));
            grid.setAttribute('aria-busy','true');
            try {
                const data = await horariosJson(`/api/horarios/trabajadores/${id}/calendario?`+new URLSearchParams(dates));
                if (seq !== sequence || !modal.isConnected) return;
                const dias = data.dias || [];
                const offset = (new Date(dates.desde+'T12:00:00').getDay()+6)%7;
                updateStats(dias);
                grid.innerHTML = ['Lun','Mar','Mié','Jue','Vie','Sáb','Dom'].map(d=>`<div class="personal-weekday">${d}</div>`).join('') + '<div class="personal-calendar-empty" aria-hidden="true"></div>'.repeat(offset) + dias.map(dayCell).join('');
            } catch(error) { if(seq === sequence) grid.textContent = error.message; }
            finally { if(seq === sequence) grid.removeAttribute('aria-busy'); }
        };
        const openCalendar = () => {
            modal.classList.add('is-calendar');
            modal.querySelector('[data-profile-view]').hidden = true;
            modal.querySelector('.personal-calendar').hidden = false;
            render();
            if (typeof modal.scrollTo === 'function') modal.scrollTo({ top: 0, behavior: 'smooth' });
        };
        modal.querySelector('[data-schedule]').addEventListener('click', openCalendar);
        modal.querySelectorAll('[data-view]').forEach(b=>b.addEventListener('click',()=>{ mode=b.dataset.view; render(); }));
        const move = n => { if(mode === 'mes') {selected.setDate(1); selected.setMonth(selected.getMonth()+n);} else if(mode === 'semana') selected.setDate(selected.getDate()+7*n); else if(n>0) selected = selected.getDate()<=15 ? new Date(selected.getFullYear(),selected.getMonth(),16) : new Date(selected.getFullYear(),selected.getMonth()+1,1); else selected = selected.getDate()>15 ? new Date(selected.getFullYear(),selected.getMonth(),1) : new Date(selected.getFullYear(),selected.getMonth()-1,16); render(); };
        modal.querySelector('[data-prev]').addEventListener('click',()=>move(-1));
        modal.querySelector('[data-next]').addEventListener('click',()=>move(1));
        modal.querySelector('[data-today]').addEventListener('click',()=>{selected=new Date(profile.hoy+'T12:00:00');render();});
        liveTimer = setInterval(()=>{ if(!modal.isConnected) clearInterval(liveTimer); else if(modal.open && !modal.querySelector('.personal-calendar').hidden) render(); },30000);
        modal.addEventListener('close',()=>{ if(!modal.isConnected) clearInterval(liveTimer); });
        modal.showModal();
        const month = {desde:profile.hoy.slice(0,8)+'01', hasta:profile.hoy};
        horariosJson(`/api/horarios/trabajadores/${id}/calendario?`+new URLSearchParams(month)).then(data=>{
            const dias = data.dias || [];
            const asist = dias.filter(d => d.marcado === true || (d.marcado === undefined && d.horas && d.horas !== '—–—')).length;
            const tard = dias.filter(d => Number(d.tardanza) > 0).length;
            const faltas = dias.filter(d => String(d.estado || '').startsWith('Faltó') || String(d.estado || '').startsWith('Sin marcación')).length;
            modal.querySelector('[data-kpi]').textContent = `${asist} Asist. · ${tard} Tard. · ${faltas} Faltas`;
        }).catch(()=>{modal.querySelector('[data-kpi]').textContent='Resumen no disponible';});
    } catch(error) { mostrarNotificacionHorarios(error.message, 'error'); }
}
