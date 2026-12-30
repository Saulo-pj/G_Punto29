/* Diálogos propios del módulo. Cancelar nunca ejecuta una acción. */
function abrirDialogoHorarios({ titulo, texto, campos = [], contexto = [], clase = '', montar, guardar }) {
    if (document.querySelector('.horarios-dialog')) return Promise.resolve(null);
    const previo = document.activeElement;
    const dialogo = document.createElement('dialog');
    dialogo.className = clase ? `horarios-dialog ${clase}` : 'horarios-dialog';
    dialogo.setAttribute('aria-labelledby', 'horariosDialogTitle');
    dialogo.setAttribute('aria-describedby', 'horariosDialogDescription');
    dialogo.innerHTML = `<form novalidate><header><i class="fa-solid fa-pen-to-square" aria-hidden="true"></i><h2 id="horariosDialogTitle"></h2></header><div class="horarios-dialog-body"><p id="horariosDialogDescription"></p><dl class="horarios-dialog-context"></dl><div class="horarios-dialog-fields"></div><p class="horarios-dialog-error" role="alert" hidden></p></div><footer><button type="button" class="btn btn-secondary" data-cancel>Cancelar</button><button type="submit" class="btn btn-primary">Guardar</button></footer></form>`;
    dialogo.querySelector('h2').textContent = titulo;
    dialogo.querySelector('#horariosDialogDescription').textContent = texto;
    const resumen = dialogo.querySelector('dl');
    contexto.forEach(([nombre, valor]) => {
        const bloque = document.createElement('div');
        const dt = document.createElement('dt');
        const dd = document.createElement('dd');
        dt.textContent = nombre; dd.textContent = valor || 'Sin asignar';
        bloque.append(dt, dd); resumen.append(bloque);
    });
    const form = dialogo.querySelector('form');
    campos.forEach(campo => {
        const label = document.createElement('label');
        label.textContent = campo.label;
        const input = document.createElement(campo.tipo === 'select' ? 'select' : campo.tipo === 'textarea' ? 'textarea' : 'input');
        input.name = campo.nombre;
        if (input.tagName === 'INPUT') input.type = campo.tipo || 'text';
        (campo.opciones || []).forEach(([valor, texto]) => input.add(new Option(texto, valor)));
        input.value = campo.valor ?? '';
        input.required = Boolean(campo.obligatorio);
        if (campo.tipo === 'checkbox') input.checked = Boolean(campo.valor);
        label.append(input); dialogo.querySelector('.horarios-dialog-fields').append(label);
    });
    document.body.append(dialogo);
    return new Promise(resolve => {
        let ocupado = false;
        const terminar = valor => { dialogo.close(); dialogo.remove(); previo?.focus(); resolve(valor); };
        dialogo.querySelector('[data-cancel]').onclick = () => { if (!ocupado) terminar(null); };
        dialogo.addEventListener('cancel', event => { event.preventDefault(); if (!ocupado) terminar(null); });
        form.onsubmit = async event => {
            event.preventDefault();
            if (ocupado) return;
            const error = dialogo.querySelector('[role=alert]');
            const invalido = campos.find(campo => {
                const input = form.elements.namedItem(campo.nombre);
                if (!input || input.disabled || input.closest('[hidden]')) return false;
                return !input.checkValidity() || (campo.obligatorio && !input.value.trim());
            });
            if (invalido) {
                error.hidden = false; error.textContent = `Completa correctamente: ${invalido.label}`;
                form.elements.namedItem(invalido.nombre).focus(); return;
            }
            const valores = Object.fromEntries(campos.map(campo => {
                const input = form.elements.namedItem(campo.nombre);
                return [campo.nombre, campo.tipo === 'checkbox' ? input.checked : input.value.trim()];
            }));
            ocupado = true;
            form.querySelectorAll('button').forEach(button => button.disabled = true);
            error.hidden = true;
            try {
                if (guardar) await guardar(valores);
                terminar(valores);
            } catch (exc) {
                error.textContent = exc.message || 'No se pudo guardar. Inténtalo nuevamente.';
                error.hidden = false;
            } finally {
                ocupado = false;
                form.querySelectorAll('button').forEach(button => button.disabled = false);
            }
        };
        montar?.(form);
        dialogo.showModal();
        (form.querySelector('input:not([type=checkbox]), textarea, select') || form.querySelector('[data-cancel]')).focus();
    });
}

async function pedirMotivoHorarios(titulo) {
    const respuesta = await abrirDialogoHorarios({ titulo, texto: 'Indica el motivo. Quedará asociado a esta acción.',
        campos: [{ nombre: 'motivo', label: 'Motivo obligatorio', tipo: 'textarea', obligatorio: true }] });
    return respuesta?.motivo || null;
}

async function confirmarAccionHorarios(texto) {
    return Boolean(await abrirDialogoHorarios({ titulo: 'Confirmar cambio', texto }));
}

