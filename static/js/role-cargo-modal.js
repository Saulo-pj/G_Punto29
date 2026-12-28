/* Modal reutilizable único para Roles (Gestión de Usuarios) y Cargos (Personal y Horarios).
 * Sin alert / prompt / confirm nativos. Fuente única: /api/roles-cargos. */
(function () {
    const MODULE_LABELS = {
        dashboard: 'Dashboard',
        inventario: 'Inventario',
        movimientos: 'Movimientos',
        pedidos: 'Pedidos',
        checklist: 'Checklist',
        arqueo: 'Arqueo de caja',
        mermas: 'Mermas',
        incidencias: 'Incidencias',
        cupones: 'Cupones',
        horarios: 'Personal y Horarios',
        ajustes: 'Ajustes / Usuarios',
    };

    function csrfToken() {
        return window.CSRF_TOKEN || document.querySelector('meta[name="csrf-token"]')?.content || '';
    }

    function niceLabel(text) {
        const clean = String(text || '').replace(/_/g, ' ').replace(/\s+/g, ' ').trim();
        if (!clean) return 'Sin asignar';
        return clean.charAt(0).toUpperCase() + clean.slice(1);
    }

    function escapeHtml(text) {
        return String(text ?? '')
            .replace(/&/g, '&amp;')
            .replace(/</g, '&lt;')
            .replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;');
    }

    async function fetchRoleCargoContext() {
        const response = await fetch('/api/roles-cargos', { credentials: 'same-origin' });
        const data = await response.json().catch(() => ({}));
        if (!response.ok || !data.ok) {
            throw new Error(data.message || 'No se pudo cargar el catálogo de Roles / Cargos.');
        }
        return data;
    }

    async function toggleRolCargoEstado(roleOrCargoId, activo) {
        const response = await fetch(`/api/roles-cargos/${encodeURIComponent(roleOrCargoId)}/estado`, {
            method: 'POST',
            credentials: 'same-origin',
            headers: {
                'Content-Type': 'application/json',
                'X-CSRFToken': csrfToken(),
            },
            body: JSON.stringify({ activo: Boolean(activo) }),
        });
        const data = await response.json().catch(() => ({}));
        if (!response.ok || !data.ok) {
            throw new Error(data.message || 'No se pudo actualizar el estado del Rol / Cargo.');
        }
        return data.item;
    }

    async function abrirModalRolCargo(opciones = {}) {
        const previousFocus = document.activeElement;
        let ctx;
        try {
            ctx = opciones.contexto || await fetchRoleCargoContext();
        } catch (error) {
            if (typeof opciones.onError === 'function') opciones.onError(error.message);
            return null;
        }

        const roleId = opciones.roleId ?? null;
        const existente = roleId != null
            ? (ctx.items || []).find(item => Number(item.roleId) === Number(roleId) || Number(item.id) === Number(roleId))
            : null;
        const areas = (ctx.areas || []).filter(a => a.estado !== 'inactivo' || Number(a.id) === Number(existente?.areaId));
        const subareas = (ctx.subareas || []);
        const modules = ctx.modules || Object.keys(MODULE_LABELS);
        const canEditPermisos = Boolean(ctx.canEditPermisos) && !existente?.esSistema;
        const showPermisos = Boolean(opciones.mostrarPermisos ?? true);
        const isEditing = Boolean(existente);

        const dialog = document.createElement('dialog');
        dialog.className = 'p29-rc-dialog';
        dialog.setAttribute('aria-labelledby', 'p29RcTitle');

        const areaOpts = areas.map(a =>
            `<option value="${a.id}" ${Number(a.id) === Number(existente?.areaId) ? 'selected' : ''}>${escapeHtml(niceLabel(a.nombre))}</option>`
        ).join('');

        const permRows = modules.map(mod => {
            const p = existente?.permisos?.[mod] || { lectura: false, escritura: false };
            const checkedRead = (existente?.esSistema || p.lectura) ? 'checked' : '';
            const checkedWrite = (existente?.esSistema || p.escritura) ? 'checked' : '';
            const disabled = canEditPermisos ? '' : 'disabled';
            return `<tr>
                <td>${escapeHtml(MODULE_LABELS[mod] || niceLabel(mod))}</td>
                <td><input type="checkbox" name="perm_${mod}_read" ${checkedRead} ${disabled} aria-label="Ver ${escapeHtml(MODULE_LABELS[mod] || mod)}"></td>
                <td><input type="checkbox" name="perm_${mod}_write" ${checkedWrite} ${disabled} aria-label="Editar ${escapeHtml(MODULE_LABELS[mod] || mod)}"></td>
            </tr>`;
        }).join('');

        dialog.innerHTML = `
            <form class="p29-rc-form" novalidate>
                <header class="p29-rc-header">
                    <div>
                        <h2 id="p29RcTitle">${isEditing ? 'Editar Rol / Cargo' : 'Nuevo Rol / Cargo'}</h2>
                        <p>Fuente única compartida entre Gestión de Usuarios y Personal y Horarios.</p>
                    </div>
                    <button type="button" class="p29-rc-close" data-rc-cancel aria-label="Cerrar">&times;</button>
                </header>
                <div class="p29-rc-body">
                    ${isEditing ? `
                    <div class="p29-rc-meta">
                        <span><strong>ID interno:</strong> ${escapeHtml(existente.nombreRol)}</span>
                        <span><strong>Usuarios:</strong> ${Number(existente.usuariosCount || 0)}</span>
                        <span><strong>Trabajadores:</strong> ${Number(existente.trabajadoresCount || 0)}</span>
                    </div>` : ''}
                    <div class="p29-rc-grid">
                        <label class="p29-rc-field full">
                            Nombre del Rol / Cargo *
                            <input type="text" name="nombre" required maxlength="50" autocomplete="off"
                                   placeholder="Ej. Cocinero, Supervisor de sala, Cajera"
                                   value="${escapeHtml(existente?.nombre || '')}">
                            <small>Se valida sin distinguir mayúsculas, tildes ni espacios extra.</small>
                        </label>
                        <label class="p29-rc-field">
                            Área asociada *
                            <select name="areaId" required>
                                <option value="">Seleccionar área</option>
                                ${areaOpts}
                            </select>
                        </label>
                        <label class="p29-rc-field">
                            Puesto / Subárea predeterminada
                            <select name="subareaId">
                                <option value="">Asignar automáticamente</option>
                            </select>
                            <small>Opcional. Si no eliges una, se usa una subárea del área.</small>
                        </label>
                        <label class="p29-rc-field full">
                            Descripción breve
                            <textarea name="descripcion" maxlength="255" placeholder="Responsabilidades principales (opcional)">${escapeHtml(existente?.descripcion || '')}</textarea>
                        </label>
                        <label class="p29-rc-field">
                            Estado
                            <select name="estado" ${existente?.esSistema ? 'disabled' : ''}>
                                <option value="activo" ${existente?.estado !== 'inactivo' ? 'selected' : ''}>Activo</option>
                                <option value="inactivo" ${existente?.estado === 'inactivo' ? 'selected' : ''}>Inactivo</option>
                            </select>
                            ${existente?.esSistema ? '<small>Administrador General permanece siempre activo.</small>' : ''}
                        </label>
                    </div>
                    ${showPermisos ? `
                    <details class="p29-rc-perms" ${opciones.expandirPermisos ? 'open' : ''}>
                        <summary>
                            <span>Permisos de sistema</span>
                            <span class="p29-rc-perms-badge">${canEditPermisos ? 'Editable' : 'Solo lectura'}</span>
                        </summary>
                        <p class="p29-rc-perms-note">
                            ${existente?.esSistema
                                ? 'Admin General conserva acceso completo a todos los módulos.'
                                : canEditPermisos
                                    ? 'Si no modificas esta sección, los permisos actuales se conservan intactos.'
                                    : 'Solo Administrador General puede modificar permisos de sistema. Editar el nombre o área NO los altera.'}
                        </p>
                        <table class="p29-rc-perms-table">
                            <thead><tr><th>Módulo</th><th>Ver</th><th>Editar</th></tr></thead>
                            <tbody>${permRows}</tbody>
                        </table>
                    </details>` : ''}
                    <p class="p29-rc-error" role="alert" hidden></p>
                </div>
                <footer class="p29-rc-footer">
                    <button type="button" class="p29-rc-btn p29-rc-btn-secondary" data-rc-cancel>Cancelar</button>
                    <button type="submit" class="p29-rc-btn p29-rc-btn-primary">${isEditing ? 'Guardar cambios' : 'Crear Rol / Cargo'}</button>
                </footer>
            </form>
        `;

        document.body.appendChild(dialog);
        const form = dialog.querySelector('form');
        const areaSelect = form.elements.areaId;
        const subareaSelect = form.elements.subareaId;
        const errorBox = dialog.querySelector('.p29-rc-error');
        const submitBtn = dialog.querySelector('button[type="submit"]');
        let dirtyPerms = false;

        const populateSubareas = (preferredId = '') => {
            const areaId = Number(areaSelect.value || 0);
            const filtered = subareas.filter(s => Number(s.areaId) === areaId && (s.estado !== 'inactivo' || Number(s.id) === Number(preferredId)));
            subareaSelect.innerHTML = '<option value="">Asignar automáticamente</option>' + filtered.map(s =>
                `<option value="${s.id}" ${Number(s.id) === Number(preferredId) ? 'selected' : ''}>${escapeHtml(niceLabel(s.nombre))}</option>`
            ).join('');
        };

        areaSelect.addEventListener('change', () => populateSubareas(''));
        populateSubareas(existente?.subareaId || '');

        form.querySelectorAll('input[name^="perm_"]').forEach(input => {
            input.addEventListener('change', () => {
                dirtyPerms = true;
                if (input.name.endsWith('_write') && input.checked) {
                    const readName = input.name.replace('_write', '_read');
                    if (form.elements[readName]) form.elements[readName].checked = true;
                }
                if (input.name.endsWith('_read') && !input.checked) {
                    const writeName = input.name.replace('_read', '_write');
                    if (form.elements[writeName]) form.elements[writeName].checked = false;
                }
            });
        });

        const showError = message => {
            errorBox.textContent = message;
            errorBox.hidden = false;
        };

        return new Promise(resolve => {
            let finished = false;
            const finish = value => {
                if (finished) return;
                finished = true;
                if (dialog.open) dialog.close();
                dialog.remove();
                if (previousFocus && typeof previousFocus.focus === 'function') previousFocus.focus();
                resolve(value);
            };

            dialog.querySelectorAll('[data-rc-cancel]').forEach(btn => btn.addEventListener('click', () => finish(null)));
            dialog.addEventListener('cancel', event => {
                event.preventDefault();
                finish(null);
            });

            form.addEventListener('submit', async event => {
                event.preventDefault();
                errorBox.hidden = true;
                const nombre = form.elements.nombre.value.trim().replace(/\s+/g, ' ');
                const areaId = Number(areaSelect.value || 0);
                if (!nombre) {
                    showError('Escribe el nombre del Rol / Cargo.');
                    form.elements.nombre.focus();
                    return;
                }
                if (!areaId) {
                    showError('Selecciona un área asociada.');
                    areaSelect.focus();
                    return;
                }
                const payload = {
                    nombre,
                    areaId,
                    subareaId: subareaSelect.value ? Number(subareaSelect.value) : null,
                    descripcion: form.elements.descripcion.value.trim(),
                    estado: existente?.esSistema ? 'activo' : form.elements.estado.value,
                };
                if (canEditPermisos && showPermisos && (!isEditing || dirtyPerms)) {
                    const permisos = {};
                    modules.forEach(mod => {
                        const r = form.elements[`perm_${mod}_read`];
                        const w = form.elements[`perm_${mod}_write`];
                        if (r || w) {
                            permisos[mod] = { lectura: Boolean(r?.checked || w?.checked), escritura: Boolean(w?.checked) };
                        }
                    });
                    payload.permisos = permisos;
                }

                submitBtn.disabled = true;
                try {
                    const url = isEditing ? `/api/roles-cargos/${encodeURIComponent(existente.roleId)}` : '/api/roles-cargos';
                    const method = isEditing ? 'PUT' : 'POST';
                    const response = await fetch(url, {
                        method,
                        credentials: 'same-origin',
                        headers: {
                            'Content-Type': 'application/json',
                            'X-CSRFToken': csrfToken(),
                        },
                        body: JSON.stringify(payload),
                    });
                    const data = await response.json().catch(() => ({}));
                    if (!response.ok || !data.ok) {
                        throw new Error(data.message || 'No se pudo guardar el Rol / Cargo.');
                    }
                    if (typeof opciones.onSaved === 'function') await opciones.onSaved(data.item);
                    finish(data.item);
                } catch (error) {
                    showError(error.message || 'No se pudo guardar el Rol / Cargo.');
                } finally {
                    submitBtn.disabled = false;
                }
            });

            dialog.showModal();
            form.elements.nombre.focus();
        });
    }

    window.Punto29RoleCargoModal = {
        abrir: abrirModalRolCargo,
        cargar: fetchRoleCargoContext,
        cambiarEstado: toggleRolCargoEstado,
    };
    window.abrirModalRolCargo = abrirModalRolCargo;
})();
