/* Mi perfil (/perfil): avatar y contraseña propios; Perfil real y horario en solo lectura. */
(function () {
    'use strict';

    const MESES = ['Enero', 'Febrero', 'Marzo', 'Abril', 'Mayo', 'Junio', 'Julio', 'Agosto', 'Septiembre', 'Octubre', 'Noviembre', 'Diciembre'];
    const DIAS_CORTOS = ['Lun', 'Mar', 'Mié', 'Jue', 'Vie', 'Sáb', 'Dom'];
    const PLAN_LABEL = { trabaja: 'Trabajo', descanso: 'Descanso', vacaciones: 'Vacaciones', permiso: 'Permiso', doblete: 'Doblete', apoyo: 'Apoyo' };
    const ICONOS = {
        ok: 'check', tardanza: 'clock', falta: 'close', sinmarca: 'close', incompleto: 'alert-triangle',
        descanso: 'moon', vacaciones: 'sun', permiso: 'file', doblete: 'copy', apoyo: 'arrows',
        curso: 'clock', futuro: 'calendar'
    };

    const state = {
        root: null,
        initialized: false,
        data: null,
        hoy: '',
        selected: null,
        mode: 'mes',
        calendarOpen: false,
        sequence: 0
    };

    function esc(value) {
        return String(value == null ? '' : value)
            .replace(/&/g, '&amp;')
            .replace(/</g, '&lt;')
            .replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;')
            .replace(/'/g, '&#39;');
    }

    function icono(name) {
        return `<svg class="ui-icon" aria-hidden="true"><use href="#p29-icon-${name}"></use></svg>`;
    }

    function csrfToken() {
        return document.querySelector('meta[name="csrf-token"]')?.content || window.CSRF_TOKEN || '';
    }

    async function peticion(url, options = {}) {
        const headers = new Headers(options.headers || {});
        const token = csrfToken();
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

    function fechaLocal(date) {
        return `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, '0')}-${String(date.getDate()).padStart(2, '0')}`;
    }

    function inicioSemana(date) {
        const copy = new Date(date.getFullYear(), date.getMonth(), date.getDate());
        copy.setDate(copy.getDate() - ((copy.getDay() + 6) % 7));
        return copy;
    }

    function rangoActual() {
        const selected = state.selected || new Date((state.hoy || '2026-01-01') + 'T12:00:00');
        let start;
        let end;
        if (state.mode === 'mes') {
            start = new Date(selected.getFullYear(), selected.getMonth(), 1);
            end = new Date(selected.getFullYear(), selected.getMonth() + 1, 0);
        } else if (state.mode === 'semana') {
            start = inicioSemana(selected);
            end = new Date(start);
            end.setDate(start.getDate() + 6);
        } else {
            const firstHalf = selected.getDate() <= 15;
            start = new Date(selected.getFullYear(), selected.getMonth(), firstHalf ? 1 : 16);
            end = new Date(selected.getFullYear(), selected.getMonth() + (firstHalf ? 0 : 1), firstHalf ? 15 : 0);
        }
        return { desde: fechaLocal(start), hasta: fechaLocal(end) };
    }

    function etiquetaPeriodo() {
        const selected = state.selected || new Date((state.hoy || '2026-01-01') + 'T12:00:00');
        if (state.mode === 'mes') return `${MESES[selected.getMonth()]} ${selected.getFullYear()}`;
        const span = rangoActual();
        const start = new Date(span.desde + 'T12:00:00');
        const end = new Date(span.hasta + 'T12:00:00');
        const short = date => `${date.getDate()} ${MESES[date.getMonth()].slice(0, 3).toLowerCase()}`;
        return `${short(start)} — ${short(end)} ${end.getFullYear()}`;
    }

    function toneFor(day) {
        const text = String(day.estado || '');
        const plan = day.plan || 'trabaja';
        if (day.temporal === 'futuro') {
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
    }

    function resultFor(day) {
        const base = String(day.estado || '').split(' · ')[0];
        const minutes = Number(day.tardanza) > 0 ? ` (${Number(day.tardanza)}m)` : '';
        const map = {
            'Temprano': 'Temprano', 'Tolerancia': `Tolerancia${minutes}`, 'Tarde': `Tardanza${minutes}`,
            'Faltó': 'Faltó', 'Sin marcación': 'Sin marcación', 'Marca incompleta': 'Marca incompleta', 'En curso': 'En curso'
        };
        return map[base] || '';
    }

    function formatHours(value) {
        return String(value || '').replace('–', ' – ');
    }

    function celdaDia(day) {
        const tone = toneFor(day);
        const future = day.temporal === 'futuro';
        const plan = day.plan || 'trabaja';
        const rest = ['descanso', 'vacaciones', 'permiso'].includes(plan);
        const title = `${PLAN_LABEL[plan] || day.estado || 'Trabajo'}${!rest && day.turno ? ' · ' + day.turno : ''}`;
        const secondary = future ? formatHours(day.horas) : (formatHours(day.horas) || (rest && day.turno ? day.turno : ''));
        const result = future ? '' : resultFor(day);
        const headIcon = day.temporal === 'hoy'
            ? ''
            : icono(ICONOS[tone] || ICONOS.futuro);
        return `<article role="listitem" class="mi-cuenta-calendar-day ${esc(day.temporal || '')} tone-${esc(tone)}">
            <header class="mi-cuenta-day-head"><time datetime="${esc(day.fecha || '')}">${esc(Number(String(day.fecha || '').slice(8)))}</time>${day.temporal === 'hoy' ? '<span class="mi-cuenta-day-hoy">HOY</span>' : headIcon}</header>
            <div class="mi-cuenta-day-body">
                <strong class="mi-cuenta-day-title">${esc(title)}</strong>
                ${secondary ? `<small class="mi-cuenta-day-hours">${esc(secondary)}</small>` : ''}
                ${result ? `<span class="mi-cuenta-day-pill">${icono(ICONOS[tone] || ICONOS.ok)}${esc(result)}</span>` : ''}
            </div>
        </article>`;
    }

    function pintarAvatarPreview(url, iniciales) {
        const root = state.root;
        if (!root) return;
        const preview = root.querySelector('[data-mi-avatar-preview]');
        if (preview) {
            preview.textContent = '';
            if (url) {
                const img = document.createElement('img');
                img.src = url;
                img.alt = '';
                img.loading = 'lazy';
                img.decoding = 'async';
                preview.append(img);
            } else {
                preview.textContent = iniciales || '?';
            }
        }
        const sidebarAvatar = document.querySelector('.profile-card-link .avatar');
        if (sidebarAvatar) {
            sidebarAvatar.textContent = '';
            if (url) {
                const img = document.createElement('img');
                img.src = url;
                img.alt = '';
                img.loading = 'lazy';
                img.decoding = 'async';
                sidebarAvatar.append(img);
            } else {
                sidebarAvatar.textContent = String(iniciales || '?').slice(0, 1).toUpperCase();
            }
        }
    }

    function pintarAvatarOficial(perfil) {
        const cont = state.root?.querySelector('[data-mi-official-avatar]');
        if (!cont) return;
        cont.textContent = '';
        const url = String(perfil?.fotoOficial || '').trim();
        if (url) {
            const img = document.createElement('img');
            img.src = url;
            img.alt = `Foto oficial de ${perfil?.nombreCompleto || 'trabajador'}`;
            img.loading = 'lazy';
            img.decoding = 'async';
            cont.append(img);
        } else {
            cont.textContent = perfil?.iniciales || '?';
        }
    }

    function pintarPerfilReal(data) {
        const root = state.root;
        if (!root) return;
        const perfil = data.perfil_real;
        const kpis = data.kpis || {};
        const empty = root.querySelector('[data-mi-empty]');
        const body = root.querySelector('[data-mi-real-body]');
        const scheduleButton = root.querySelector('[data-mi-schedule]');
        const calendarPanel = root.querySelector('[data-mi-calendar-panel]');
        const setField = (name, value) => {
            root.querySelectorAll(`[data-mi-field="${name}"]`).forEach(el => {
                el.textContent = value || 'Sin registrar';
            });
        };
        if (!perfil) {
            if (empty) empty.hidden = false;
            if (body) body.hidden = true;
            if (scheduleButton) scheduleButton.disabled = true;
            if (calendarPanel) calendarPanel.hidden = true;
            state.calendarOpen = false;
        } else {
            if (empty) empty.hidden = true;
            if (body) body.hidden = false;
            if (scheduleButton) scheduleButton.disabled = false;
            setField('nombre', perfil.nombreCompleto || data.cuenta?.nombre_completo);
            setField('cargo', perfil.cargo || perfil.cargoPrincipal);
            setField('dni', perfil.dni);
            setField('sede', perfil.sede);
            setField('area', perfil.area);
            setField('puesto', perfil.puesto || perfil.cargoPrincipal);
            setField('turno', perfil.turno);
            setField('diaDescanso', perfil.diaDescansoLabel || perfil.diaDescanso);
            setField('fechaIngreso', perfil.fechaIngreso);
            pintarAvatarOficial(perfil);
        }
        ['asistencias', 'tardanzas', 'descansos'].forEach(key => {
            root.querySelectorAll(`[data-mi-kpi="${key}"]`).forEach(el => {
                el.textContent = String(Number(kpis[key]) || 0);
            });
        });
    }

    function pintarCuenta(data) {
        state.data = data || {};
        const root = state.root;
        if (!root) return;
        const cuenta = state.data.cuenta || {};
        pintarAvatarPreview(String(cuenta.foto_perfil_url || '').trim(), cuenta.iniciales);
        pintarPerfilReal(state.data);
        state.hoy = state.data.hoy || state.hoy || '';
        if (state.hoy) state.selected = new Date(state.hoy + 'T12:00:00');
        if (state.calendarOpen && state.data.perfil_real) renderCalendario();
    }

    async function cargarMiCuenta() {
        const root = state.root;
        if (!root) return;
        const loadStatus = root.querySelector('[data-mi-load-status]');
        if (loadStatus) {
            loadStatus.textContent = '';
            loadStatus.className = 'mi-cuenta-status';
        }
        try {
            const data = await peticion('/api/horarios/mi-cuenta');
            if (!root.isConnected) return;
            pintarCuenta(data);
        } catch (error) {
            if (loadStatus) {
                loadStatus.textContent = error.message || 'No se pudo cargar tu cuenta.';
                loadStatus.className = 'mi-cuenta-status is-error';
            }
        }
    }

    async function renderCalendario() {
        const root = state.root;
        if (!root || !state.data?.perfil_real) return;
        const grid = root.querySelector('[data-mi-calendar]');
        const period = root.querySelector('[data-mi-period]');
        if (!grid) return;
        const seq = ++state.sequence;
        const span = rangoActual();
        if (period) period.textContent = etiquetaPeriodo();
        root.querySelectorAll('[data-mi-view]').forEach(button => button.setAttribute('aria-pressed', String(button.dataset.miView === state.mode)));
        grid.setAttribute('aria-busy', 'true');
        try {
            const query = new URLSearchParams({ desde: span.desde, hasta: span.hasta });
            const result = await peticion(`/api/horarios/mi-cuenta/calendario?${query.toString()}`);
            if (seq !== state.sequence || !root.isConnected) return;
            const dias = Array.isArray(result.dias) ? result.dias : [];
            const offset = (new Date(span.desde + 'T12:00:00').getDay() + 6) % 7;
            grid.innerHTML = DIAS_CORTOS.map(d => `<div class="mi-cuenta-weekday">${d}</div>`).join('')
                + '<div class="mi-cuenta-calendar-empty" aria-hidden="true"></div>'.repeat(offset)
                + dias.map(celdaDia).join('');
        } catch (error) {
            if (seq === state.sequence) grid.textContent = error.message || 'No se pudo cargar tu horario.';
        } finally {
            if (seq === state.sequence) grid.removeAttribute('aria-busy');
        }
    }

    function moverPeriodo(step) {
        const selected = state.selected || new Date((state.hoy || '2026-01-01') + 'T12:00:00');
        if (state.mode === 'mes') {
            selected.setDate(1);
            selected.setMonth(selected.getMonth() + step);
        } else if (state.mode === 'semana') {
            selected.setDate(selected.getDate() + 7 * step);
        } else if (step > 0) {
            state.selected = selected.getDate() <= 15
                ? new Date(selected.getFullYear(), selected.getMonth(), 16)
                : new Date(selected.getFullYear(), selected.getMonth() + 1, 1);
        } else {
            state.selected = selected.getDate() > 15
                ? new Date(selected.getFullYear(), selected.getMonth(), 1)
                : new Date(selected.getFullYear(), selected.getMonth() - 1, 16);
        }
        state.selected = state.selected || selected;
        renderCalendario();
    }

    function bindEventos(root) {
        const avatarInput = root.querySelector('[data-mi-avatar-input]');
        const avatarButton = root.querySelector('[data-mi-avatar-button]');
        const avatarStatus = root.querySelector('[data-mi-avatar-status]');
        avatarButton?.addEventListener('click', () => avatarInput?.click());
        avatarInput?.addEventListener('change', async () => {
            const file = avatarInput.files && avatarInput.files[0];
            if (!file) return;
            if (avatarStatus) {
                avatarStatus.textContent = '';
                avatarStatus.className = 'mi-cuenta-status';
            }
            if (!/^image\/(jpeg|png|webp)$/i.test(file.type)) {
                if (avatarStatus) {
                    avatarStatus.textContent = 'Formato no permitido. Usa JPG, PNG o WebP.';
                    avatarStatus.className = 'mi-cuenta-status is-error';
                }
                avatarInput.value = '';
                return;
            }
            if (file.size > 8 * 1024 * 1024) {
                if (avatarStatus) {
                    avatarStatus.textContent = 'La imagen supera el límite de 8 MB.';
                    avatarStatus.className = 'mi-cuenta-status is-error';
                }
                avatarInput.value = '';
                return;
            }
            avatarButton.disabled = true;
            if (avatarStatus) {
                avatarStatus.textContent = 'Subiendo foto de usuario…';
                avatarStatus.className = 'mi-cuenta-status';
            }
            try {
                const body = new FormData();
                body.append('archivo', file);
                const result = await peticion('/api/horarios/mi-cuenta/avatar', { method: 'POST', body });
                if (state.data?.cuenta) state.data.cuenta.foto_perfil_url = result.foto_perfil_url;
                pintarAvatarPreview(result.foto_perfil_url, state.data?.cuenta?.iniciales);
                if (avatarStatus) {
                    avatarStatus.textContent = result.message || 'Foto de perfil de usuario actualizada. Tu foto real de RR. HH. no fue modificada.';
                    avatarStatus.className = 'mi-cuenta-status is-ok';
                }
            } catch (error) {
                if (avatarStatus) {
                    avatarStatus.textContent = error.message || 'No se pudo actualizar tu foto de usuario.';
                    avatarStatus.className = 'mi-cuenta-status is-error';
                }
            } finally {
                avatarButton.disabled = false;
                avatarInput.value = '';
            }
        });

        const passwordForm = root.querySelector('[data-mi-password-form]');
        const passwordStatus = root.querySelector('[data-mi-password-status]');
        passwordForm?.addEventListener('submit', async event => {
            event.preventDefault();
            const setStatus = (text, type = '') => {
                if (!passwordStatus) return;
                passwordStatus.textContent = text;
                passwordStatus.className = `mi-cuenta-status${type ? ' ' + type : ''}`;
            };
            const actual = String(passwordForm.elements.actual?.value || '');
            const nueva = String(passwordForm.elements.nueva?.value || '');
            const confirmacion = String(passwordForm.elements.confirmacion?.value || '');
            if (!actual) { setStatus('Ingresa tu contraseña actual.', 'is-error'); passwordForm.elements.actual?.focus(); return; }
            if (!nueva) { setStatus('Ingresa la nueva contraseña.', 'is-error'); passwordForm.elements.nueva?.focus(); return; }
            if (nueva.length < 8 || !/[A-Za-z]/.test(nueva) || !/\d/.test(nueva)) {
                setStatus('La nueva contraseña debe tener al menos 8 caracteres e incluir letras y números.', 'is-error');
                passwordForm.elements.nueva?.focus();
                return;
            }
            if (nueva !== confirmacion) {
                setStatus('La confirmación no coincide con la nueva contraseña.', 'is-error');
                passwordForm.elements.confirmacion?.focus();
                return;
            }
            const button = passwordForm.querySelector('button[type="submit"]');
            const original = button?.textContent;
            if (button) { button.disabled = true; button.textContent = 'Actualizando…'; }
            setStatus('Guardando contraseña…');
            try {
                const result = await peticion('/api/horarios/mi-cuenta/password', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ actual, nueva, confirmacion })
                });
                passwordForm.reset();
                setStatus(result.message || 'Contraseña actualizada correctamente.', 'is-ok');
            } catch (error) {
                setStatus(error.message || 'No se pudo actualizar la contraseña.', 'is-error');
            } finally {
                if (button) { button.disabled = false; if (original) button.innerHTML = `${icono('save')} ${esc(original.trim())}`; }
            }
        });

        const scheduleButton = root.querySelector('[data-mi-schedule]');
        const calendarPanel = root.querySelector('[data-mi-calendar-panel]');
        scheduleButton?.setAttribute('aria-expanded', 'false');
        scheduleButton?.addEventListener('click', () => {
            if (!calendarPanel || scheduleButton.disabled) return;
            const abrir = calendarPanel.hidden;
            calendarPanel.hidden = !abrir;
            state.calendarOpen = abrir;
            scheduleButton.setAttribute('aria-expanded', String(abrir));
            if (abrir) renderCalendario();
        });
        root.querySelectorAll('[data-mi-view]').forEach(button => {
            button.addEventListener('click', () => {
                state.mode = button.dataset.miView || 'mes';
                renderCalendario();
            });
        });
        root.querySelector('[data-mi-prev]')?.addEventListener('click', () => moverPeriodo(-1));
        root.querySelector('[data-mi-next]')?.addEventListener('click', () => moverPeriodo(1));
        root.querySelector('[data-mi-today]')?.addEventListener('click', () => {
            if (state.hoy) state.selected = new Date(state.hoy + 'T12:00:00');
            renderCalendario();
        });
    }

    async function inicializarMiCuenta() {
        const root = document.querySelector('[data-mi-cuenta]');
        if (!root) return;
        if (state.root !== root) {
            state.root = root;
            state.initialized = false;
            state.selected = null;
            state.mode = 'mes';
            state.calendarOpen = false;
            state.data = null;
        }
        if (!state.initialized) {
            bindEventos(root);
            state.initialized = true;
        }
        await cargarMiCuenta();
    }

    window.inicializarMiCuenta = inicializarMiCuenta;

    function autoInit() {
        const root = document.querySelector('[data-mi-cuenta]');
        if (!root) return;
        inicializarMiCuenta();
    }

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', autoInit);
    } else {
        autoInit();
    }
})();