function mostrarErrorHorarios(mensaje) { mostrarNotificacionHorarios(mensaje, 'error'); }

function abrirResumenImportacionHorarios(resultado = {}) {
    document.querySelector('.horarios-dialog.import-summary-dialog')?.remove();
    const previo = document.activeElement;
    const creados = Number(resultado.creados || 0);
    const actualizados = Number(resultado.actualizados || 0);
    const errores = Array.isArray(resultado.errores) ? resultado.errores : [];
    const dialogo = document.createElement('dialog');
    dialogo.className = 'horarios-dialog import-summary-dialog';
    dialogo.setAttribute('aria-labelledby', 'importSummaryTitle');
    const filasError = errores.map(err => {
        const tr = document.createElement('tr');
        [err.fila ?? '—', err.columna || '—', err.dni || '—', err.nombre || '—', err.motivo || 'Error de validación'].forEach(valor => {
            const td = document.createElement('td');
            td.textContent = String(valor);
            tr.append(td);
        });
        return tr;
    });
    dialogo.innerHTML = `<form method="dialog"><header><i class="fa-solid fa-file-excel" aria-hidden="true"></i><h2 id="importSummaryTitle">Resumen de importación</h2></header><div class="horarios-dialog-body"><p>El archivo fue procesado usando el <strong>DNI</strong> como identificador único.</p><div class="import-summary-grid"><div class="import-summary-stat created"><strong>${creados}</strong><span>Creados</span></div><div class="import-summary-stat updated"><strong>${actualizados}</strong><span>Actualizados</span></div><div class="import-summary-stat errors"><strong>${errores.length}</strong><span>Errores</span></div></div>${errores.length ? '<div class="import-errors-list"><table><thead><tr><th>Fila</th><th>Columna</th><th>DNI</th><th>Trabajador</th><th>Motivo</th></tr></thead><tbody></tbody></table></div>' : '<p class="horarios-tolerance-badge" style="border-color:#86efac;background:#ecfdf5;color:#166534;">Todas las filas válidas se procesaron sin errores.</p>'}</div><footer><button type="submit" class="btn btn-primary" data-close>Entendido</button></footer></form>`;
    if (filasError.length) {
        const tbody = dialogo.querySelector('tbody');
        filasError.forEach(tr => tbody.append(tr));
    }
    document.body.append(dialogo);
    return new Promise(resolve => {
        const cerrar = () => { dialogo.close(); dialogo.remove(); previo?.focus(); resolve(true); };
        dialogo.querySelector('[data-close]').onclick = event => { event.preventDefault(); cerrar(); };
        dialogo.addEventListener('cancel', event => { event.preventDefault(); cerrar(); });
        dialogo.showModal();
        dialogo.querySelector('[data-close]').focus();
    });
}

