/* Panel flotante "Cubrir falta": personal compatible y disponible de otras sedes. */
(function () {
    'use strict';

    const MESES_CORTOS = ['Ene', 'Feb', 'Mar', 'Abr', 'May', 'Jun', 'Jul', 'Ago', 'Sep', 'Oct', 'Nov', 'Dic'];

    function esc(value) {
        return String(value == null ? '' : value)
            .replace(/&/g, '&amp;')
            .replace(/</g, '&lt;')
            .replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;')
            .replace(/'/g, '&#39;');
    }

    function fechaVisible(iso) {
        const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(String(iso || ''));
        if (!match) return String(iso || '');
        const mes = MESES_CORTOS[Number(match[2]) - 1] || match[2];
        return `${match[3]} ${mes} ${match[1]}`;
    }

    function iniciales(candidato) {
        const explicit = String(candidato?.iniciales || '').trim();
        if (explicit) return explicit.toUpperCase().slice(0, 2);
        const nombre = [candidato?.nombre, candidato?.apellido].filter(Boolean).join(' ').trim();
        const parts = (nombre || candidato?.nombreCompleto || '').split(/\s+/).filter(Boolean);
        return (parts.slice(0, 2).map(part => part.charAt(0)).join('') || '?').toUpperCase();
    }

    async function peticion(url, options = {}) {
        const headers = new Headers(options.headers || {});
        const token = document.querySelector('meta[name="csrf-token"]')?.content || window.CSRF_TOKEN;
        if (token) headers.set('X-CSRFToken', token);
        const response = await fetch(url, { credentials: 'same-origin', ...options, headers });
        const contentType = response.headers && typeof response.headers.get === 'function'
            ? (response.headers.get('content-type') || '')
            : '';
        if (response.redirected || !contentType.includes('application/json')) {
            throw new Error('La sesión venció o el servidor no devolvió JSON. Recarga e inicia sesión nuevamente.');
        }
        const data = await response.json();
        if (!response.ok) {
            const error = new Error(data.message || data.error || 'No se pudo completar la solicitud.');
            error.code = data.error || 'error';
            error.data = data;
            throw error;
        }
        return data;
    }

    function crearModal() {
        document.querySelector('#cubrirFaltaModal')?.remove();
        const modal = document.createElement('dialog');
        modal.id = 'cubrirFaltaModal';
        modal.className = 'cubrir-falta-dialog';
        modal.setAttribute('data-cubrir-falta-modal', '');
        modal.setAttribute('aria-labelledby', 'cubrirFaltaTitle');
        modal.innerHTML = `<div class="cubrir-falta-shell">
            <header class="cubrir-falta-head">
              <div class="cubrir-falta-heading">
                <span class="cubrir-falta-kicker"><i class="fa-solid fa-user-plus" aria-hidden="true"></i> Cobertura entre sedes</span>
                <h2 id="cubrirFaltaTitle">Cubrir falta</h2>
                <p class="cubrir-falta-subtitle" data-cubrir-subtitle></p>
              </div>
              <button type="button" class="cubrir-falta-close" data-cubrir-close aria-label="Cerrar panel de cobertura"><i class="fa-solid fa-xmark" aria-hidden="true"></i></button>
            </header>
            <div class="cubrir-falta-summary" data-cubrir-summary aria-live="polite"></div>
            <div class="cubrir-falta-body" data-cubrir-body></div>
        </div>`;
        document.body.append(modal);
        const cerrar = () => {
            try {
                if (typeof modal.close === 'function' && modal.open) {
                    modal.close();
                    modal.remove();
                    return;
                }
            } catch (_) { /* Si close no está disponible, se retira del DOM */ }
            modal.remove();
        };
        modal.querySelector('[data-cubrir-close]')?.addEventListener('click', cerrar);
        modal.addEventListener('cancel', event => { event.preventDefault(); cerrar(); });
        modal.addEventListener('click', event => { if (event.target === modal) cerrar(); });
        modal.addEventListener('close', () => modal.remove());
        if (typeof modal.showModal === 'function') {
            try { modal.showModal(); } catch (_) { modal.setAttribute('open', ''); }
        } else {
            modal.setAttribute('open', '');
        }
        return modal;
    }

    function actualizarCabecera(modal, info) {
        const faltan = Number(info.deficit) > 0 ? Number(info.deficit) : 1;
        modal.querySelector('#cubrirFaltaTitle').textContent = `Cubrir falta · ${info.puestoNombre || 'Puesto'}`;
        modal.querySelector('[data-cubrir-subtitle]').textContent =
            `${info.sedeNombre || 'Sede'} · ${fechaVisible(info.fecha)} · Falta ${faltan} persona(s)`;
        const chips = [];
        if (info.turno?.nombre) {
            const rango = info.turno.horaInicio || info.turno.horaFin
                ? ` · ${info.turno.horaInicio || '—'}–${info.turno.horaFin || '—'}`
                : '';
            chips.push(`<span class="cubrir-chip-info"><i class="fa-solid fa-clock" aria-hidden="true"></i>Turno ${esc(info.turno.nombre + rango)}</span>`);
        }
        if (info.total !== null && info.total !== undefined) {
            chips.push(`<span class="cubrir-chip-info"><i class="fa-solid fa-users" aria-hidden="true"></i>${Number(info.total)} candidato(s) de otras sedes</span>`);
        }
        chips.push('<span class="cubrir-chip-info is-soft"><i class="fa-solid fa-location-dot" aria-hidden="true"></i>Solo otras sedes</span>');
        modal.querySelector('[data-cubrir-summary]').innerHTML = chips.join('');
    }

    function tarjetaHTML(candidato) {
        const nombre = candidato.nombreCompleto || [candidato.nombre, candidato.apellido].filter(Boolean).join(' ') || 'Sin nombre';
        const foto = String(candidato.fotoOficial || '').trim();
        const avatar = foto
            ? `<span class="cubrir-avatar" data-cubrir-avatar><img class="cubrir-avatar-img" src="${esc(foto)}" alt="Foto oficial de ${esc(nombre)}" loading="lazy" decoding="async"></span>`
            : `<span class="cubrir-avatar cubrir-avatar-initials" data-cubrir-avatar aria-hidden="true">${esc(iniciales(candidato))}</span>`;
        const badgeCode = candidato.disponibilidadCodigo || candidato.disponibilidad?.code || 'en_descanso';
        const badgeLabel = candidato.disponibilidadLabel || candidato.disponibilidad?.label
            || (badgeCode === 'en_descanso' ? 'En descanso hoy' : 'Otro turno');
        const principal = String(candidato.cargoPrincipal || '').trim();
        const otros = (Array.isArray(candidato.otrosCargos) ? candidato.otrosCargos : [])
            .map(item => String(item || '').trim())
            .filter(item => item && item.toLowerCase() !== principal.toLowerCase());
        const turnoActual = candidato.turnoActual
            ? `<small class="cubrir-turno-actual">Turno actual: ${esc(candidato.turnoActual)}</small>`
            : '';
        const candidatoId = candidato.id ?? candidato.trabajadorId ?? '';
        return `<article class="cubrir-card ${badgeCode === 'en_descanso' ? 'is-descanso' : 'is-otro-turno'}" data-cubrir-candidato="${esc(String(candidatoId))}" data-cubrir-disponibilidad="${esc(badgeCode)}">
            <div class="cubrir-card-top">
              ${avatar}
              <div class="cubrir-card-copy">
                <strong class="cubrir-name">${esc(nombre)}</strong>
                <span class="cubrir-sede"><i class="fa-solid fa-location-dot" aria-hidden="true"></i>${esc(candidato.sedeOrigen || 'Otra sede')}</span>
                <span class="cubrir-badge ${badgeCode === 'en_descanso' ? 'is-descanso' : 'is-otro-turno'}">${esc(badgeLabel)}</span>
                ${turnoActual}
              </div>
            </div>
            <div class="cubrir-cargos">
              ${principal ? `<span class="cubrir-cargo-principal"><i class="fa-solid fa-briefcase" aria-hidden="true"></i>${esc(principal)}</span>` : ''}
              ${otros.length ? `<span class="cubrir-otros-label">Otros cargos compatibles</span><span class="cubrir-chips">${otros.map(item => `<span class="cubrir-chip">${esc(item)}</span>`).join('')}</span>` : ''}
            </div>
            <button type="button" class="cubrir-btn-solicitar" data-cubrir-solicitar data-candidato-id="${esc(String(candidatoId))}"><i class="fa-solid fa-paper-plane" aria-hidden="true"></i><span>Solicitar apoyo</span></button>
        </article>`;
    }

    function mostrarAviso(modal, mensaje, tipo = 'is-info') {
        const shell = modal.querySelector('.cubrir-falta-shell');
        let aviso = shell.querySelector('[data-cubrir-aviso]');
        if (!aviso) {
            aviso = document.createElement('p');
            aviso.setAttribute('data-cubrir-aviso', '');
            aviso.setAttribute('role', 'status');
            aviso.className = 'cubrir-falta-aviso';
            shell.insertBefore(aviso, modal.querySelector('[data-cubrir-body]'));
        }
        aviso.className = `cubrir-falta-aviso ${tipo}`;
        aviso.textContent = mensaje || '';
        aviso.hidden = !mensaje;
        return aviso;
    }

    async function solicitarApoyo(modal, button, contexto) {
        const candidatoId = button.dataset.candidatoId;
        if (!candidatoId) return;
        button.disabled = true;
        button.classList.add('is-loading');
        const label = button.querySelector('span');
        if (label) label.textContent = 'Enviando…';
        mostrarAviso(modal, '', 'is-info');
        try {
            const result = await peticion('/api/horarios/cubrir-falta/solicitar', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    trabajadorId: candidatoId,
                    puestoId: contexto.puestoId,
                    sedeId: contexto.sedeId,
                    turnoId: contexto.turnoId,
                    fecha: contexto.fecha,
                    deficit: contexto.deficit,
                    revision: contexto.revision
                })
            });
            const card = button.closest('[data-cubrir-candidato]');
            card?.classList.add('is-requested');
            button.classList.remove('is-loading');
            button.classList.add('is-sent');
            button.innerHTML = '<i class="fa-solid fa-circle-check" aria-hidden="true"></i><span>Solicitud enviada</span>';
            mostrarAviso(modal, `Solicitud de apoyo enviada a RR. HH. / Administración General (${result.estado || 'Enviada'}). Queda pendiente de aprobación.`, 'is-ok');
            if (typeof window.mostrarNotificacionHorarios === 'function') {
                window.mostrarNotificacionHorarios('Solicitud de apoyo enviada a RR. HH. / Admin General', 'success');
            }
            if (typeof window.cargarSolicitudes === 'function') {
                try { await window.cargarSolicitudes(); } catch (_) { /* La bandeja se actualiza al abrirla */ }
            }
        } catch (error) {
            if (error.code === 'pending_support') {
                const card = button.closest('[data-cubrir-candidato]');
                card?.classList.add('is-requested');
                button.classList.remove('is-loading');
                button.innerHTML = '<i class="fa-solid fa-hourglass-half" aria-hidden="true"></i><span>Solicitud pendiente</span>';
                mostrarAviso(modal, error.message || 'Ya existe una solicitud de apoyo pendiente para este trabajador en esa fecha.', 'is-error');
            } else {
                button.disabled = false;
                button.classList.remove('is-loading');
                button.innerHTML = '<i class="fa-solid fa-paper-plane" aria-hidden="true"></i><span>Solicitar apoyo</span>';
                mostrarAviso(modal, error.message || 'No se pudo solicitar el apoyo.', 'is-error');
            }
        }
    }

    window.abrirCubrirFalta = async function (params = {}) {
        const { puestoId, sedeId, fecha, turnoId } = params;
        const deficitInicial = Number(params.deficit) > 0 ? Number(params.deficit) : 0;
        const modal = crearModal();
        actualizarCabecera(modal, {
            puestoNombre: params.puestoNombre,
            sedeNombre: params.sedeNombre,
            fecha,
            deficit: deficitInicial,
            turno: null,
            total: null
        });
        const body = modal.querySelector('[data-cubrir-body]');
        if (!puestoId || !sedeId || !fecha || !turnoId) {
            body.innerHTML = `<div class="cubrir-empty is-error"><i class="fa-solid fa-triangle-exclamation" aria-hidden="true"></i><strong>No se pudo identificar el turno con déficit</strong><p>Selecciona un turno específico en la Agenda o vuelve a intentarlo.</p></div>`;
            return;
        }
        body.innerHTML = '<p class="cubrir-loading" role="status"><i class="fa-solid fa-spinner fa-spin" aria-hidden="true"></i> Buscando personal disponible de otras sedes…</p>';
        try {
            const query = new URLSearchParams({
                fecha: String(fecha),
                puestoId: String(puestoId),
                sedeId: String(sedeId),
                turnoId: String(turnoId),
                deficit: String(deficitInicial || 1)
            });
            const data = await peticion(`/api/horarios/cubrir-falta?${query.toString()}`);
            if (!modal.isConnected) return;
            const turno = data.turno || {};
            const info = {
                puestoNombre: data.puesto?.nombre || params.puestoNombre || 'Puesto',
                sedeNombre: data.sede?.nombre || params.sedeNombre || 'Sede',
                fecha: data.fecha || fecha,
                deficit: Number(data.deficit) > 0 ? Number(data.deficit) : deficitInicial,
                turno,
                total: Array.isArray(data.candidatos) ? data.candidatos.length : 0
            };
            actualizarCabecera(modal, info);
            const candidatos = Array.isArray(data.candidatos) ? data.candidatos : [];
            if (!candidatos.length) {
                body.innerHTML = `<div class="cubrir-empty"><i class="fa-solid fa-user-slash" aria-hidden="true"></i><strong>Sin personal disponible de otras sedes</strong><p>No hay trabajadores con cargo compatible en descanso u otro turno para esta fecha. Los trabajadores en Vacaciones, Permiso, de la misma sede o ya programados en este turno no se muestran.</p></div>`;
                return;
            }
            body.innerHTML = `<div class="cubrir-grid">${candidatos.map(tarjetaHTML).join('')}</div><p class="cubrir-footnote"><i class="fa-solid fa-lock" aria-hidden="true"></i> La solicitud queda pendiente de aprobación de RR. HH. / Administración General.</p>`;
            body.querySelectorAll('[data-cubrir-solicitar]').forEach(button => {
                button.addEventListener('click', () => solicitarApoyo(modal, button, {
                    puestoId: data.puesto?.id || puestoId,
                    sedeId: data.sede?.id || sedeId,
                    turnoId: turno.id || turnoId,
                    fecha: data.fecha || fecha,
                    deficit: info.deficit,
                    revision: data.revision
                }));
            });
        } catch (error) {
            if (!modal.isConnected) return;
            body.innerHTML = `<div class="cubrir-empty is-error"><i class="fa-solid fa-triangle-exclamation" aria-hidden="true"></i><strong>No se pudo cargar la cobertura</strong><p>${esc(error.message || 'Inténtalo nuevamente.')}</p></div>`;
        }
    };
})();
