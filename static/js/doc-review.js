/* Revisión de documentos (mermas e incidencias) desde Historial mensual.
   Marca Vista en el servidor al abrir y permite aprobar/rechazar a RR. HH. / Admin. */
(function () {
    const TOKEN = () => document.querySelector('meta[name="csrf-token"]')?.content || window.CSRF_TOKEN || '';
    const ESCAPES = {'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'};
    const esc = value => String(value ?? '').replace(/[&<>"']/g, ch => ESCAPES[ch]);
    let escapeHandler = null;

    function fechaHora(iso) {
        if (!iso) return '';
        const date = new Date(iso);
        if (Number.isNaN(date.getTime())) return String(iso);
        try {
            const parts = new Intl.DateTimeFormat('es-PE', {
                timeZone: 'America/Lima', day: '2-digit', month: '2-digit', year: 'numeric',
                hour: '2-digit', minute: '2-digit', hour12: false,
            }).formatToParts(date).reduce((acc, part) => { acc[part.type] = part.value; return acc; }, {});
            return `${parts.day}/${parts.month}/${parts.year} ${parts.hour}:${parts.minute}`;
        } catch (_) {
            return date.toLocaleString();
        }
    }

    async function postJson(url, payload) {
        const headers = {'Content-Type': 'application/json', 'X-Requested-With': 'XMLHttpRequest'};
        const token = TOKEN();
        if (token) headers['X-CSRFToken'] = token;
        const response = await fetch(url, {
            method: 'POST', credentials: 'same-origin', cache: 'no-store', headers,
            body: JSON.stringify(payload || {}),
        });
        if (response.redirected) throw new Error('La sesión venció. Recarga e inicia sesión.');
        let data;
        try { data = await response.json(); } catch (_) { throw new Error(`El servidor no devolvió una respuesta válida (HTTP ${response.status}).`); }
        if (!response.ok) throw new Error(data.message || data.error || 'No se pudo completar la operación.');
        return data;
    }

    function stepsHTML(pasos, prefix) {
        const P = prefix || 'doc';
        return `<ol class="${P}-steps" aria-label="Línea de tiempo del documento">${(Array.isArray(pasos) ? pasos : []).map((paso, i) => `<li class="${P}-step is-${esc(paso.state || 'pending')}" data-step="${esc(paso.key || '')}">
            <span class="${P}-step-icon" aria-hidden="true"><i class="fa-solid ${esc(paso.icon || 'fa-circle')}"></i></span>
            <div class="${P}-step-copy">
                <strong>${i + 1}. ${esc(paso.label || '')}${paso.resultado ? ` <em class="${P}-step-result">${esc(paso.resultado)}</em>` : ''}</strong>
                ${paso.fecha ? `<small>${esc(paso.fecha)}</small>` : ''}
                ${paso.actor ? `<small>${esc(paso.actor)}${paso.rol ? ` · ${esc(paso.rol)}` : ''}</small>` : ''}
                ${paso.detalle ? `<small class="${P}-step-detail">${esc(paso.detalle)}</small>` : ''}
            </div>
            ${paso.done ? `<span class="${P}-step-check" aria-label="Completado">✓</span>` : ''}
        </li>`).join('')}</ol>`;
    }

    function stateIcon(doc) {
        const key = String(doc.estado_key || 'registrada');
        if (key === 'aprobada') return 'fa-circle-check';
        if (key === 'rechazada') return 'fa-circle-xmark';
        if (key === 'vista') return 'fa-eye';
        return 'fa-file-lines';
    }

    function cardFor(source, id) {
        if (source !== 'merma' && source !== 'incidencia') return null;
        return document.querySelector(`article[data-${source}="${id}"]`);
    }

    function updateCard(card, doc) {
        if (!card || !doc) return;
        const state = card.querySelector('.inc-state');
        if (state) {
            const key = String(doc.estado_key || 'registrada');
            state.className = `inc-state is-${key}`;
            state.innerHTML = `<i class="fa-solid ${stateIcon(doc)}" aria-hidden="true"></i>${esc(doc.estado || 'Registrada')}`;
        }
        const steps = card.querySelector('.inc-steps');
        if (steps && Array.isArray(doc.pasos)) {
            const wrapper = document.createElement('div');
            wrapper.innerHTML = stepsHTML(doc.pasos, 'inc');
            if (wrapper.firstElementChild) steps.replaceWith(wrapper.firstElementChild);
        }
    }

    function toast(message, isError) {
        const existing = document.querySelector('.doc-review-toast');
        if (existing) existing.remove();
        const item = document.createElement('div');
        item.className = `doc-review-toast${isError ? ' is-error' : ''}`;
        item.setAttribute('role', 'status');
        item.textContent = message;
        document.body.appendChild(item);
        window.setTimeout(() => item.classList.add('is-visible'), 10);
        window.setTimeout(() => { item.classList.remove('is-visible'); window.setTimeout(() => item.remove(), 220); }, 3200);
    }

    function cerrarZoom() {
        document.querySelector('#docZoomOverlay')?.remove();
    }

    function abrirZoom(url, alt) {
        cerrarZoom();
        if (!url) return;
        const zoom = document.createElement('div');
        zoom.id = 'docZoomOverlay';
        zoom.className = 'doc-zoom-overlay active';
        zoom.innerHTML = `<button type="button" class="doc-zoom-close" aria-label="Cerrar ampliación"><i class="fa-solid fa-xmark" aria-hidden="true"></i></button><img src="${esc(url)}" alt="${esc(alt || 'Evidencia ampliada')}">`;
        zoom.addEventListener('click', event => {
            if (event.target === zoom || event.target.closest('.doc-zoom-close')) cerrarZoom();
        });
        document.body.appendChild(zoom);
    }

    function cerrarDocumentoModal() {
        document.querySelector('#documentoModal')?.remove();
        cerrarZoom();
        if (escapeHandler) {
            document.removeEventListener('keydown', escapeHandler);
            escapeHandler = null;
        }
    }

    function mostrarDocumento(doc, source, id, card) {
        cerrarDocumentoModal();
        const isMerma = doc.tipo === 'merma';
        const tone = isMerma ? 'merma' : 'incidencia';
        const typeIcon = isMerma ? 'fa-arrow-trend-down' : 'fa-triangle-exclamation';
        const estadoKey = String(doc.estado_key || 'registrada');
        const stateTone = estadoKey === 'aprobada' ? 'aprobada' : estadoKey === 'rechazada' ? 'rechazada' : estadoKey === 'vista' ? 'vista' : 'registrada';
        const timeline = stepsHTML(doc.pasos, 'doc');
        const people = Array.isArray(doc.involucrados) ? doc.involucrados : [];
        const peopleHTML = people.length
            ? `<ul class="doc-people">${people.map(person => `<li><strong>${esc(person.nombre)}</strong><small>${esc(person.cargo || 'Sin cargo')}${person.monto_texto ? ` · ${esc(person.monto_texto)}` : ''}</small></li>`).join('')}</ul>`
            : `<p>${esc(doc.trabajador || 'Sin ficha')}</p>`;
        const discountHTML = doc.monto_por_persona
            ? `<p class="doc-discount-highlight"><i class="fa-solid fa-coins" aria-hidden="true"></i> ${doc.descuento ? `Descuento total: <strong>${esc(doc.monto_texto || '')}</strong> · ` : ''}Descuento equitativo por persona: <strong>${esc(doc.monto_por_persona)}</strong></p>`
            : '';
        const clas = doc.clasificacion || {};
        const clasificacionHTML = `
            <div><span>Tipo</span><strong>${esc(clas.tipo || doc.titulo || '—')}</strong></div>
            ${clas.gravedad ? `<div><span>Gravedad</span><strong>${esc(clas.gravedad)}</strong></div>` : ''}
            <div><span>Área</span><strong>${esc(clas.area || '—')}</strong></div>
            <div><span>Subárea / Puesto</span><strong>${esc(clas.subarea || '—')}</strong></div>`;
        const producto = isMerma && doc.producto ? doc.producto : null;
        const productHTML = producto ? `<section class="doc-section"><h3><i class="fa-solid fa-box-open" aria-hidden="true"></i> Producto afectado</h3>
            <div class="doc-detail-grid">
                <div><span>Producto</span><strong>${esc(producto.nombre || '—')}</strong></div>
                <div><span>Cantidad</span><strong>${esc(String(producto.cantidad ?? ''))} ${esc(producto.unidad || '')}</strong></div>
                <div><span>Costo unitario</span><strong>${esc(producto.costo_unitario_texto || '—')}</strong></div>
                <div><span>Costo total</span><strong>${esc(producto.costo_total_texto || '—')}</strong></div>
            </div>
            ${doc.monto_por_persona ? `<p class="doc-discount-highlight"><i class="fa-solid fa-coins" aria-hidden="true"></i> Descuento equitativo por persona: <strong>${esc(doc.monto_por_persona)}</strong></p>` : ''}
        </section>` : '';
        const evidencias = Array.isArray(doc.evidencias) ? doc.evidencias.filter(item => item && item.url) : [];
        const evidenceHTML = evidencias.length
            ? `<section class="doc-section"><h3><i class="fa-regular fa-images" aria-hidden="true"></i> Evidencias <small>Clic en la imagen para ampliar</small></h3><div class="doc-evidence-grid">${evidencias.map(item => `<button type="button" class="doc-evidence-item" data-doc-zoom="${esc(item.url)}" aria-label="Ampliar ${esc(item.nombre || 'evidencia')}"><img src="${esc(item.url)}" alt="${esc(item.nombre || 'Evidencia fotográfica')}" loading="lazy"><span><i class="fa-solid fa-magnifying-glass-plus" aria-hidden="true"></i> Ampliar</span></button>`).join('')}</div></section>`
            : '<section class="doc-section"><h3><i class="fa-regular fa-images" aria-hidden="true"></i> Evidencias</h3><p class="doc-empty">Sin evidencia fotográfica adjunta.</p></section>';
        const resolutionHTML = doc.resuelto
            ? `<section class="doc-resolution ${estadoKey === 'rechazada' ? 'is-rechazada' : 'is-aprobada'}"><h3><i class="fa-solid ${estadoKey === 'rechazada' ? 'fa-circle-xmark' : 'fa-circle-check'}" aria-hidden="true"></i> ${esc(doc.estado || 'Resuelta')}</h3><p><strong>${esc(doc.revisado_rol || 'RR. HH. / Admin')}</strong> · ${esc(fechaHora(doc.revisado_en))}</p>${doc.motivo_resolucion ? `<p class="doc-resolution-reason">${esc(doc.motivo_resolucion)}</p>` : ''}</section>`
            : '';
        const footerHTML = !doc.resuelto && doc.puede_resolver
            ? `<footer class="doc-foot"><label class="doc-reason" for="docMotivo">Motivo de rechazo <small>Opcional al aprobar · Obligatorio para rechazar</small><textarea id="docMotivo" rows="2" maxlength="1000" placeholder="Escribe el motivo…"></textarea></label><p id="docStatus" class="doc-status" role="status" aria-live="polite"></p><div class="doc-foot-actions"><button type="button" class="doc-btn doc-btn-reject" data-doc-action="rechazar"><i class="fa-solid fa-xmark" aria-hidden="true"></i> Rechazar</button><button type="button" class="doc-btn doc-btn-approve" data-doc-action="aprobar"><i class="fa-solid fa-check" aria-hidden="true"></i> Aprobar</button></div></footer>`
            : `<footer class="doc-foot doc-foot-readonly"><p class="doc-foot-note">${doc.resuelto ? 'Documento resuelto. El historial conserva la fecha, el responsable y el motivo.' : 'Solo RR. HH. o Administración General puede aprobar o rechazar este documento.'}</p><div class="doc-foot-actions"><button type="button" class="doc-btn doc-btn-close" data-doc-close>Cerrar</button></div></footer>`;
        const overlay = document.createElement('div');
        overlay.id = 'documentoModal';
        overlay.className = 'doc-modal-overlay active';
        overlay.innerHTML = `<div class="doc-modal" role="dialog" aria-modal="true" aria-label="Documento ${esc(doc.codigo || '')}">
            <header class="doc-head">
                <div class="doc-head-top">
                    <span class="doc-code">${esc(doc.codigo || '')}</span>
                    <span class="doc-type tone-${tone}"><i class="fa-solid ${typeIcon}" aria-hidden="true"></i>${esc(doc.tipo_label || (isMerma ? 'Merma' : 'Incidencia'))}</span>
                    <span class="doc-state is-${stateTone}"><i class="fa-solid ${stateIcon(doc)}" aria-hidden="true"></i>${esc(doc.estado || 'Registrada')}</span>
                    <button type="button" class="doc-close" data-doc-close aria-label="Cerrar documento"><i class="fa-solid fa-xmark" aria-hidden="true"></i></button>
                </div>
                <h2 class="doc-title">${esc(doc.titulo || 'Documento')}</h2>
                <p class="doc-subtitle">${esc(isMerma ? 'Reporte de merma' : 'Reporte de incidencia')} · ${esc(doc.sede || 'Sin sede')}</p>
                ${timeline}
            </header>
            <div class="doc-body">
                <section class="doc-section doc-meta"><h3><i class="fa-regular fa-clock" aria-hidden="true"></i> Datos generales</h3>
                    <div class="doc-meta-grid">
                        <div><span>Código</span><strong>${esc(doc.codigo || '—')}</strong></div>
                        <div><span>Fecha y hora</span><strong>${esc(doc.fecha_hora_texto || doc.fecha_texto || '—')}</strong></div>
                        <div><span>Sede</span><strong>${esc(doc.sede || '—')}</strong></div>
                        <div><span>Turno</span><strong>${esc(doc.turno || '—')}</strong></div>
                        <div><span>Encargado que registró</span><strong>${esc(doc.encargado || '—')}${doc.registrado_rol ? ` · ${esc(doc.registrado_rol)}` : ''}</strong></div>
                    </div>
                </section>
                <section class="doc-section"><h3><i class="fa-solid fa-users" aria-hidden="true"></i> Involucrado(s)</h3>${peopleHTML}${discountHTML}</section>
                ${productHTML}
                <section class="doc-section"><h3><i class="fa-solid fa-list-check" aria-hidden="true"></i> Clasificación</h3><div class="doc-detail-grid">${clasificacionHTML}</div></section>
                <section class="doc-section"><h3><i class="fa-regular fa-comment-dots" aria-hidden="true"></i> ${isMerma ? 'Observaciones' : 'Descripción del incidente'}</h3><p class="doc-description">${esc(doc.descripcion || 'Sin descripción.')}</p></section>
                ${evidenceHTML}
                ${resolutionHTML}
            </div>
            ${footerHTML}
        </div>`;
        overlay.addEventListener('click', event => { if (event.target === overlay) cerrarDocumentoModal(); });
        overlay.querySelectorAll('[data-doc-close]').forEach(button => button.addEventListener('click', cerrarDocumentoModal));
        overlay.querySelectorAll('[data-doc-zoom]').forEach(button => button.addEventListener('click', () => abrirZoom(button.dataset.docZoom, button.querySelector('img')?.alt)));
        overlay.querySelectorAll('[data-doc-action]').forEach(button => button.addEventListener('click', async () => {
            const action = button.dataset.docAction;
            const motivoEl = overlay.querySelector('#docMotivo');
            const statusEl = overlay.querySelector('#docStatus');
            const reason = motivoEl ? motivoEl.value.trim() : '';
            if (action === 'rechazar' && !reason) {
                if (statusEl) statusEl.textContent = 'Indica el motivo de rechazo.';
                motivoEl?.focus();
                return;
            }
            const buttons = [...overlay.querySelectorAll('[data-doc-action]')];
            buttons.forEach(item => { item.disabled = true; });
            button.classList.add('is-loading');
            if (statusEl) statusEl.textContent = action === 'aprobar' ? 'Aprobando documento…' : 'Rechazando documento…';
            try {
                const docSource = doc.origen || source;
                const docId = doc.id_solicitud ?? doc.id ?? id;
                const data = await postJson(`/api/horarios/bandeja/${encodeURIComponent(docSource)}/${encodeURIComponent(docId)}/resolver`, {
                    accion: action, motivo: reason,
                });
                const updated = data.documento || doc;
                updateCard(card, updated);
                cerrarDocumentoModal();
                toast(action === 'aprobar' ? 'Documento aprobado.' : 'Documento rechazado.');
            } catch (error) {
                if (statusEl) statusEl.textContent = error.message;
                buttons.forEach(item => { item.disabled = false; });
                button.classList.remove('is-loading');
            }
        }));
        document.body.appendChild(overlay);
        escapeHandler = event => {
            if (event.key !== 'Escape') return;
            if (document.querySelector('#docZoomOverlay')) cerrarZoom();
            else cerrarDocumentoModal();
        };
        document.addEventListener('keydown', escapeHandler);
    }

    async function abrirDocumento(source, id, button) {
        const card = cardFor(source, id);
        const original = button ? button.innerHTML : '';
        if (button) {
            button.disabled = true;
            button.dataset.loading = 'true';
            button.innerHTML = '<i class="fa-solid fa-spinner fa-spin" aria-hidden="true"></i> Abriendo…';
        }
        try {
            const data = await postJson(`/api/horarios/bandeja/${encodeURIComponent(source)}/${encodeURIComponent(id)}/ver`, {});
            if (!data.ok || !data.documento) throw new Error('No se pudo abrir el documento.');
            updateCard(card, data.documento);
            mostrarDocumento(data.documento, source, id, card);
        } catch (error) {
            toast(error.message, true);
        } finally {
            if (button) {
                button.disabled = false;
                button.dataset.loading = 'false';
                button.innerHTML = original;
            }
        }
    }

    document.addEventListener('click', event => {
        const button = event.target.closest('[data-doc-open]');
        if (!button) return;
        event.preventDefault();
        if (button.dataset.loading === 'true') return;
        const source = button.dataset.docSource;
        const id = button.dataset.docId;
        if (!source || !id) return;
        abrirDocumento(source, id, button);
    });

    window.Punto29DocReview = {open: abrirDocumento, close: cerrarDocumentoModal};
})();