function abrirMarcacionHorarios({ trabajador, fecha, tipo, sedeId, marcas = [], confirmarMotivo = false, guardar }) {
    const horario = obtenerHorarioReal(trabajador.id, fecha);
    const turno = obtenerTurno(horario?.turnoId || trabajador.turnoId);
    const nombres = { entrada: 'Entrada', refrigerio_salida: 'Salida a refrigerio', refrigerio_retorno: 'Regreso de refrigerio', salida: 'Salida' };
    const corregir = marcas.length > 0;
    const requiereMotivo = corregir || confirmarMotivo;
    const ahora = new Intl.DateTimeFormat('en-GB', { timeZone: 'America/Lima', hour: '2-digit', minute: '2-digit' }).format(new Date());
    const sugerida = tipo === 'entrada' ? horario?.horaInicio : tipo === 'salida' ? horario?.horaFin : ahora;
    const campos = [];
    if (corregir) campos.push({ nombre: 'marca', tipo: 'select', label: 'Marcación a corregir', valor: String(marcas[0].id_marcacion), opciones: marcas.map(m => [String(m.id_marcacion), `${nombres[m.tipo] || m.tipo} · ${m.timestamp} · Tramo ${m.id_tramo || 1}`]) });
    campos.push({ nombre: 'hora', tipo: 'time', label: corregir ? 'Valor nuevo · Hora' : 'Hora', obligatorio: true, valor: corregir ? marcas[0].timestamp.slice(11, 16) : sugerida || ahora });
    campos.push({ nombre: 'motivo', tipo: 'textarea', label: requiereMotivo ? 'Motivo obligatorio' : 'Motivo / Nota opcional', obligatorio: requiereMotivo });
    if (!corregir) campos.push({ nombre: 'apoyo', tipo: 'checkbox', label: 'Apoyo en la sede seleccionada', valor: false });
    return abrirDialogoHorarios({ titulo: corregir ? 'Proponer corrección' : nombres[tipo],
        texto: corregir ? 'Compara los valores y explica el cambio. La marca original se conserva para revisión.' : (confirmarMotivo ? 'Esta asistencia está confirmada. Registra un motivo obligatorio para crear una nueva versión en auditoría.' : 'Revisa la hora antes de guardar la marcación manual.'),
        contexto: [['Trabajador', nombreCompleto(trabajador)], ['Sede', obtenerSede(sedeId)?.nombre], ['Turno programado', horario?.horaInicio ? `${turno?.nombre || ''} · ${horario.horaInicio}–${horario.horaFin}` : 'Sin horario programado'], ['Fecha', fecha]],
        campos, guardar,
        montar(form) {
            let parametros = null;
            let marcasDelDia = marcas;
            const anterior = document.createElement('p'); anterior.className = 'horarios-value-comparison';
            const badge = document.createElement('p'); badge.className = 'horarios-tolerance-badge'; badge.setAttribute('role', 'status'); badge.hidden = true;
            form.querySelector('.horarios-dialog-fields').append(anterior, badge);
            const actualizar = () => {
                const marca = corregir ? marcas.find(m => String(m.id_marcacion) === form.elements.marca.value) : null;
                const tipoActual = marca?.tipo || tipo;
                const hora = form.elements.hora.value;
                anterior.textContent = marca ? `Valor anterior: ${marca.timestamp} → Valor nuevo: ${marca.timestamp.slice(0, 10)} ${hora}` : '';
                const tolerancia = Number(parametros?.tolerancia_entrada_minutos ?? turno?.toleranciaMinutos ?? 10);
                const anticipada = Number(parametros?.tolerancia_salida_anticipada_minutos ?? 0);
                const exceso = Number(parametros?.tolerancia_exceso_salida_minutos ?? 15);
                const retorno = Number(parametros?.tolerancia_retorno_minutos ?? 5);
                const refrigerio = Number(parametros?.refrigerio_minutos ?? 45);
                const salidaRefrigerio = marcasDelDia.find(m => m.tipo === 'refrigerio_salida' && (!marca || m.id_tramo === marca.id_tramo));
                let fuera = false;
                let detalle = '';
                if (horario && tipoActual === 'entrada') {
                    fuera = calcularTardanza(horario.horaInicio, hora, tolerancia, horario.horaFin) > 0;
                    detalle = `Entrada: tolerancia de ${tolerancia} min`;
                } else if (horario && tipoActual === 'salida') {
                    fuera = calcularSalidaAnticipada(horario.horaFin, hora) > anticipada || calcularHorasExtras(horario.horaFin, hora) > exceso;
                    detalle = `Salida: ${anticipada} min de anticipación / ${exceso} min de exceso`;
                } else if (tipoActual === 'refrigerio_retorno' && salidaRefrigerio) {
                    fuera = diferenciaMinutos(salidaRefrigerio.timestamp.slice(11, 16), hora) > refrigerio + retorno;
                    detalle = `Refrigerio: ${refrigerio} min + ${retorno} min de tolerancia`;
                }
                badge.hidden = !fuera;
                badge.textContent = `Fuera de tolerancia. ${detalle}. ${parametros ? 'Parámetros vigentes de la sede.' : 'Referencia del turno; pendiente de validar con la sede.'}`;
            };
            form.elements.hora.addEventListener('input', actualizar);
            if (corregir) form.elements.marca.addEventListener('change', () => {
                form.elements.hora.value = marcas.find(m => String(m.id_marcacion) === form.elements.marca.value).timestamp.slice(11, 16);
                actualizar();
            });
            actualizar();
            if (typeof fetch === 'function') {
                fetch('/api/rrhh/parametros').then(async response => {
                    if (!response.ok) return;
                    const data = await response.json();
                    parametros = (data.parametros || []).filter(p => Number(p.id_sede) === Number(sedeId) && p.vigente_desde <= fecha)
                        .sort((a, b) => b.vigente_desde.localeCompare(a.vigente_desde))[0] || null;
                    if (form.isConnected) actualizar();
                }).catch(() => {});
                if (!marcas.length && tipo === 'refrigerio_retorno') {
                    fetch('/api/asistencia/marcaciones?' + new URLSearchParams({ fecha, id_sede: sedeId })).then(async response => {
                        if (!response.ok) return;
                        const data = await response.json();
                        const rosterFicha = (data.plantilla || []).find(item => String(item.trabajadorId) === String(trabajador.id));
                        const marcaItem = (data.asistencia || []).find(item => {
                            if (rosterFicha?.id_ficha != null) return Number(item.id_ficha) === Number(rosterFicha.id_ficha);
                            if (trabajador.dni) return item.dni === trabajador.dni;
                            return Number(item.id_ficha) === Number(trabajador.id);
                        });
                        marcasDelDia = marcaItem?.tipos || [];
                        if (form.isConnected) actualizar();
                    }).catch(() => {});
                }
            }
        }
    });
}
