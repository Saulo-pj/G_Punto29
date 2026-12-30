/* =========================================================
   APP PRINCIPAL
========================================================= */


/* =========================================================
   INICIO
========================================================= */

document.addEventListener(

    "DOMContentLoaded",

    () => {

        inicializarAplicacion();

    }

);


/* =========================================================
   INICIALIZAR
========================================================= */

async function inicializarAplicacion() {
    try {
        await cargarCatalogosHorarios();
        await sincronizarAgendaConServidor();
    } catch (error) {
        console.error(error);
        mostrarErrorHorarios("No se pudo cargar la agenda. Recarga antes de editar.");
        return;
    }

    inicializarNavegacion();

    inicializarMenuAgenda();

    inicializarBotones();
    inicializarAgendaMatriz();

    inicializarFiltros();
    const areaFilter = document.querySelector('#filterArea');
    if (areaFilter) {
        areaFilter.replaceChildren(new Option('Todas las areas', ''));
        obtenerColeccion('areas').forEach(area => areaFilter.add(new Option(area.nombre, area.id)));
    }

    inicializarModal();

    renderizarTodo();
    // La matriz de Agenda concentra la edición planificada.
    inicializarSolicitudes();
    inicializarCierresReportes();

    aplicarAlcanceAgenda();
    aplicarPerfilAgenda();
    document.querySelectorAll("#filterArea, #searchWorker").forEach(el => el.addEventListener("input", renderizarTodo));
        const paramsAgenda = new URLSearchParams(location.search);
        if (paramsAgenda.has("crear_personal")) {
            document.querySelector('[data-section="trabajadores"]')?.click();
            cargarOpcionesTrabajador();
            configurarTabsTrabajador();
            const nombreBuscado = (paramsAgenda.get("nombre") || "").trim();
            const inputNombre = document.querySelector("#workerName");
            if (inputNombre && nombreBuscado) inputNombre.value = nombreBuscado;
            abrirModal("workerModal");
            try {
                paramsAgenda.delete("crear_personal");
                paramsAgenda.delete("nombre");
                const query = paramsAgenda.toString();
                history.replaceState(null, "", location.pathname + (query ? `?${query}` : "") + location.hash);
            } catch (_) {}
        }
}

function agendaEsAdminGeneral() {
    return (window.AGENDA_SCOPE || {}).role === "admin_general";
}

let edicionGeneralTrabajadores = false;

function alternarEdicionGeneralTrabajadores() {
    if (!agendaEsAdminGeneral()) return;
    edicionGeneralTrabajadores = !edicionGeneralTrabajadores;
    const boton = document.querySelector('#btnEditWorkers');
    boton?.setAttribute('aria-pressed', String(edicionGeneralTrabajadores));
    if (boton) boton.querySelector('span').textContent = edicionGeneralTrabajadores ? 'Terminar edición' : 'Editar general';
    document.querySelector('#section-trabajadores')?.classList.toggle('workers-editing', edicionGeneralTrabajadores);
    renderizarTrabajadores();
}

async function eliminarTrabajadorDefinitivamente(id) {
    if (!edicionGeneralTrabajadores || !agendaEsAdminGeneral()) return;
    const trabajador = obtenerTrabajador(id);
    if (!trabajador) return;
    const nombre = nombreCompleto(trabajador);
    const mensaje = trabajador.usuarioId
        ? `¿Estás seguro de eliminar a "${nombre}"? Se borrará su perfil de personal y también su cuenta de acceso. Esta acción no se puede deshacer.`
        : `¿Estás seguro de eliminar a "${nombre}"? Se borrará su perfil de personal. Esta acción no se puede deshacer.`;
    if (!await confirmarAccionHorarios(mensaje)) return;
    try {
        const respuesta = await fetch(`/api/horarios/trabajadores/${id}`, {
            method: 'DELETE', credentials: 'same-origin',
            headers: {'X-CSRFToken': window.CSRF_TOKEN || '' , 'Content-Type': 'application/json'},
            body: JSON.stringify({revision: agendaRevision, delete_account: true})
        });
        const resultado = await respuesta.json().catch(() => ({}));
        if (!respuesta.ok) throw new Error(resultado.message || 'No se pudo eliminar al trabajador.');
        if (resultado.revision) agendaRevision = resultado.revision;
        await sincronizarAgendaConServidor();
        renderizarTrabajadores();
        mostrarNotificacionHorarios(`${nombre} eliminado.`, 'success');
    } catch (error) {
        mostrarErrorHorarios(error.message || 'No se pudo eliminar al trabajador.');
    }
}

function agendaPuedeGestionarTurnos() {
    const role = (window.AGENDA_SCOPE || {}).role;
    if (["admin_general", "rrhh"].includes(role)) return true;
    return typeof agendaEsAdminGeneral === "function" && agendaEsAdminGeneral();
}

function agendaPuedeGestionarDatosSensibles() {
    return ["admin_general", "rrhh", "personal_rrhh", "recursos_humanos"].includes((window.AGENDA_SCOPE || {}).role);
}

function agendaPuedeGestionarDatosEsenciales() {
    return ["admin_general", "rrhh", "personal_rrhh", "recursos_humanos", "admin_sala", "admin_almacen"].includes((window.AGENDA_SCOPE || {}).role);
}

function agendaEsAdminSala() {
    return (window.AGENDA_SCOPE || {}).role === "admin_sala";
}

function configurarTabsTrabajador() {
    const tabs = Array.from(document.querySelectorAll("[data-worker-tab]"));
    const puedeConfidenciales = agendaPuedeGestionarDatosSensibles();
    const sensitiveTab = tabs.find(tab => tab.dataset.workerTab === "sensitive");
    if (sensitiveTab) {
        sensitiveTab.classList.toggle("is-hidden", !puedeConfidenciales);
        sensitiveTab.setAttribute("aria-hidden", puedeConfidenciales ? "false" : "true");
    }
    const sensitivePanel = document.querySelector("[data-worker-panel='sensitive']");
    if (sensitivePanel) sensitivePanel.classList.toggle("is-hidden", !puedeConfidenciales);
    tabs.forEach(tab => tab.addEventListener("click", () => {
        if (tab.classList.contains("is-hidden")) return;
        tabs.forEach(item => {
            const active = item === tab;
            item.classList.toggle("active", active);
            item.setAttribute("aria-selected", active ? "true" : "false");
        });
        document.querySelectorAll("[data-worker-panel]").forEach(panel => {
            panel.classList.toggle("active", panel.dataset.workerPanel === tab.dataset.workerTab);
        });
    }));
    const essentialTab = tabs.find(tab => tab.dataset.workerTab === "essential");
    essentialTab?.click();
}

function formatearNombreCatalogo(valor) {
    const texto = String(valor ?? "").replace(/_/g, " ").replace(/\s+/g, " ").trim();
    if (!texto) return "Sin asignar";
    return texto.toLowerCase().replace(/(^|[ -])([a-záéíóúñ])/g, (match, separador, letra) =>
        separador + letra.toUpperCase());
}

function aplicarPerfilAgenda() {
    const scope = window.AGENDA_SCOPE || {};
    const sede = obtenerSede(scope.sedeId);
    const turno = obtenerTurno(scope.turnoId);
    const titulo = document.querySelector("#agendaScopeTitle");
    if (titulo) titulo.textContent = agendaEsAdminGeneral() ? "Vista global de todas las sedes y turnos" : `Sede: ${escaparHTML(sede?.nombre || "-")} | Turno: ${escaparHTML(turno?.nombre || "-")}`;
    if (turno) agendaTurnoSeleccionado = (typeof esTurnoNoche === "function" ? esTurnoNoche(turno) : turno.nombre.toLowerCase().includes("noche")) ? "night" : "day";
    else agendaTurnoSeleccionado = "all";
    actualizarBotonesTurnoAgenda();
    if (!agendaEsAdminGeneral()) {
        document.querySelectorAll("#workerFilterSede, #agendaSedeFilter, #attendanceSedeFilter").forEach(select => { select.value = String(scope.sedeId || ""); select.disabled = true; });
        document.querySelectorAll("#workerLocation").forEach(select => { select.disabled = true; });
        document.querySelector("#workerLocation")?.parentElement?.classList.add("is-hidden");
        document.querySelector(".agenda-integrated")?.classList.add("agenda-restricted");
    }
    document.querySelectorAll(".admin-general-only:not(.confidential-only), .worker-restricted-hidden").forEach(elemento => elemento.classList.toggle("is-hidden", !agendaEsAdminGeneral()));
    document.querySelectorAll(".confidential-only").forEach(elemento => elemento.classList.toggle("is-hidden", !agendaPuedeGestionarDatosSensibles()));
    document.querySelectorAll(".essential-data-only").forEach(elemento => elemento.classList.toggle("is-hidden", !agendaPuedeGestionarDatosEsenciales()));
}

/* =========================================================
   RENDER GENERAL
========================================================= */

function renderizarTodo() {

    renderizarCalendario();

    renderizarTrabajadores();

    renderizarSedes();

    renderizarTurnos();

    renderizarDashboard();

    renderizarAsistencia();

    renderizarCatalogoCargosAreas();

}


/* =========================================================
   NAVEGACIÓN
========================================================= */

function inicializarNavegacion() {

    const botones =

        document.querySelectorAll(

            "[data-section]"

        );


    botones.forEach(boton => {

        boton.addEventListener(

            "click",

            () => {

                cambiarSeccion(

                    boton.dataset.section

                );

                if (boton.dataset.section === "dashboard" && typeof renderizarDashboard === "function") {
                    renderizarDashboard();
                }

            }

        );

    });

    document.querySelectorAll("[data-section-button]").forEach(boton => {
        boton.addEventListener("click", () => cambiarSeccion(boton.dataset.sectionButton));
    });

}


/* =========================================================
   CAMBIAR SECCIÓN
========================================================= */

function cambiarSeccion(nombre) {

    document

        .querySelectorAll(

            ".page-section"

        )

        .forEach(seccion => {

            seccion.classList.remove(

                "active"

            );

        });


    const objetivo =

        document.querySelector(

            `#section-${escaparHTML(nombre)}`

        );


    if (objetivo) {

        objetivo.classList.add(

            "active"

        );

    }


    document

        .querySelectorAll(

            "[data-section]"

        )

        .forEach(boton => {

            boton.classList.remove(

                "active"

            );

        });


    const botonActivo =

        document.querySelector(

            `[data-section="${escaparHTML(nombre)}"]`

        );


    if (botonActivo) {

        botonActivo.classList.add(

            "active"

        );

    }

    const titulos = {
        dashboard: ["Dashboard", "Resumen del personal y horarios"],
        agenda: ["Agenda de horarios", "Organiza los turnos, descansos, permisos y dobletes"],
        trabajadores: ["Trabajadores", "Gestiona la información y asignación del personal"],
        sedes: ["Sedes", "Administra las sedes disponibles"],
        turnos: ["Turnos y horarios", "Configura los turnos, bloques Día/Noche y horarios del personal"],
        cargos: ["Cargos y áreas", "Configura los cargos y áreas del personal"],
        reportes: ["Reportes", "Consulta y exporta información del personal"]
        ,asistencia: ["Asistencia", "Control de entradas, salidas, tardanzas y horas extras"]
    };
    const titulo = titulos[nombre];
    if (titulo) {
        const pageTitle = document.querySelector("#pageTitle");
        const pageDescription = document.querySelector("#pageDescription");
        if (pageTitle) pageTitle.textContent = titulo[0];
        if (pageDescription) pageDescription.textContent = titulo[1];
    }

    cerrarSidebarMobile();

}


/* =========================================================
   BOTONES
========================================================= */

function inicializarBotones() {


    /* -----------------------------------------------------
       BOTÓN HOY
    ----------------------------------------------------- */

    const hoy =

        document.querySelector(

            "#btnToday"

        );

    if (hoy) {

        hoy.addEventListener(

            "click",

            irAHoy

        );

    }


    /* -----------------------------------------------------
       ANTERIOR
    ----------------------------------------------------- */

    const anterior =

        document.querySelector(

            "#prevPeriod"

        );

    if (anterior) {

        anterior.addEventListener(

            "click",

            () => cambiarMes(-1)

        );

    }


    /* -----------------------------------------------------
       SIGUIENTE
    ----------------------------------------------------- */

    const siguiente =

        document.querySelector(

            "#nextPeriod"

        );

    if (siguiente) {

        siguiente.addEventListener(

            "click",

            () => cambiarMes(1)

        );

    }


    /* -----------------------------------------------------
       MES
    ----------------------------------------------------- */

    const mes =

        document.querySelector(

            "#btnMonthView"

        );

    if (mes) {

        mes.addEventListener(

            "click",

            () => {

                cambiarModoCalendario(

                    "mes"

                );

            }

        );

    }


    /* -----------------------------------------------------
       SEMANA
    ----------------------------------------------------- */

    const semana =

        document.querySelector(

            "#btnWeekView"

        );

    if (semana) {

        semana.addEventListener(

            "click",

            () => {

                cambiarModoCalendario(

                    "semana"

                );

            }

        );

    }


    /* -----------------------------------------------------
       MENU MOBILE
    ----------------------------------------------------- */

    const menu =

        document.querySelector(

            "#mobileMenuButton"

        );

    if (menu) {

        menu.addEventListener(

            "click",

            () => {

                document

                    .querySelector(

                        ".sidebar"

                    )

                    ?.classList.toggle(

                        "open"

                    );

            }

        );

    }

    document.querySelectorAll("#btnNewWorker, #btnAddWorker").forEach(boton => {
        boton.addEventListener("click", () => {
            trabajadorEditandoId = null;
            trabajadorConfidencialBase = {};
            document.querySelector("#workerForm")?.reset();
            document.querySelector("#workerModalTitle").textContent = "Nuevo trabajador";
            cargarOpcionesTrabajador();
            configurarTabsTrabajador();
            document.querySelector("#workerEditNotice")?.classList.remove("active");
            document.querySelectorAll("#workerForm input, #workerForm select").forEach(control => {
                if (!control.closest(".modal-footer")) control.disabled = false;
            });
            abrirModal("workerModal");
        });
    });
    document.querySelector("#btnWorkerTemplate")?.addEventListener("click", elegirMoldeTrabajadores);
    document.querySelector("#btnEditWorkers")?.addEventListener("click", alternarEdicionGeneralTrabajadores);
    document.querySelector("#btnImportWorkers")?.addEventListener("click", () => document.querySelector("#workerImportFile")?.click());
    document.querySelector("#workerImportFile")?.addEventListener("change", importarTrabajadoresExcel);
    document.querySelector("#btnExportWorkers")?.addEventListener("click", exportarTrabajadoresExcel);
    document.querySelector("#btnConfidentialData")?.addEventListener("click", abrirDatosConfidencialesTrabajadores);
    document.querySelector("#confidentialImportFile")?.addEventListener("change", importarDatosConfidencialesExcel);

    const fechaAsistencia = document.querySelector("#attendanceDate");
    if (fechaAsistencia) {
        fechaAsistencia.value = formatearFechaISO(new Date());
        fechaAsistencia.addEventListener("change", renderizarAsistencia);
    }
    const asistenciaSede = document.querySelector("#attendanceSedeFilter");
    const asistenciaTurno = document.querySelector("#attendanceTurnoFilter");
    if (asistenciaSede) {
        asistenciaSede.innerHTML = obtenerSedes().filter(item => item.estado === "activo").map(item => `<option value="${item.id}">${escaparHTML(item.nombre)}</option>`).join("");
        asistenciaSede.addEventListener("change", renderizarAsistencia);
    }
    if (asistenciaTurno) {
        asistenciaTurno.innerHTML = obtenerTurnos().filter(item => item.estado === "activo").map(item => `<option value="${item.id}">${escaparHTML(item.nombre)}</option>`).join("");
        asistenciaTurno.addEventListener("change", renderizarAsistencia);
    }
    document.querySelector("#exportAttendance")?.addEventListener("click", () => exportarAsistenciaExcel(document.querySelector("#attendanceDate")?.value));
    document.querySelector("#btnConfirmAttendance")?.addEventListener("click", confirmarAsistenciasActuales);
    document.querySelector("#btnUnlockAttendance")?.addEventListener("click", desbloquearAsistenciasActuales);

    document.querySelector("#btnExportDashboard")?.addEventListener("click", exportarResumenGeneralDashboard);
    document.querySelector("#section-dashboard .more-button")?.addEventListener("click", () => cambiarSeccion("reportes"));
    document.querySelectorAll("#section-reportes .report-card button").forEach((button, index) => {
        button.addEventListener("click", () => {
            if (index === 2) {
                const filas = obtenerTrabajadores().map(worker => [worker.nombre, worker.apellido, worker.dni, obtenerSede(worker.sedeId)?.nombre || "", obtenerTurno(worker.turnoId)?.nombre || ""]);
                exportarCSV("personal", ["Nombre", "Apellido", "DNI", "Sede", "Turno"], filas);
                return;
            }
            const inicio = new Date();
            inicio.setHours(0, 0, 0, 0);
            const dias = index === 0 ? new Date(inicio.getFullYear(), inicio.getMonth() + 1, 0).getDate() : 7;
            const filas = [];
            obtenerTrabajadores().forEach(worker => Array.from({ length: dias }, (_, dia) => {
                const fecha = new Date(inicio);
                fecha.setDate(index === 0 ? dia + 1 : inicio.getDate() + dia);
                const fechaISO = formatearFechaISO(fecha);
                const horario = obtenerHorarioReal(worker.id, fechaISO);
                filas.push([fechaISO, worker.nombre, worker.apellido, horario?.sede || "", horario?.turno || "", horario?.estado || "", horario?.horaInicio || "", horario?.horaFin || ""]);
            }));
            exportarCSV(index === 0 ? "horario-mensual" : "horario-semanal", ["Fecha", "Nombre", "Apellido", "Sede", "Turno", "Estado", "Entrada", "Salida"], filas);
        });
    });

    document.querySelectorAll("#btnAddLocation, #btnAddLocationCard").forEach(button => button.addEventListener("click", () => abrirFormularioGestion("sede")));
    document.querySelectorAll("#btnAddShift, #btnAddShiftCard").forEach(button => button.addEventListener("click", () => abrirFormularioGestion("turno")));
    document.querySelector("#btnAddPosition")?.addEventListener("click", () => abrirFormularioGestion("cargo"));
    document.querySelector("#workerForm")?.addEventListener("submit", guardarTrabajadorFormulario);
    cargarOpcionesTrabajador();
    configurarTabsTrabajador();

}


/* =========================================================
   SIDEBAR MOBILE
========================================================= */

function cerrarSidebarMobile() {

    document

        .querySelector(

            ".sidebar"

        )

        ?.classList.remove(

            "open"

        );

        document.querySelector(".agenda-side-nav")?.classList.remove("is-open");
        document.querySelector("#agendaNavToggle")?.classList.remove("is-open");

}


/* =========================================================
   FILTROS
========================================================= */

function inicializarFiltros() {

    const buscar =

        document.querySelector(

            "#workerSearch"

        );


    if (buscar) {

        buscar.addEventListener(

            "input",

            renderizarTrabajadores

        );

    }


    const sede =

        document.querySelector(

            "#workerFilterSede"

        );


    if (sede) {

        sede.addEventListener(

            "change",

            renderizarTrabajadores

        );

    }


    const turno =

        document.querySelector(

            "#agendaSedeFilter"

        );


    if (turno) {

        turno.addEventListener(

            "change",

            renderizarCalendario

        );

    }


    const area =

        document.querySelector(

            "#workerFilterStatus"

        );


    if (area) {

        area.addEventListener(

            "change",

            renderizarTrabajadores

        );

    }

    const agendaTurnos = document.querySelectorAll("[data-agenda-turno]");
    agendaTurnos.forEach(boton => boton.addEventListener("click", () => {
        const valor = boton.dataset.agendaTurno;
        agendaTurnoSeleccionado = (valor !== "all" && agendaTurnoSeleccionado === valor) ? "all" : valor;
        actualizarBotonesTurnoAgenda();
        renderizarCalendario();
    }));
    actualizarBotonesTurnoAgenda();
    const agendaSede = document.querySelector("#agendaSedeFilter");
    if (agendaSede) {
        agendaSede.innerHTML = obtenerSedes().filter(sede => sede.estado === "activo").map(sede => `<option value="${sede.id}">${escaparHTML(sede.nombre)}</option>`).join("");
        agendaSede.addEventListener("change", renderizarCalendario);
    }

    const workerSede = document.querySelector("#workerFilterSede");
    const workerTurno = document.querySelector("#workerFilterTurno");
    const workerArea = document.querySelector("#workerFilterArea");
    const workerSubarea = document.querySelector("#workerFilterSubarea");
    const workerStatus = document.querySelector("#workerFilterStatus");
    if (workerTurno) workerTurno.addEventListener("change", renderizarTrabajadores);
    if (workerArea) workerArea.addEventListener("change", () => {
        actualizarOpcionesFiltroSubarea();
        renderizarTrabajadores();
    });
    if (workerSubarea) workerSubarea.addEventListener("change", renderizarTrabajadores);
    poblarFiltrosTrabajadores();

}


/* =========================================================
   HELPERS VISUALES DE TABLAS (TRABAJADORES Y ASISTENCIA)
========================================================= */

function obtenerInicialesTrabajador(trabajador) {
    const n = String(trabajador?.nombre || trabajador?.nombres || "").trim();
    const a = String(trabajador?.apellido || trabajador?.apellidos || "").trim();
    const ini = (n.charAt(0) + a.charAt(0)).toUpperCase();
    return ini || "?";
}

function claseAvatarTrabajador(trabajador) {
    const seed = Math.abs(Number(trabajador?.areaId || 0) * 3 + Number(trabajador?.sedeId || 0) * 7 + Number(trabajador?.id || 0));
    return `avatar-tone-${seed % 6}`;
}

function renderizarAvatarTrabajador(trabajador, extraClass = "") {
    const iniciales = obtenerInicialesTrabajador(trabajador);
    const avatarTone = claseAvatarTrabajador(trabajador);
    const foto = String(trabajador?.fotoOficial || trabajador?.fotoUrl || "").trim();
    const classes = ["worker-avatar-soft", avatarTone, extraClass, foto ? "is-photo" : ""].filter(Boolean).join(" ");
    if (foto) {
        return `<div class="${classes}"><img src="${escaparHTML(foto)}" alt="" loading="lazy" decoding="async"></div>`;
    }
    return `<div class="${classes}">${escaparHTML(iniciales)}</div>`;
}

function clasificarTipoTurno(nombreTurno) {
    const norm = String(nombreTurno || "").toLowerCase().normalize("NFD").replace(/[\u0300-\u036f]/g, "");
    if (/\b(dia|manana)\b/.test(norm)) return { clase: "shift-day", icono: "fa-sun" };
    if (/\bnoche\b/.test(norm)) return { clase: "shift-night", icono: "fa-moon" };
    return { clase: "shift-custom", icono: "fa-clock" };
}

function renderizarBadgeTurno(nombreTurno) {
    const etiqueta = nombreTurno ? formatearNombreCatalogo(nombreTurno) : "Sin turno";
    if (!nombreTurno) {
        return `<span class="table-chip chip-descanso-empty">Sin turno</span>`;
    }
    const info = clasificarTipoTurno(nombreTurno);
    return `<span class="shift-badge ${info.clase}"><i class="fa-solid ${info.icono}" aria-hidden="true"></i>${escaparHTML(etiqueta)}</span>`;
}

function formatearDescansoTrabajador(diaDescanso) {
    const listaDias = (typeof NOMBRES_DIAS !== "undefined" && Array.isArray(NOMBRES_DIAS))
        ? NOMBRES_DIAS
        : ["Domingo", "Lunes", "Martes", "Miércoles", "Jueves", "Viernes", "Sábado"];
    if (diaDescanso === null || diaDescanso === undefined || diaDescanso === "") {
        return { texto: "Sin asignar", vacio: true };
    }
    if (typeof diaDescanso === "number" || /^\d+$/.test(String(diaDescanso).trim())) {
        const idx = Number(diaDescanso);
        if (idx >= 0 && idx < listaDias.length && listaDias[idx]) {
            return { texto: listaDias[idx], vacio: false };
        }
        return { texto: "Sin asignar", vacio: true };
    }
    const texto = String(diaDescanso).trim();
    if (!texto || texto.toLowerCase() === "undefined" || texto.toLowerCase() === "null") {
        return { texto: "Sin asignar", vacio: true };
    }
    return { texto: formatearNombreCatalogo(texto), vacio: false };
}

function renderizarBadgeEstadoTrabajador(estadoRaw) {
    const estado = String(estadoRaw || "activo").toLowerCase().trim();
    if (estado === "activo") {
        return `<span class="status-badge activo"><i class="fa-solid fa-circle-check" aria-hidden="true"></i>Activo</span>`;
    }
    if (estado === "vacaciones") {
        return `<span class="status-badge vacaciones"><i class="fa-solid fa-umbrella-beach" aria-hidden="true"></i>Vacaciones</span>`;
    }
    if (estado === "cesado") {
        return `<span class="status-badge cesado"><i class="fa-solid fa-user-slash" aria-hidden="true"></i>Cesado</span>`;
    }
    return `<span class="status-badge inactive"><i class="fa-solid fa-circle-minus" aria-hidden="true"></i>Inactivo</span>`;
}

function actualizarOpcionesFiltroSubarea() {
    const subareaSelect = document.querySelector("#workerFilterSubarea");
    if (!subareaSelect) return;
    const areaId = document.querySelector("#workerFilterArea")?.value || "all";
    const previo = subareaSelect.value || "all";
    const todas = (obtenerColeccion("subareas") || []).filter(item => item.estado !== "inactivo");
    const filtradas = areaId && areaId !== "all"
        ? todas.filter(item => String(item.areaId) === String(areaId))
        : todas;
    subareaSelect.innerHTML = `<option value="all">Todos</option>` + filtradas
        .map(item => `<option value="${item.id}">${escaparHTML(formatearNombreCatalogo(item.nombre))}</option>`)
        .join("");
    if (filtradas.some(item => String(item.id) === String(previo))) {
        subareaSelect.value = previo;
    } else {
        subareaSelect.value = "all";
    }
}

function poblarFiltrosTrabajadores() {
    const sedeSelect = document.querySelector("#workerFilterSede");
    const turnoSelect = document.querySelector("#workerFilterTurno");
    const areaSelect = document.querySelector("#workerFilterArea");
    const rellenar = (select, lista, labelTodos) => {
        if (!select) return;
        const previo = select.value || "all";
        select.innerHTML = `<option value="all">${labelTodos}</option>` + lista
            .map(item => `<option value="${item.id}">${escaparHTML(formatearNombreCatalogo(item.nombre))}</option>`)
            .join("");
        if (previo !== "all" && lista.some(item => String(item.id) === String(previo))) {
            select.value = previo;
        }
    };
    rellenar(sedeSelect, (obtenerSedes() || []).filter(item => item.estado !== "inactivo"), "Todas");
    rellenar(turnoSelect, (obtenerTurnos() || []).filter(item => item.estado !== "inactivo"), "Todos");
    rellenar(areaSelect, (obtenerColeccion("areas") || []).filter(item => item.estado !== "inactivo"), "Todas");
    if (!agendaEsAdminGeneral() && sedeSelect) {
        sedeSelect.value = String(window.AGENDA_SCOPE?.sedeId || "");
        sedeSelect.disabled = true;
    }
    actualizarOpcionesFiltroSubarea();
}


/* =========================================================
   RENDER TRABAJADORES
========================================================= */

function renderizarTrabajadores() {

    const tabla = document.querySelector("#workersTableBody");
    if (!tabla) return;

    poblarFiltrosTrabajadores();

    const valorFiltro = selector => {
        const valor = document.querySelector(selector)?.value || "";
        return valor === "all" ? "" : valor;
    };

    const esGeneral = typeof agendaEsAdminGeneral === "function" ? agendaEsAdminGeneral() : true;
    const trabajadores = filtrarTrabajadores({
        texto: document.querySelector("#workerSearch")?.value || "",
        sedeId: esGeneral ? valorFiltro("#workerFilterSede") : (window.AGENDA_SCOPE || {}).sedeId,
        turnoId: valorFiltro("#workerFilterTurno") || (esGeneral ? "" : (window.AGENDA_SCOPE || {}).turnoId),
        areaId: valorFiltro("#workerFilterArea"),
        subareaId: valorFiltro("#workerFilterSubarea"),
        estado: valorFiltro("#workerFilterStatus")
    });

    if (!trabajadores.length) {
        tabla.innerHTML = `<tr><td colspan="9" style="text-align:center;padding:24px;color:#6b655b;">No se encontraron trabajadores con los filtros seleccionados.</td></tr>`;
        return;
    }

    const areasCatalogo = obtenerColeccion("areas") || [];
    const subareasCatalogo = obtenerColeccion("subareas") || [];

    tabla.innerHTML = trabajadores.map(trabajador => {
        const sede = obtenerSede(trabajador.sedeId);
        const turno = obtenerTurno(trabajador.turnoId);
        const area = areasCatalogo.find(a => Number(a.id) === Number(trabajador.areaId));
        const subarea = subareasCatalogo.find(s => Number(s.id) === Number(trabajador.subareaId));
        const cargosTexto = obtenerNombresCargos(trabajador);
        const descanso = formatearDescansoTrabajador(trabajador.diaDescanso);

        return `
            <tr>
                <td>
                    <div class="worker-table-info">
                        ${renderizarAvatarTrabajador(trabajador)}
                        <div>
                            <strong>
                                <button class="worker-name-button" type="button" onclick="abrirPerfilTrabajador(${trabajador.id})">
                                    ${escaparHTML(nombreCompleto(trabajador))}
                                </button>
                            </strong>
                            <small>${subarea ? escaparHTML(formatearNombreCatalogo(subarea.nombre)) + " · " : ""}Contacto: ${escaparHTML(trabajador.telefono || "Sin dato")}</small>
                        </div>
                    </div>
                </td>
                <td class="time-cell">${escaparHTML(trabajador.dni || "Sin asignar")}</td>
                <td>${cargosTexto ? `<span class="table-chip chip-position">${escaparHTML(formatearNombreCatalogo(cargosTexto))}</span>` : `<span class="table-chip chip-descanso-empty">Sin asignar</span>`}</td>
                <td>${area ? `<span class="table-chip chip-area">${escaparHTML(formatearNombreCatalogo(area.nombre))}</span>` : `<span class="table-chip chip-descanso-empty">Sin asignar</span>`}</td>
                <td>${escaparHTML(sede?.nombre || "Sin sede")}</td>
                <td>${renderizarBadgeTurno(turno?.nombre)}</td>
                <td><span class="table-chip chip-descanso ${descanso.vacio ? "chip-descanso-empty" : ""}">${escaparHTML(descanso.texto)}</span></td>
                <td>${renderizarBadgeEstadoTrabajador(trabajador.estado)}</td>
                <td>
                    <div class="table-actions-group" ${edicionGeneralTrabajadores ? '' : 'hidden'}>
                        <button
                            class="table-action"
                            type="button"
                            title="Editar trabajador"
                            aria-label="Editar trabajador"
                            onclick="abrirEditarTrabajador(${trabajador.id})"
                        >
                            <i class="fa-solid fa-pen"></i>
                        </button>
                        ${agendaEsAdminGeneral() ? `<button class="table-action danger" type="button" title="Eliminar trabajador" aria-label="Eliminar trabajador" onclick="eliminarTrabajadorDefinitivamente(${trabajador.id})"><i class="fa-solid fa-trash"></i></button>` : ''}
                    </div>
                </td>
            </tr>
        `;
    }).join("");

}


/* =========================================================
   RENDER SEDES
========================================================= */

function renderizarSedes() {

    const contenedor =

        document.querySelector(

            "#locationsContainer"

        );


    if (!contenedor) return;


    const sedes =

        obtenerSedes()

            .filter(

                s => s.estado === "activo"

            );


    contenedor.innerHTML =

        sedes

            .map(

                sede => `

                    <div class="management-card">

                        <div

                            class="management-card-header"

                        >

                            <div

                                class="management-icon building"

                            >

                                <i

                                    class="fa-solid fa-building"

                                ></i>

                            </div>

                        </div>


                        <h3>

                            ${escaparHTML(sede.nombre)}

                        </h3>


                        <p>

                            ${escaparHTML(sede.direccion || "")}

                        </p>


                        <div

                            class="management-info"

                        >

                            <span>

                                <i

                                    class="fa-solid fa-users"

                                ></i>

                                ${

                                    obtenerTrabajadores()

                                        .filter(

                                            t =>

                                                Number(

                                                    t.sedeId

                                                ) ===

                                                Number(

                                                    sede.id

                                                )

                                        )

                                        .length

                                }

                                trabajadores

                            </span>

                        </div>


                        <button

                            class="btn btn-secondary btn-small"

                            onclick="abrirEditarSede(${sede.id})"

                        >

                            <i

                                class="fa-solid fa-pen"

                            ></i>

                            Editar

                        </button>

                    </div>

                `

            )

            .join("");

}


/* =========================================================
   RENDER TURNOS
========================================================= */

function renderizarTurnos() {
    const contenedor = document.querySelector("#shiftsContainer");
    if (!contenedor) return;

    const turnos = typeof obtenerTurnos === "function" ? obtenerTurnos() : [];
    const puedeGestionar = agendaPuedeGestionarTurnos();
    const btnAgregar = document.querySelector("#btnAddShift");
    const avisoLectura = document.querySelector("#shiftReadOnlyNotice");
    if (btnAgregar) {
        btnAgregar.classList.toggle("is-hidden", !puedeGestionar);
        btnAgregar.disabled = !puedeGestionar;
    }
    if (avisoLectura) avisoLectura.classList.toggle("is-hidden", puedeGestionar);

    if (!turnos.length) {
        contenedor.innerHTML = `<div class="shift-empty-state"><i class="fa-regular fa-clock" aria-hidden="true"></i><strong>Sin turnos configurados</strong><span>${puedeGestionar ? "Usa + Nuevo turno para crear el primer turno del local." : "Aún no hay turnos disponibles para mostrar."}</span></div>`;
        return;
    }

    contenedor.innerHTML = turnos.map(turno => {
        const activo = String(turno.estado || "activo").toLowerCase() !== "inactivo";
        const bloque = typeof obtenerBloqueTurno === "function"
            ? obtenerBloqueTurno(turno)
            : (String(turno.bloque || turno.nombre || "").toLowerCase().includes("noche") ? "Noche" : "Día");
        const esNoche = bloque === "Noche";
        const esCanonico = typeof esTurnoCanonico === "function" ? esTurnoCanonico(turno) : false;
        const duracion = typeof formatearDuracionTurno === "function" ? formatearDuracionTurno(turno) : "-- h";
        const nombre = String(turno.nombre || "Turno sin nombre").trim();
        const horaInicio = String(turno.horaInicio || "--:--");
        const horaFin = String(turno.horaFin || "--:--");
        const idTurno = escaparHTML(String(turno.id));
        const acciones = puedeGestionar
            ? `<div class="shift-card-actions">
                    <button type="button" class="btn btn-secondary btn-small" data-shift-edit="${idTurno}"><i class="fa-solid fa-pen" aria-hidden="true"></i> Editar</button>
                    <button type="button" class="btn btn-small ${activo ? "btn-shift-deactivate" : "btn-shift-activate"}" data-shift-toggle="${idTurno}" data-shift-active="${activo ? "1" : "0"}"><i class="fa-solid ${activo ? "fa-circle-pause" : "fa-circle-play"}" aria-hidden="true"></i> ${activo ? "Desactivar" : "Activar"}</button>
                </div>`
            : `<span class="shift-action-readonly"><i class="fa-solid fa-lock" aria-hidden="true"></i> Solo lectura</span>`;

        return `<article class="shift-config-card ${esNoche ? "is-night" : "is-day"} ${activo ? "is-active" : "is-inactive"}" data-shift-id="${idTurno}">
                <div class="shift-card-top">
                    <span class="shift-card-icon ${esNoche ? "is-night" : "is-day"}"><i class="fa-solid ${esNoche ? "fa-moon" : "fa-sun"}" aria-hidden="true"></i></span>
                    <div class="shift-card-copy">
                        <h3>${escaparHTML(nombre)}</h3>
                        <div class="shift-card-tags">
                            <span class="shift-block-tag ${esNoche ? "is-night" : "is-day"}"><i class="fa-solid ${esNoche ? "fa-moon" : "fa-sun"}" aria-hidden="true"></i> ${escaparHTML(bloque)}</span>
                            <span class="shift-kind-tag">${esCanonico ? "Principal" : "Personalizado"}</span>
                        </div>
                    </div>
                    <span class="status-badge ${activo ? "active" : "inactive"}">${activo ? "Activo" : "Inactivo"}</span>
                </div>
                <div class="shift-card-schedule">
                    <div class="shift-card-hours"><i class="fa-regular fa-clock" aria-hidden="true"></i><strong>${escaparHTML(horaInicio)} – ${escaparHTML(horaFin)}</strong></div>
                    <span class="shift-duration-pill"><i class="fa-solid fa-hourglass-half" aria-hidden="true"></i> ${escaparHTML(duracion)}</span>
                </div>
                ${acciones}
            </article>`;
    }).join("");

    contenedor.querySelectorAll("[data-shift-edit]").forEach(boton => {
        boton.addEventListener("click", () => abrirEditarTurno(boton.dataset.shiftEdit));
    });
    contenedor.querySelectorAll("[data-shift-toggle]").forEach(boton => {
        boton.addEventListener("click", () => cambiarEstadoTurnoHorario(boton.dataset.shiftToggle, boton.dataset.shiftActive !== "1"));
    });
}


/* =========================================================
   DASHBOARD
========================================================= */

function renderizarDashboard() {
    pintarDashboard();
    solicitarResumenDashboardServidor();
}

let dashboardResumenServidor = null;
let dashboardServidorCargando = false;
let dashboardServidorUltimoIntento = 0;
let dashboardActividadTab = "cambios";
let dashboardUltimoSnapshot = null;
const DASHBOARD_SERVIDOR_TTL = 20000;

function dashboardEscapar(valor) {
    return typeof escaparHTML === "function" ? escaparHTML(valor) : String(valor ?? "").replace(/[&<>'"]/g, caracter => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", "'": "&#39;", '"': "&quot;" }[caracter]));
}

function dashboardPlural(cantidad, singular, plural) {
    return Number(cantidad) === 1 ? singular : plural;
}

function dashboardHoyISO() {
    const servidor = dashboardResumenServidor?.hoy;
    if (servidor && /^\d{4}-\d{2}-\d{2}$/.test(servidor)) return servidor;
    return formatearFechaISO(new Date());
}

function dashboardMinutosHora(hora) {
    if (!hora || !/^\d{2}:\d{2}$/.test(String(hora))) return null;
    const [horas, minutos] = String(hora).split(":").map(Number);
    return horas * 60 + minutos;
}

function dashboardHoraActualMinutos() {
    const servidor = dashboardResumenServidor?.hora;
    if (servidor && /^\d{2}:\d{2}$/.test(servidor)) return dashboardMinutosHora(servidor);
    const ahora = new Date();
    try {
        const partes = new Intl.DateTimeFormat("en-GB", { timeZone: "America/Lima", hour: "2-digit", minute: "2-digit", hour12: false }).formatToParts(ahora);
        const horas = Number(partes.find(parte => parte.type === "hour")?.value || 0);
        const minutos = Number(partes.find(parte => parte.type === "minute")?.value || 0);
        return horas * 60 + minutos;
    } catch (_) {
        return ahora.getHours() * 60 + ahora.getMinutes();
    }
}

function dashboardIniciales(nombre) {
    const partes = String(nombre || "").trim().split(/[\s.]+/).filter(Boolean);
    if (!partes.length) return "?";
    if (partes.length === 1) return partes[0].slice(0, 2).toUpperCase();
    return (partes[0][0] + partes[partes.length - 1][0]).toUpperCase();
}

function dashboardNombreCorto(trabajador) {
    const nombre = String(trabajador?.nombre || "").trim();
    const apellido = String(trabajador?.apellido || "").trim();
    if (!nombre && !apellido) return "Sin nombre";
    const inicial = nombre ? `${nombre[0].toUpperCase()}.` : "";
    return [inicial, apellido].filter(Boolean).join(" ") || nombre;
}

function dashboardFechaCorta(iso) {
    const match = /^(\d{4})-(\d{2})-(\d{2})/.exec(String(iso || ""));
    if (!match) return String(iso || "");
    const [, anio, mes, dia] = match;
    const meses = typeof NOMBRES_MESES !== "undefined" ? NOMBRES_MESES : [];
    const nombreMes = String(meses[Number(mes) - 1] || mes).slice(0, 3);
    return `${dia} ${nombreMes} ${anio}`;
}

function dashboardTiempoRelativo(timestamp) {
    if (!timestamp) return "";
    const ms = Date.parse(timestamp);
    if (!Number.isFinite(ms)) return "";
    const diferencia = Math.max(0, Date.now() - ms);
    const minutos = Math.floor(diferencia / 60000);
    if (minutos < 1) return "Ahora";
    if (minutos < 60) return `Hace ${minutos}m`;
    const horas = Math.floor(minutos / 60);
    if (horas < 24) return `Hace ${horas}h`;
    const dias = Math.floor(horas / 24);
    if (dias === 1) return "Ayer";
    if (dias < 7) return `Hace ${dias}d`;
    try {
        const fecha = new Date(ms);
        const meses = typeof NOMBRES_MESES !== "undefined" ? NOMBRES_MESES : [];
        return `${fecha.getDate()} ${String(meses[fecha.getMonth()] || "").slice(0, 3)}`;
    } catch (_) {
        return `Hace ${dias}d`;
    }
}

function dashboardBloqueHorario(horario) {
    if (typeof obtenerBloqueHorario === "function") {
        try { return obtenerBloqueHorario(horario); } catch (_) { /* usa respaldo */ }
    }
    const turno = typeof obtenerTurno === "function" ? obtenerTurno(horario?.turnoId) : null;
    return /noche|tarde/i.test(String(turno?.nombre || horario?.turno || "")) ? "Noche" : "Día";
}

function dashboardClasificarTrabajador(horario, outcome, minutosActuales) {
    const estado = String(horario?.estado || "").toLowerCase();
    if (estado === "descanso") return "descanso";
    if (estado === "vacaciones") return "vacaciones";
    if (["permiso", "licencia", "suspensión", "suspension", "incapacidad"].includes(estado)) return "permiso";
    if (estado === "falta") return "falta";
    if (estado !== "trabaja") return "permiso";
    if (outcome) {
        const estadoMarcacion = String(outcome.estado || "").toLowerCase();
        if (estadoMarcacion === "falta") return "falta";
        if (estadoMarcacion === "descanso") return "descanso";
        if (outcome.horaEntrada) return "trabajando";
    }
    let inicio = dashboardMinutosHora(horario?.horaInicio);
    if (inicio === null) {
        const turno = typeof obtenerTurno === "function" ? obtenerTurno(horario?.turnoId) : null;
        inicio = dashboardMinutosHora(turno?.horaInicio);
    }
    if (inicio !== null && minutosActuales !== null && minutosActuales < inicio) return "por_ingresar";
    return "trabajando";
}

function dashboardMapaAsistencia(hoy) {
    const mapa = new Map();
    const servidor = Array.isArray(dashboardResumenServidor?.asistencia) ? dashboardResumenServidor.asistencia : [];
    servidor.forEach(item => {
        if (item && item.fecha === hoy) mapa.set(String(item.trabajadorId), item);
    });
    if (typeof obtenerAsistencias === "function") {
        obtenerAsistencias().forEach(item => {
            if (!item || item.fecha !== hoy) return;
            const clave = String(item.trabajadorId);
            if (!mapa.has(clave)) mapa.set(clave, item);
        });
    }
    return mapa;
}

function dashboardNombreSede(sede, respaldo = "Sede") {
    const nombre = formatearNombreCatalogo(sede?.nombre || respaldo);
    return /^oficina(\s*\/?\s*admin(istraci[oó]n)?)?$/i.test(nombre) ? "Oficina / Admin" : nombre;
}

function dashboardActividadLocal() {
    const historial = obtenerColeccion("historial")
        .filter(item => item && (item.fecha || item.timestamp || item.fechaHora))
        .slice()
        .sort((a, b) => String(b.timestamp || b.fechaHora || b.fecha).localeCompare(String(a.timestamp || a.fechaHora || a.fecha)))
        .slice(0, 6);
    return historial.map((item, index) => {
        const actor = item.usuario || "Sistema";
        const tipo = String(item.tipo || "actualizacion").replaceAll("_", " ");
        return {
            id: `local-${item.id || index}`,
            timestamp: item.timestamp || item.fechaHora || (item.fecha ? `${item.fecha}T12:00:00` : ""),
            actor,
            actorRol: "",
            initials: dashboardIniciales(actor),
            icon: "fa-clock-rotate-left",
            tone: "blue",
            texto: item.detalle || item.motivo || `Cambio registrado (${tipo})`
        };
    });
}

function solicitarResumenDashboardServidor(forzar = false) {
    if (typeof fetch !== "function" || typeof horariosJson !== "function") return;
    if (dashboardServidorCargando) return;
    const ahora = Date.now();
    if (!forzar && dashboardResumenServidor && ahora - dashboardServidorUltimoIntento < DASHBOARD_SERVIDOR_TTL) return;
    dashboardServidorCargando = true;
    dashboardServidorUltimoIntento = ahora;
    horariosJson("/api/horarios/dashboard")
        .then(data => {
            if (data && typeof data === "object") {
                dashboardResumenServidor = data;
                pintarDashboard();
            }
        })
        .catch(() => { /* se conserva el resumen local */ })
        .finally(() => { dashboardServidorCargando = false; });
}

function pintarDashboard() {
    const trabajadores = obtenerTrabajadores().filter(t => t.estado === "activo");
    const hoy = dashboardHoyISO();
    const minutosActuales = dashboardHoraActualMinutos();
    const mapaAsistencia = dashboardMapaAsistencia(hoy);
    const items = typeof obtenerTrabajadoresDelDia === "function"
        ? obtenerTrabajadoresDelDia(hoy)
        : trabajadores.map(trabajador => ({ trabajador, horario: obtenerHorarioReal(trabajador.id, hoy) }));
    const detalle = items.map(({ trabajador, horario }) => {
        const h = horario || { estado: "trabaja", tipo: "trabaja", turnoId: trabajador.turnoId, sedeId: trabajador.sedeId };
        const outcome = mapaAsistencia.get(String(trabajador.id)) || null;
        return {
            trabajador,
            horario: h,
            outcome,
            categoria: dashboardClasificarTrabajador(h, outcome, minutosActuales),
            bloque: dashboardBloqueHorario(h)
        };
    });
    const porCategoria = { trabajando: [], por_ingresar: [], descanso: [], falta: [], permiso: [], vacaciones: [] };
    detalle.forEach(item => { (porCategoria[item.categoria] || porCategoria.permiso).push(item); });

    const resumen = contarTrabajadoresDelDia(hoy);
    const total = trabajadores.length;
    const trabajando = porCategoria.trabajando.length;
    const porIngresar = porCategoria.por_ingresar.length;
    const descansos = porCategoria.descanso.length;
    const permisos = porCategoria.permiso.length;
    const vacaciones = porCategoria.vacaciones.length;
    const faltas = porCategoria.falta.length;
    const enFunciones = trabajando + porIngresar;
    const asistenciaPct = total ? Math.round(enFunciones / total * 100) : 0;
    const apoyosHoy = detalle.filter(item => item.horario.tipo === "apoyo").length;
    const enSede = Math.max(0, total - apoyosHoy);
    const mesActual = hoy.slice(0, 7);
    const altasLocal = trabajadores.filter(t => String(t.fechaIngreso || "").startsWith(mesActual)).length;
    const altasMes = Number.isFinite(Number(dashboardResumenServidor?.altasMes)) ? Number(dashboardResumenServidor.altasMes) : altasLocal;

    const programados = detalle.filter(item => String(item.horario.estado || "").toLowerCase() === "trabaja");
    const diaItems = programados.filter(item => item.bloque !== "Noche");
    const nocheItems = programados.filter(item => item.bloque === "Noche");
    const diaPresentes = diaItems.filter(item => item.categoria === "trabajando").length;
    const diaPct = diaItems.length ? Math.round(diaPresentes / diaItems.length * 100) : 0;
    const nochePendientes = nocheItems.filter(item => item.categoria === "por_ingresar").length;
    const turnoNoche = obtenerTurnos().find(turno => turno.estado !== "inactivo" && (typeof obtenerBloqueTurno === "function" ? obtenerBloqueTurno(turno) : (/noche/i.test(turno.nombre || "") ? "Noche" : "Día")) === "Noche");
    const horaEntradaNoche = turnoNoche?.horaInicio || nocheItems.map(item => item.horario.horaInicio).find(Boolean) || "";

    const dobletesItems = detalle.filter(item => item.horario.doblete);
    const dobletesCount = Number(resumen.dobletes || dobletesItems.length || 0);
    const horasExtra = dobletesItems.reduce((suma, item) => {
        const extraId = item.horario.doblete?.turnoId || item.horario.turnoExtraId || item.horario.segundoTurnoId;
        const turnoExtra = extraId ? obtenerTurno(extraId) : null;
        const minutos = typeof duracionTurnoMinutos === "function" ? duracionTurnoMinutos(turnoExtra) : 0;
        return suma + (minutos ? minutos / 60 : 0);
    }, 0);

    const areas = obtenerColeccion("areas");
    const areaNombre = id => areas.find(area => Number(area.id) === Number(id))?.nombre || "";
    const conteoAreas = {};
    porCategoria.descanso.forEach(item => {
        const nombre = formatearNombreCatalogo(areaNombre(item.trabajador.areaId) || "Sin área");
        conteoAreas[nombre] = (conteoAreas[nombre] || 0) + 1;
    });
    const descansoSub = Object.entries(conteoAreas).sort((a, b) => b[1] - a[1]).slice(0, 3).map(([nombre, cantidad]) => `${cantidad} de ${nombre}`).join(" · ") || "Sin descansos programados";
    const nombresCortos = lista => {
        const nombres = lista.map(item => dashboardNombreCorto(item.trabajador));
        return nombres.length > 4 ? `${nombres.slice(0, 4).join(", ")} +${nombres.length - 4}` : nombres.join(", ");
    };

    const permisosJson = obtenerColeccion("permisos").filter(p => p && p.fechaInicio && p.fechaFin && p.fechaInicio <= hoy && hoy <= p.fechaFin);
    const permisoDe = trabajador => permisosJson.find(p => Number(p.trabajadorId) === Number(trabajador?.id));
    const tipoPermiso = porCategoria.permiso.map(item => formatearNombreCatalogo(permisoDe(item.trabajador)?.tipo || item.horario.estado || "Permiso")).find(Boolean) || "Permiso";
    const permisosSub = permisos ? `${permisos} ${dashboardPlural(permisos, "aprobado", "aprobados")} · ${tipoPermiso}` : "Sin permisos activos";
    const permisosNombres = porCategoria.permiso.map(item => nombreCompleto(item.trabajador)).join(", ");

    let finVacaciones = "";
    porCategoria.vacaciones.forEach(item => {
        const permiso = permisosJson.find(p => Number(p.trabajadorId) === Number(item.trabajador.id) && /vacaci/i.test(String(p.tipo || "")));
        const fin = permiso?.fechaFin || "";
        if (fin && (!finVacaciones || fin > finVacaciones)) finVacaciones = fin;
    });
    if (!finVacaciones) {
        obtenerColeccion("planificacionDias").filter(p => p && p.estado === "vacaciones" && (p.fechaInicio || p.fecha) <= hoy && hoy <= (p.fechaFin || p.fecha)).forEach(p => {
            const fin = p.fechaFin || p.fecha || "";
            if (fin && (!finVacaciones || fin > finVacaciones)) finVacaciones = fin;
        });
    }
    const vacacionesSub = vacaciones ? (finVacaciones ? `Hasta ${dashboardFechaCorta(finVacaciones)}` : "Sin fecha de regreso") : "Sin vacaciones activas";
    const vacacionesNombres = porCategoria.vacaciones.map(item => nombreCompleto(item.trabajador)).join(", ");

    const alertasPlan = typeof obtenerAlertasPlanificacion === "function" ? obtenerAlertasPlanificacion(hoy) : [];
    const subareas = obtenerColeccion("subareas");
    const subareaDe = trabajador => subareas.find(subarea => Number(subarea.id) === Number(trabajador?.subareaId))?.nombre || "";
    let faltasBadge = "Sin faltas";
    let faltasBadgeTone = "gray";
    if (faltas) {
        const primero = porCategoria.falta[0]?.trabajador;
        const lugar = formatearNombreCatalogo(subareaDe(primero) || areaNombre(primero?.areaId) || "equipo");
        faltasBadge = `Falta: ${lugar}`;
        faltasBadgeTone = "red";
    } else if (alertasPlan.length) {
        faltasBadge = `${alertasPlan.length} ${dashboardPlural(alertasPlan.length, "alerta", "alertas")}`;
        faltasBadgeTone = "amber";
    }
    const faltasSub = alertasPlan.length
        ? `${alertasPlan.length} ${dashboardPlural(alertasPlan.length, "alerta", "alertas")} de cobertura`
        : (faltas ? `${faltas} ${dashboardPlural(faltas, "falta registrada", "faltas registradas")}` : "Sin alertas de cobertura");
    const faltasNombres = nombresCortos(porCategoria.falta);

    const setTexto = (selector, valor) => {
        const elemento = document.querySelector(selector);
        if (elemento) elemento.textContent = valor;
    };
    const setNombres = (selector, texto) => {
        const elemento = document.querySelector(selector);
        if (!elemento) return;
        elemento.textContent = texto || "";
        if (texto) elemento.title = texto; else elemento.removeAttribute("title");
    };
    const setBadge = (selector, texto, tone) => {
        const elemento = document.querySelector(selector);
        if (!elemento) return;
        elemento.textContent = texto;
        elemento.className = `dash-badge is-${tone}`;
    };

    setTexto("#statWorkers", total);
    setTexto("#statWorkersSub", `${enSede} en sede · ${apoyosHoy} de apoyo`);
    setBadge("#statWorkersBadge", `+${altasMes} este mes`, altasMes > 0 ? "green" : "gray");

    setTexto("#statDay", diaItems.length);
    setTexto("#statDaySub", `${diaPresentes} de ${diaItems.length} presentes`);
    if (diaItems.length) setBadge("#statDayBadge", `${diaPct}% Asistencia`, diaPct >= 80 ? "green" : diaPct >= 50 ? "amber" : "red");
    else setBadge("#statDayBadge", "Sin programados", "gray");

    setTexto("#statNight", nocheItems.length);
    setTexto("#statNightSub", horaEntradaNoche ? `Entrada ${horaEntradaNoche}` : "Sin turno noche configurado");
    setBadge("#statNightBadge", `${nochePendientes} por llegar`, nochePendientes > 0 ? "amber" : "green");

    setTexto("#statDouble", dobletesCount);
    setTexto("#statDoubleSub", `${dobletesCount} ${dashboardPlural(dobletesCount, "programado", "programados")} hoy`);
    setBadge("#statDoubleBadge", `+${horasExtra.toFixed(1)} hrs`, horasExtra > 0 ? "amber" : "gray");
    setNombres("#statDoubleNames", nombresCortos(dobletesItems));

    setTexto("#statRest", descansos);
    setTexto("#statRestSub", descansoSub);
    setNombres("#statRestNames", nombresCortos(porCategoria.descanso));

    setTexto("#statPermission", permisos);
    setTexto("#statPermissionSub", permisosSub);
    setNombres("#statPermissionNames", permisosNombres);

    setTexto("#statAbsence", faltas);
    setTexto("#statAbsenceSub", faltasSub);
    setBadge("#statAbsenceBadge", faltasBadge, faltasBadgeTone);
    setNombres("#statAbsenceNames", faltasNombres);

    setTexto("#statVacation", vacaciones);
    setTexto("#statVacationSub", vacacionesSub);
    setNombres("#statVacationNames", vacacionesNombres);

    /* Personal por sede */
    const porSede = new Map();
    const asegurarSede = (clave, id, nombre) => {
        const key = String(clave);
        if (!porSede.has(key)) porSede.set(key, { id, nombre, cantidad: 0, presentes: 0, descansos: 0, faltas: 0, permisos: 0 });
        return porSede.get(key);
    };
    obtenerSedes().filter(sede => sede.estado !== "inactivo").forEach(sede => asegurarSede(sede.id, sede.id, dashboardNombreSede(sede)));
    detalle.forEach(item => {
        const sedeId = item.horario.sedeId ?? item.trabajador.sedeId;
        let registro;
        if (sedeId && Number(sedeId)) {
            const sede = obtenerSede(sedeId);
            registro = asegurarSede(sedeId, sedeId, sede ? dashboardNombreSede(sede) : formatearNombreCatalogo(`Sede ${sedeId}`));
        } else {
            registro = asegurarSede("sin-sede", null, "Sin sede asignada");
        }
        registro.cantidad++;
        if (item.categoria === "trabajando" || item.categoria === "por_ingresar") registro.presentes++;
        else if (item.categoria === "descanso") registro.descansos++;
        else if (item.categoria === "falta") registro.faltas++;
        else registro.permisos++;
    });
    if (!porSede.has("sin-sede")) asegurarSede("sin-sede", null, "Sin sede asignada");
    const registrosSede = [...porSede.values()].sort((a, b) => {
        if ((a.id === null) !== (b.id === null)) return a.id === null ? 1 : -1;
        return (b.cantidad - a.cantidad) || a.nombre.localeCompare(b.nombre, "es");
    });
    const sitesEl = document.querySelector("#dashboardLocations");
    if (sitesEl) {
        sitesEl.innerHTML = registrosSede.map(registro => {
            const pct = total ? Math.round(registro.cantidad / total * 100) : 0;
            const tone = registro.faltas > 0 ? "red" : (registro.descansos > 0 ? "slate" : "green");
            const estadoTxt = registro.faltas > 0
                ? `${registro.presentes}/${registro.cantidad} Presentes | ${registro.faltas} ${dashboardPlural(registro.faltas, "Falta", "Faltas")}`
                : registro.descansos > 0
                    ? `${registro.presentes}/${registro.cantidad} Presentes | ${registro.descansos} ${dashboardPlural(registro.descansos, "Descanso", "Descansos")}`
                    : `${registro.presentes}/${registro.cantidad} Presentes | 0 Faltas`;
            return `<div class="dash-site ${registro.cantidad ? "" : "is-empty"}">
                <div class="dash-site-top">
                    <span class="dash-site-name"><i class="fa-solid fa-building" aria-hidden="true"></i>${dashboardEscapar(registro.nombre)}</span>
                    <span class="dash-site-pct">${pct}%</span>
                </div>
                <div class="dash-site-track"><span class="dash-site-fill" style="width:${pct}%"></span></div>
                <div class="dash-site-bottom">
                    <span class="dash-site-count">${registro.cantidad} ${dashboardPlural(registro.cantidad, "trabajador", "trabajadores")} (${pct}%)</span>
                    <span class="dash-pill is-${tone}">${estadoTxt}</span>
                </div>
            </div>`;
        }).join("");
    }
    const footerSites = document.querySelector("#dashboardSitesFooter");
    if (footerSites) footerSites.innerHTML = `Total hoy: <strong>${enFunciones}</strong> de <strong>${total}</strong> en funciones · <strong>${descansos}</strong> ${dashboardPlural(descansos, "descanso", "descansos")}`;

    /* Estado de asistencia hoy */
    setTexto("#dashAttendancePct", `${asistenciaPct}%`);
    setTexto("#dashAttendanceDetail", `${enFunciones} de ${total}`);
    document.querySelector("#dashAttendanceDonut")?.setAttribute("aria-label", `${asistenciaPct}% de asistencia hoy (${enFunciones} de ${total})`);

    const nochePendiente = porCategoria.por_ingresar.filter(item => item.bloque === "Noche").length;
    const filasAsistencia = [
        { key: "trabajando", tone: "green", color: "#16A34A", label: "Trabajando", n: trabajando, extra: "" },
        { key: "por_ingresar", tone: "amber", color: "#D97706", label: "Por ingresar", n: porIngresar, extra: nochePendiente ? " · Turno Noche" : "" },
        { key: "descanso", tone: "slate", color: "#64748B", label: "En descanso", n: descansos, extra: "" },
        { key: "faltas", tone: faltas > 0 ? "red" : "gray", color: faltas > 0 ? "#EF4444" : "#9AA1A7", label: "Faltas registradas", n: faltas, extra: "" },
        { key: "permisos", tone: "violet", color: "#7C3AED", label: "En permiso / vacaciones", n: permisos + vacaciones, extra: "" }
    ];
    const totalSegmentos = filasAsistencia.reduce((suma, fila) => suma + fila.n, 0) || total;
    filasAsistencia.forEach(fila => {
        const porcentaje = totalSegmentos ? Math.round(fila.n / totalSegmentos * 100) : 0;
        fila.tooltip = `${fila.label}${fila.extra}: ${fila.n} ${dashboardPlural(fila.n, "trabajador", "trabajadores")} (${porcentaje}%)`;
    });

    const statesEl = document.querySelector("#dashAttendanceStates");
    if (statesEl) {
        statesEl.innerHTML = filasAsistencia.map(fila => `<div class="dash-state-row" data-donut-key="${fila.key}" data-tooltip="${dashboardEscapar(fila.tooltip)}" tabindex="0">
            <span class="dash-state-left"><span class="dash-state-dot is-${fila.tone}" style="background:${fila.color}"></span>${dashboardEscapar(fila.label)}${fila.extra ? `<small>${dashboardEscapar(fila.extra)}</small>` : ""}</span>
            <span class="dash-state-count"><strong>${fila.n}</strong> ${dashboardPlural(fila.n, "trabajador", "trabajadores")}</span>
        </div>`).join("");
    }

    const donutSegments = document.querySelector("#dashDonutSegments");
    if (donutSegments) {
        const radio = 50;
        const circunferencia = 2 * Math.PI * radio;
        let acumulado = 0;
        donutSegments.innerHTML = filasAsistencia.filter(fila => fila.n > 0).map(fila => {
            const inicio = acumulado / totalSegmentos;
            const fraccion = fila.n / totalSegmentos;
            const arco = fraccion * circunferencia;
            const offset = -inicio * circunferencia;
            const anguloMedio = ((acumulado + fila.n / 2) / totalSegmentos) * Math.PI * 2 - Math.PI / 2;
            const x = 60 + radio * Math.cos(anguloMedio);
            const y = 60 + radio * Math.sin(anguloMedio);
            const tooltip = dashboardEscapar(fila.tooltip);
            acumulado += fila.n;
            return `<g class="dash-donut-segment-group" data-donut-key="${fila.key}" data-tooltip="${tooltip}" tabindex="0" role="listitem" aria-label="${tooltip}">
                <title>${tooltip}</title>
                <circle class="dash-donut-segment" cx="60" cy="60" r="${radio}" fill="none" stroke="${fila.color}" stroke-width="11" stroke-dasharray="${arco.toFixed(2)} ${(circunferencia - arco).toFixed(2)}" stroke-dashoffset="${offset.toFixed(2)}" transform="rotate(-90 60 60)" data-donut-segment="${fila.key}"></circle>
                <text class="dash-donut-segment-count" x="${x.toFixed(2)}" y="${y.toFixed(2)}" text-anchor="middle" dominant-baseline="central" fill="#FFFFFF" font-size="${fila.n >= 10 ? 8.5 : 10}" font-weight="700" data-donut-count="${fila.key}" aria-hidden="true">${fila.n}</text>
            </g>`;
        }).join("");
    }

    const donutTooltip = document.querySelector("#dashDonutTooltip");
    const resaltarDonut = clave => {
        donutSegments?.classList.toggle("has-active", Boolean(clave));
        donutSegments?.querySelectorAll(".dash-donut-segment-group").forEach(grupo => {
            grupo.classList.toggle("is-active", Boolean(clave) && grupo.dataset.donutKey === clave);
        });
        statesEl?.classList.toggle("has-active", Boolean(clave));
        statesEl?.querySelectorAll(".dash-state-row").forEach(fila => {
            fila.classList.toggle("is-active", Boolean(clave) && fila.dataset.donutKey === clave);
        });
    };
    const mostrarTooltipDonut = (texto, x, y) => {
        if (!donutTooltip) return;
        if (!texto) {
            donutTooltip.classList.remove("is-visible");
            donutTooltip.textContent = "";
            return;
        }
        donutTooltip.textContent = texto;
        donutTooltip.classList.add("is-visible");
        const margen = 8;
        const ancho = donutTooltip.offsetWidth || 0;
        const alto = donutTooltip.offsetHeight || 40;
        const limiteX = (window.innerWidth || 1024) - margen;
        const limiteY = (window.innerHeight || 768) - margen;
        const posX = Number.isFinite(x) ? x : 0;
        const posY = Number.isFinite(y) ? y : 0;
        const left = Math.max(margen + ancho / 2, Math.min(limiteX - ancho / 2, posX));
        const top = Math.max(margen + alto + 10, Math.min(limiteY, posY));
        donutTooltip.style.left = `${left}px`;
        donutTooltip.style.top = `${top}px`;
    };
    const activarDonut = (elemento, evento) => {
        const clave = elemento?.dataset?.donutKey;
        if (!clave) return;
        resaltarDonut(clave);
        const texto = elemento.dataset.tooltip || "";
        if (evento && Number.isFinite(evento.clientX) && Number.isFinite(evento.clientY)) {
            mostrarTooltipDonut(texto, evento.clientX, evento.clientY);
        } else {
            const rect = elemento.getBoundingClientRect();
            mostrarTooltipDonut(texto, rect.left + rect.width / 2, rect.top);
        }
    };
    const desactivarDonut = () => {
        resaltarDonut(null);
        mostrarTooltipDonut("");
    };
    donutSegments?.querySelectorAll(".dash-donut-segment-group").forEach(grupo => {
        grupo.addEventListener("mouseenter", evento => activarDonut(grupo, evento));
        grupo.addEventListener("mousemove", evento => activarDonut(grupo, evento));
        grupo.addEventListener("mouseleave", desactivarDonut);
        grupo.addEventListener("focus", () => activarDonut(grupo));
        grupo.addEventListener("blur", desactivarDonut);
    });
    statesEl?.querySelectorAll(".dash-state-row").forEach(fila => {
        fila.addEventListener("mouseenter", evento => activarDonut(fila, evento));
        fila.addEventListener("mousemove", evento => activarDonut(fila, evento));
        fila.addEventListener("mouseleave", desactivarDonut);
        fila.addEventListener("focus", () => activarDonut(fila));
        fila.addEventListener("blur", desactivarDonut);
    });

    const planesLocales = obtenerColeccion("planificacionDias").filter(p => p && p.estado === "apoyo");
    const apoyosServidor = dashboardResumenServidor?.apoyos || {};
    const apoyosLocalSolicitados = Math.max(Number(resumen.apoyos || 0), planesLocales.length);
    const apoyosLocalPendientes = planesLocales.filter(p => ["en_proceso", "visto"].includes(p.estadoAprobacion)).length;
    const apoyosSolicitados = Math.max(Number(apoyosServidor.solicitados || 0), apoyosLocalSolicitados);
    const apoyosPendientes = dashboardResumenServidor ? Number(apoyosServidor.pendientes || 0) : apoyosLocalPendientes;
    const supportText = document.querySelector("#dashSupportText");
    if (supportText) supportText.textContent = `👥 ${apoyosSolicitados} ${dashboardPlural(apoyosSolicitados, "Apoyo solicitado", "Apoyos solicitados")} · ${apoyosPendientes} ${dashboardPlural(apoyosPendientes, "Pendiente", "Pendientes")}`;
    const supportLink = document.querySelector("#dashSupportLink");
    if (supportLink) supportLink.onclick = () => { if (typeof cambiarSeccion === "function") cambiarSeccion("solicitudes"); };

    /* Actividad reciente y solicitudes */
    const actividadServidor = Array.isArray(dashboardResumenServidor?.actividad) ? dashboardResumenServidor.actividad : null;
    const actividad = actividadServidor && actividadServidor.length ? actividadServidor : dashboardActividadLocal();
    const pendientes = Array.isArray(dashboardResumenServidor?.pendientes) ? dashboardResumenServidor.pendientes : [];
    const pendientesTotal = Number.isFinite(Number(dashboardResumenServidor?.pendientesTotal)) ? Number(dashboardResumenServidor.pendientesTotal) : pendientes.length;
    setTexto("#dashPendingCount", pendientesTotal);
    document.querySelectorAll("[data-dash-tab]").forEach(tab => {
        const activo = tab.dataset.dashTab === dashboardActividadTab;
        tab.classList.toggle("active", activo);
        tab.setAttribute("aria-selected", activo ? "true" : "false");
        tab.onclick = () => {
            dashboardActividadTab = tab.dataset.dashTab || "cambios";
            pintarDashboard();
        };
    });
    const activityEl = document.querySelector("#dashboardActivity");
    if (activityEl) {
        activityEl.classList.toggle("dash-is-hidden", dashboardActividadTab !== "cambios");
        activityEl.innerHTML = actividad.length ? actividad.map(evento => {
            const tone = evento.tone || "blue";
            const iniciales = evento.initials || dashboardIniciales(evento.actor);
            return `<div class="dash-activity-item">
                <div class="dash-activity-avatar tone-${dashboardEscapar(tone)}">${dashboardEscapar(iniciales)}</div>
                <div class="dash-activity-body">
                    <div class="dash-activity-meta">
                        <strong title="${dashboardEscapar(evento.actor || "Sistema")}">${dashboardEscapar(evento.actor || "Sistema")}</strong>
                        <span>${dashboardEscapar(dashboardTiempoRelativo(evento.timestamp))}</span>
                    </div>
                    <p>${dashboardEscapar(evento.texto || "")}</p>
                </div>
            </div>`;
        }).join("") : '<p class="dash-empty">Sin actividad reciente registrada.</p>';
    }
    const pendingEl = document.querySelector("#dashPendingList");
    if (pendingEl) {
        pendingEl.classList.toggle("dash-is-hidden", dashboardActividadTab !== "pendientes");
        pendingEl.innerHTML = pendientes.length ? pendientes.slice(0, 8).map(pendiente => {
            const detalleTexto = [pendiente.trabajador, pendiente.sede, pendiente.fecha ? dashboardFechaCorta(pendiente.fecha) : ""].filter(Boolean).join(" · ");
            const tone = ["incidencia", "merma"].includes(pendiente.origen) ? "violet" : (pendiente.tipo === "apoyo" ? "amber" : "green");
            const titulo = pendiente.tipoLabel || "Solicitud";
            const extra = pendiente.titulo && pendiente.titulo !== titulo ? ` · ${pendiente.titulo}` : "";
            return `<button class="dash-pending-item" type="button" data-dash-goto="solicitudes">
                <span class="dash-pending-main">
                    <span class="dash-pending-title">${dashboardEscapar(titulo)}${dashboardEscapar(extra)}</span>
                    <span class="dash-pending-meta">${dashboardEscapar(detalleTexto || "Pendiente de revisión")}</span>
                </span>
                <span class="dash-pending-side"><span class="dash-pill is-${tone}">${dashboardEscapar(pendiente.estado || "Pendiente")}</span></span>
            </button>`;
        }).join("") : '<p class="dash-empty">Sin solicitudes pendientes en la bandeja.</p>';
    }
    setTexto("#dashActivityFooterNote", dashboardActividadTab === "pendientes"
        ? `${pendientesTotal} ${dashboardPlural(pendientesTotal, "solicitud pendiente", "solicitudes pendientes")}`
        : (dashboardResumenServidor?.hora ? `Actualizado ${dashboardResumenServidor.hora}` : "Actividad del sistema"));
    document.querySelectorAll("[data-dash-goto]").forEach(boton => {
        boton.onclick = () => { if (typeof cambiarSeccion === "function") cambiarSeccion(boton.dataset.dashGoto || "solicitudes"); };
    });

    /* Planificación semanal */
    const fechaBase = new Date(`${hoy}T12:00:00`);
    const fechaSemana = Number.isNaN(fechaBase.getTime()) ? new Date() : fechaBase;
    const offsetLunes = (fechaSemana.getDay() + 6) % 7;
    const lunes = new Date(fechaSemana);
    lunes.setDate(fechaSemana.getDate() - offsetLunes);
    const domingo = new Date(lunes);
    domingo.setDate(lunes.getDate() + 6);
    const inicioSemana = formatearFechaISO(lunes);
    const resumenSemana = typeof obtenerResumenSemana === "function" ? obtenerResumenSemana(inicioSemana) : [];
    const etiquetaDia = fecha => `${NOMBRES_DIAS[fecha.getDay()]} ${String(fecha.getDate()).padStart(2, "0")} ${NOMBRES_MESES[fecha.getMonth()].slice(0, 3)}`;
    setTexto("#dashboardWeekSubtitle", `${etiquetaDia(lunes)} – ${etiquetaDia(domingo)}`);

    const etiquetasSemana = new Map();
    const registrarEtiqueta = (fecha, nombre, tipo) => {
        if (!fecha) return;
        const clave = String(fecha);
        if (!etiquetasSemana.has(clave)) etiquetasSemana.set(clave, []);
        const tipoFinal = tipo || "feriado";
        const nombreFinal = String(nombre || (tipoFinal === "feriado" ? "Feriado" : "Fecha especial")).trim();
        if (!nombreFinal) return;
        const lista = etiquetasSemana.get(clave);
        if (!lista.some(item => item.nombre.toLowerCase() === nombreFinal.toLowerCase())) lista.push({ nombre: nombreFinal, tipo: tipoFinal });
    };
    const scope = window.AGENDA_SCOPE || {};
    obtenerColeccion("fechasEspeciales").forEach(item => {
        if (!item) return;
        const sedeId = item.sedeId;
        if (scope.role !== "admin_general" && sedeId !== null && sedeId !== undefined && sedeId !== "" && sedeId !== "all" && String(sedeId) !== String(scope.sedeId || "")) return;
        const tipo = item.tipo || "feriado";
        if (item.fecha) registrarEtiqueta(item.fecha, item.nombre || "", tipo);
        if (Array.isArray(item.fechas)) item.fechas.forEach(fecha => registrarEtiqueta(fecha, item.nombre || "", tipo));
    });
    (dashboardResumenServidor?.feriados || []).forEach(item => {
        if (!item) return;
        const sedeId = item.sedeId;
        if (scope.role !== "admin_general" && sedeId !== null && sedeId !== undefined && sedeId !== "" && String(sedeId) !== String(scope.sedeId || "")) return;
        registrarEtiqueta(item.fecha, item.nombre || "", item.tipo || "feriado");
    });

    const weekEl = document.querySelector("#dashboardWeekGrid");
    if (weekEl) {
        weekEl.innerHTML = resumenSemana.map(dia => {
            const fecha = new Date(`${dia.fecha}T12:00:00`);
            const abbr = NOMBRES_DIAS[fecha.getDay()].slice(0, 3).toUpperCase();
            const esHoy = dia.fecha === hoy;
            const esPasado = dia.fecha < hoy;
            const etiquetas = etiquetasSemana.get(dia.fecha) || [];
            const restTxt = dia.descansos ? `${dia.descansos} ${dashboardPlural(dia.descansos, "descanso", "descansos")}` : "Sin descansos";
            const extras = [dia.permisos ? `${dia.permisos} perm.` : "", dia.vacaciones ? `${dia.vacaciones} vac.` : ""].filter(Boolean).join(" · ");
            const etiquetasHtml = etiquetas.slice(0, 2).map(item => {
                const tone = item.tipo === "rush" ? " is-rush" : (item.tipo === "feriado" ? "" : " is-special");
                return `<span class="dash-week-tag${tone}">${dashboardEscapar(item.nombre)}</span>`;
            }).join("");
            return `<button class="dash-week-day ${esHoy ? "is-today" : ""} ${esPasado ? "is-past" : ""}" type="button" data-dash-day="${dia.fecha}" aria-label="${dashboardEscapar(`${NOMBRES_DIAS[fecha.getDay()]} ${fecha.getDate()}: ${dia.total} trabajadores programados`)}">
                <span class="dash-week-abbr">${dashboardEscapar(abbr)}${esHoy ? ' <span class="dash-week-today-tag">HOY</span>' : ""}</span>
                <strong class="dash-week-num">${fecha.getDate()}</strong>
                <span class="dash-week-count"><i class="fa-solid fa-user-check" aria-hidden="true"></i>${dia.total} Trab. programados</span>
                <span class="dash-week-rest">${dashboardEscapar(restTxt)}${extras ? ` · ${dashboardEscapar(extras)}` : ""}</span>
                <span class="dash-week-tags">${etiquetasHtml}</span>
            </button>`;
        }).join("");
        weekEl.querySelectorAll("[data-dash-day]").forEach(boton => {
            boton.addEventListener("click", () => {
                const fechaISO = boton.dataset.dashDay;
                try {
                    if (typeof fechaCalendario !== "undefined") fechaCalendario = new Date(`${fechaISO}T12:00:00`);
                } catch (_) { /* sin calendario */ }
                if (typeof cambiarSeccion === "function") cambiarSeccion("agenda");
                if (typeof renderizarCalendario === "function") renderizarCalendario();
            });
        });
    }

    dashboardUltimoSnapshot = {
        hoy,
        generadoEn: new Date().toISOString(),
        metricas: [
            ["Trabajadores activos", total, `${enSede} en sede · ${apoyosHoy} de apoyo`, `+${altasMes} este mes`],
            ["Turno día", diaItems.length, `${diaPresentes} de ${diaItems.length} presentes`, diaItems.length ? `${diaPct}% Asistencia` : "Sin programados"],
            ["Turno noche", nocheItems.length, horaEntradaNoche ? `Entrada ${horaEntradaNoche}` : "Sin turno noche configurado", `${nochePendientes} por llegar`],
            ["Dobletes / Horas extra", dobletesCount, `${dobletesCount} ${dashboardPlural(dobletesCount, "programado", "programados")} hoy`, `+${horasExtra.toFixed(1)} hrs`],
            ["Descansos hoy", descansos, descansoSub, nombresCortos(porCategoria.descanso)],
            ["Permisos / Licencias", permisos, permisosSub, permisosNombres],
            ["Faltas / Alertas", faltas, faltasSub, faltasBadge],
            ["Vacaciones activas", vacaciones, vacacionesSub, vacacionesNombres]
        ],
        sedes: registrosSede.map(registro => ({
            nombre: registro.nombre,
            cantidad: registro.cantidad,
            pct: total ? Math.round(registro.cantidad / total * 100) : 0,
            estado: registro.faltas > 0
                ? `${registro.presentes}/${registro.cantidad} Presentes | ${registro.faltas} ${dashboardPlural(registro.faltas, "Falta", "Faltas")}`
                : registro.descansos > 0
                    ? `${registro.presentes}/${registro.cantidad} Presentes | ${registro.descansos} ${dashboardPlural(registro.descansos, "Descanso", "Descansos")}`
                    : `${registro.presentes}/${registro.cantidad} Presentes | 0 Faltas`
        })),
        asistencia: filasAsistencia.map(fila => ({ label: fila.label, n: fila.n })),
        semana: resumenSemana.map(dia => {
            const fecha = new Date(`${dia.fecha}T12:00:00`);
            return {
                dia: NOMBRES_DIAS[fecha.getDay()],
                fecha: dia.fecha,
                total: dia.total,
                descansos: dia.descansos,
                hitos: (etiquetasSemana.get(dia.fecha) || []).map(item => item.nombre).join(", ")
            };
        })
    };

    if (typeof renderizarAlertasPlanificacion === "function") renderizarAlertasPlanificacion(hoy);
}

function exportarResumenGeneralDashboard() {
    if (!dashboardUltimoSnapshot) pintarDashboard();
    const snapshot = dashboardUltimoSnapshot;
    if (!snapshot) {
        if (typeof mostrarNotificacionHorarios === "function") mostrarNotificacionHorarios("No hay datos del resumen para exportar.", "warning");
        return;
    }
    const filas = [];
    filas.push(["Resumen general", "", "", ""]);
    filas.push(["Fecha", snapshot.hoy, "Generado", snapshot.generadoEn]);
    filas.push([]);
    filas.push(["Métricas", "Valor", "Detalle", "Badge / Extra"]);
    (snapshot.metricas || []).forEach(fila => filas.push(fila));
    filas.push([]);
    filas.push(["Personal por sede", "Trabajadores", "Porcentaje", "Estado"]);
    (snapshot.sedes || []).forEach(fila => filas.push([fila.nombre, fila.cantidad, `${fila.pct}%`, fila.estado]));
    filas.push([]);
    filas.push(["Estado de asistencia", "Cantidad", "", ""]);
    (snapshot.asistencia || []).forEach(fila => filas.push([fila.label, fila.n, "", ""]));
    filas.push([]);
    filas.push(["Planificación semanal", "Fecha", "Trab. programados", "Descansos", "Hitos"]);
    (snapshot.semana || []).forEach(fila => filas.push([fila.dia, fila.fecha, fila.total, fila.descansos, fila.hitos]));
    if (typeof exportarCSV === "function") {
        exportarCSV("resumen-general", ["Sección", "Valor", "Detalle", "Extra"], filas);
    } else {
        const contenido = filas.map(fila => fila.map(valor => `"${String(valor ?? "").replace(/"/g, '""')}"`).join(",")).join("\n");
        const enlace = document.createElement("a");
        enlace.href = URL.createObjectURL(new Blob(["\ufeff" + contenido], { type: "text/csv;charset=utf-8" }));
        enlace.download = `resumen-general-${snapshot.hoy}.csv`;
        enlace.click();
        URL.revokeObjectURL(enlace.href);
    }
    if (typeof mostrarNotificacionHorarios === "function") mostrarNotificacionHorarios("Resumen general exportado en CSV.", "success");
}


/* =========================================================
   MODAL
========================================================= */

function inicializarModal() {

    document

        .querySelectorAll(

            "[data-close-modal]"

        )

        .forEach(boton => {

            boton.addEventListener(

                "click",

                cerrarModal

            );

        });

    document.querySelector("#btnDayAssignment")?.addEventListener("click", () => abrirModal("assignmentModal"));
    document.querySelector("#btnSupportAssignment")?.addEventListener("click", () => abrirModal("assignmentModal"));
    document.querySelector("#btnDoubleShift")?.addEventListener("click", () => abrirModal("assignmentModal"));
    document.querySelector("#btnSpecialStatus")?.addEventListener("click", () => abrirModal("incidentModal"));
    document.querySelector("#assignmentForm")?.addEventListener("submit", guardarCambioTemporal);
    document.querySelector("#incidentForm")?.addEventListener("submit", guardarIncidencia);
    document.querySelector("#permanentChangeForm")?.addEventListener("submit", guardarCambioPermanente);


    document

        .querySelectorAll(

            ".modal-overlay"

        )

        .forEach(overlay => {

            overlay.addEventListener(

                "click",

                event => {

                    if (

                        event.target ===

                        overlay

                    ) {

                        cerrarModal();

                    }

                }

            );

        });

}


/* =========================================================
   ABRIR MODAL
========================================================= */

function abrirModal(id) {

    const modal =

        document.querySelector(

            `#${id}`

        );


    if (!modal) return;


    modal.classList.add(

        "active"

    );

}


/* =========================================================
   CERRAR MODAL
========================================================= */

function cerrarModal() {

    document

        .querySelectorAll(

            ".modal-overlay"

        )

        .forEach(modal => {

            modal.classList.remove(

                "active"

            );

        });

}


/* =========================================================
   EDITAR TRABAJADOR
========================================================= */

function abrirEditarTrabajador(id) {

    console.log(

        "Editar trabajador:",

        id

    );


    /*
        Posteriormente aquí abriremos
        el formulario completo del trabajador.
    */

}


/* =========================================================
   EDITAR SEDE
========================================================= */

function abrirEditarSede(id) {
    abrirFormularioGestion("sede", id);

}


/* =========================================================
   EDITAR TURNO
========================================================= */

function abrirEditarTurno(id) {
    abrirModalTurnoHorario(id);
}

async function recargarTurnosHorarios() {
    await cargarCatalogosHorarios();
    await sincronizarAgendaConServidor();
    if (typeof cargarOpcionesTrabajador === "function") cargarOpcionesTrabajador();
    renderizarTodo();
    if (typeof window.Punto29CustomSelect?.refresh === "function") window.Punto29CustomSelect.refresh();
}

function abrirModalTurnoHorario(id = null) {
    if (!agendaPuedeGestionarTurnos()) {
        mostrarErrorHorarios("Solo Administrador General o RR. HH. pueden crear o editar turnos y horarios.");
        return;
    }
    const esEdicion = id !== null && id !== undefined && id !== "";
    const existente = esEdicion ? obtenerTurno(id) : null;
    if (esEdicion && !existente) {
        mostrarErrorHorarios("No se encontró el turno seleccionado. Recarga la página.");
        return;
    }
    const bloqueInicial = existente
        ? (typeof obtenerBloqueTurno === "function" ? obtenerBloqueTurno(existente) : (String(existente.nombre || "").toLowerCase().includes("noche") ? "Noche" : "Día"))
        : "Día";
    const esCanonico = Boolean(existente && (typeof esTurnoCanonico === "function" ? esTurnoCanonico(existente) : false));
    const esPersonalizado = existente ? !esCanonico : true;

    let modal = document.querySelector("#managementFormModal");
    if (!modal) {
        modal = document.createElement("div");
        modal.id = "managementFormModal";
        modal.className = "modal-overlay";
        document.body.appendChild(modal);
    }
    modal.innerHTML = `<div class="modal shift-modal"><div class="modal-header"><div><h2>${esEdicion ? "Editar turno" : "Nuevo turno"}</h2><p>${esEdicion ? "Actualiza el horario y el bloque del turno." : "Crea un turno personalizado para la Agenda."}</p></div><button type="button" class="modal-close" data-shift-close aria-label="Cerrar"><i class="fa-solid fa-xmark" aria-hidden="true"></i></button></div>
        <form class="management-form shift-form" novalidate>
            <div class="modal-body">
                <div class="shift-form-grid">
                    <label class="shift-field-full">Nombre del turno *<input name="nombre" type="text" maxlength="80" required autocomplete="off" placeholder="Ej. Cocina Temprano" value="${escaparHTML(existente?.nombre || "")}"></label>
                    <label>Hora de entrada *<input name="horaInicio" type="time" required value="${escaparHTML(existente?.horaInicio || "")}"></label>
                    <label>Hora de salida *<input name="horaFin" type="time" required value="${escaparHTML(existente?.horaFin || "")}"></label>
                    <label class="shift-field-full">Pertenece al filtro de Agenda *<select name="bloque" required>
                        <option value="Día" ${bloqueInicial === "Día" ? "selected" : ""}>Día</option>
                        <option value="Noche" ${bloqueInicial === "Noche" ? "selected" : ""}>Noche</option>
                    </select></label>
                    <label class="shift-check-field shift-field-full"><input type="checkbox" name="personalizado" ${esPersonalizado ? "checked" : ""} disabled><span><strong>Turno personalizado</strong><small>${esCanonico ? "Turno principal del local" : "Turno adicional creado en Configuración"}</small></span></label>
                </div>
                <div class="shift-duration-preview" id="shiftDurationPreview"><i class="fa-solid fa-hourglass-half" aria-hidden="true"></i> Duración: <strong>${escaparHTML(typeof formatearDuracionTurno === "function" ? formatearDuracionTurno(existente || { horaInicio: "", horaFin: "" }) : "--")}</strong></div>
                <p class="shift-form-error" id="shiftFormError" role="alert" hidden></p>
            </div>
            <div class="modal-footer"><button type="button" class="btn btn-secondary" data-shift-close>Cancelar</button><button type="submit" class="btn btn-primary"><i class="fa-solid fa-floppy-disk" aria-hidden="true"></i> Guardar turno</button></div>
        </form></div>`;
    modal.classList.add("active");
    modal.querySelectorAll("[data-shift-close]").forEach(button => button.addEventListener("click", () => modal.classList.remove("active")));
    const form = modal.querySelector("form");
    const errorBox = modal.querySelector("#shiftFormError");
    const preview = modal.querySelector("#shiftDurationPreview strong");
    const mostrarErrorFormulario = mensaje => {
        if (!errorBox) return;
        errorBox.textContent = mensaje || "";
        errorBox.hidden = !mensaje;
    };
    const actualizarDuracion = () => {
        if (!preview) return;
        const duracion = typeof formatearDuracionTurno === "function"
            ? formatearDuracionTurno({ horaInicio: form.elements.horaInicio?.value, horaFin: form.elements.horaFin?.value })
            : "--";
        preview.textContent = duracion;
    };
    form.elements.horaInicio?.addEventListener("input", actualizarDuracion);
    form.elements.horaFin?.addEventListener("input", actualizarDuracion);
    actualizarDuracion();
    form.addEventListener("submit", async event => {
        event.preventDefault();
        mostrarErrorFormulario("");
        const datos = Object.fromEntries(new FormData(form));
        const nombre = String(datos.nombre || "").trim();
        const horaInicio = String(datos.horaInicio || "").trim();
        const horaFin = String(datos.horaFin || "").trim();
        const bloque = String(datos.bloque || "").trim();
        const bloqueNormalizado = typeof normalizarBloqueTurno === "function" ? normalizarBloqueTurno(bloque) : bloque;
        if (!nombre) { mostrarErrorFormulario("El nombre del turno es obligatorio."); return; }
        if (!horaInicio || !horaFin) { mostrarErrorFormulario("Ingresa la hora de entrada y salida."); return; }
        if (horaInicio === horaFin) { mostrarErrorFormulario("La hora de salida debe ser distinta a la hora de entrada."); return; }
        if (!bloqueNormalizado) { mostrarErrorFormulario("Selecciona el filtro del turno: Día o Noche."); return; }
        const payload = {
            revision: agendaRevision,
            nombre,
            horaInicio,
            horaFin,
            bloque: bloqueNormalizado,
            toleranciaMinutos: Number(existente?.toleranciaMinutos ?? 10),
            estado: existente?.estado || "activo",
        };
        const submitButton = form.querySelector('button[type="submit"]');
        if (submitButton) submitButton.disabled = true;
        try {
            const url = esEdicion ? `/api/horarios/turnos/${encodeURIComponent(id)}` : "/api/horarios/turnos";
            await horariosJson(url, {
                method: esEdicion ? "PUT" : "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify(payload),
            });
            modal.classList.remove("active");
            await recargarTurnosHorarios();
            mostrarNotificacionHorarios(esEdicion ? "Turno actualizado correctamente." : "Turno creado correctamente.", "success");
        } catch (error) {
            mostrarErrorFormulario(error.message || "No se pudo guardar el turno.");
        } finally {
            if (submitButton) submitButton.disabled = false;
        }
    });
    if (typeof window.Punto29CustomSelect?.refresh === "function") window.Punto29CustomSelect.refresh();
}

async function cambiarEstadoTurnoHorario(id, activo) {
    if (!agendaPuedeGestionarTurnos()) {
        mostrarErrorHorarios("Solo Administrador General o RR. HH. pueden configurar turnos y horarios.");
        return;
    }
    const turno = obtenerTurno(id);
    if (!turno) { mostrarErrorHorarios("No se encontró el turno seleccionado."); return; }
    const accion = activo ? "activar" : "desactivar";
    const confirmado = await confirmarAccionHorarios(`¿Deseas ${accion} el turno "${formatearNombreCatalogo(turno.nombre)}"?`);
    if (!confirmado) return;
    try {
        await horariosJson(`/api/horarios/turnos/${encodeURIComponent(id)}/estado`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ revision: agendaRevision, activo: Boolean(activo) }),
        });
        await recargarTurnosHorarios();
        mostrarNotificacionHorarios(activo ? "Turno activado correctamente." : "Turno desactivado correctamente.", "success");
    } catch (error) {
        mostrarNotificacionHorarios(error.message || "No se pudo cambiar el estado del turno.", "error");
    }
}


/* =========================================================
   DETALLE DE DÍA
========================================================= */

function abrirModalDetalleDiaLegacy(fecha) {

    const trabajadores =

        obtenerTrabajadoresDelDia(

            fecha

        );


    const modal =

        document.querySelector(

            "#modalDetalleDia"

        );


    if (!modal) {

        console.log(

            "Trabajadores del día:",

            trabajadores

        );

        return;

    }


    const titulo =

        modal.querySelector(

            "[data-dia-titulo]"

        );


    if (titulo) {

        const fechaObj =

            new Date(

                `${fecha}T00:00:00`

            );


        titulo.textContent =

            `${NOMBRES_DIAS[

                fechaObj.getDay()

            ]} ${

                fechaObj.getDate()

            } de ${

                NOMBRES_MESES[

                    fechaObj.getMonth()

                ]

            }`;

    }


    const lista =

        modal.querySelector(

            "[data-dia-trabajadores]"

        );


    if (lista) {

        lista.innerHTML =

            trabajadores

                .map(

                    item => {

                        const t =

                            item.trabajador;

                        const h =

                            item.horario;


                        return `

                            <div class="day-worker">

                                <div

                                    class="day-worker-info"

                                >

                                    <div

                                        class="worker-avatar"

                                    >

                                        ${escaparHTML(

                                            t.nombre.charAt(0)

                                            +

                                            t.apellido.charAt(0)

                                        )}

                                    </div>


                                    <div>

                                        <strong>

                                            ${escaparHTML(nombreCompleto(t))}

                                        </strong>

                                        <small>

                                            ${escaparHTML(

                                                h.sede

                                            )}

                                        </small>

                                    </div>

                                </div>


                                <div class="worker-status">

                                    ${

                                        h.estado ===

                                        "trabaja"

                                            ? `

                                                <span

                                                    class="shift-tag ${escaparHTML(

                                                        h.turno

                                                            ?.toLowerCase() ===

                                                        "noche"

                                                            ? "night"

                                                            : "day"

                                                    )}"

                                                >

                                                    ${escaparHTML(h.turno)}

                                                </span>

                                            `

                                            : `

                                                <span

                                                    class="shift-tag support"

                                                >

                                                    ${escaparHTML(h.estado)}

                                                </span>

                                            `

                                    }


                                    ${

                                        h.doblete

                                            ? `

                                                <span

                                                    class="shift-tag double"

                                                >

                                                    DOBLETE

                                                </span>

                                            `

                                            : ""

                                    }

                                </div>

                            </div>

                        `;

                    }

                )

                .join("");

    }


    abrirModal(

        "modalDetalleDia"

    );

}

function abrirModalDetalleDia(fecha) { return abrirListaDiaPlanificado(fecha); }

function cargarTrabajadoresEnSelect(selector) {
    const select = document.querySelector(selector);
    if (!select) return;
    select.innerHTML = `<option value="">Seleccionar trabajador</option>` + obtenerTrabajadores().filter(trabajador => trabajador.estado === "activo").map(trabajador => `<option value="${trabajador.id}">${escaparHTML(nombreCompleto(trabajador))}</option>`).join("");
}

async function guardarCambioTemporal(event) {
    event.preventDefault();
    const tipo = document.querySelector("#assignmentType")?.value;
    const trabajadorId = Number(document.querySelector("#assignmentWorker")?.value);
    const fecha = window.fechaDetalleSeleccionada;
    const sedeId = Number(document.querySelector("#assignmentLocation")?.value);
    const turnoId = Number(document.querySelector("#assignmentShift")?.value);
    const motivo = document.querySelector("#assignmentReason")?.value || "";
    if (!trabajadorId || !fecha) return;
    if (tipo === "support") registrarApoyo({ trabajadorId, fecha, sedeId, turnoId, motivo });
    if (tipo === "double") registrarDoblete({ trabajadorId, fecha, sedeId, turnoExtraId: turnoId, motivo });
    if (tipo === "shift") cambiarTurnoDia({ trabajadorId, fecha, sedeId, turnoId, motivo });
    actualizarColeccion("historial", [...obtenerColeccion("historial"), { id: generarId("historial"), fecha, tipo, trabajadorId, motivo }]);
    try { await confirmarGuardadoAgenda(); } catch(error) { mostrarErrorHorarios(error.message); return; }
    cerrarModal();
    renderizarTodo();
}

async function guardarIncidencia(event) {
    event.preventDefault();
    const tipo = document.querySelector("#incidentType")?.value;
    const nombres = { rest: "Descanso", permission: "Permiso", absence: "Falta", vacation: "Vacaciones", suspension: "Suspensión", incapacity: "Incapacidad", other: "Otro" };
    registrarPermiso({ trabajadorId: Number(document.querySelector("#incidentWorker")?.value), fechaInicio: document.querySelector("#incidentStart")?.value, fechaFin: document.querySelector("#incidentEnd")?.value, tipo: nombres[tipo] || "Otro", motivo: document.querySelector("#incidentReason")?.value || "" });
    try { await confirmarGuardadoAgenda(); } catch(error) { mostrarErrorHorarios(error.message); return; }
    cerrarModal();
    renderizarTodo();
}

let agendaIndividualMes = new Date();

function crearLeyendaEstadosAsistencia() {
    return `
        <aside class="attendance-legend" aria-label="Leyenda de Estados de Asistencia">
            <div class="attendance-legend-header">
                <h3>Leyenda de Estados de Asistencia</h3>
                <span>Colores por temporalidad del día</span>
            </div>
            <section class="attendance-legend-section attendance-legend-past">
                <h4>Días Pasados <small>Histórico de asistencia</small></h4>
                <div class="attendance-legend-items">
                    <span><i class="attendance-dot past-early"></i>Trabajo - Temprano</span>
                    <span><i class="attendance-dot past-tolerance"></i>Trabajo - Tolerancia (10 min)</span>
                    <span><i class="attendance-dot past-late"></i>Trabajo - Tarde</span>
                    <span><i class="attendance-dot past-rest"></i>Descanso</span>
                    <span><i class="attendance-dot past-absence"></i>Faltó</span>
                    <span><i class="attendance-dot past-vacation"></i>Vacacionó</span>
                </div>
            </section>
            <section class="attendance-legend-section attendance-legend-today">
                <h4>Día Actual <small>Hoy - asistencia en vivo</small></h4>
                <div class="attendance-legend-items">
                    <span><i class="attendance-dot today-early"></i>Trabaja - Temprano</span>
                    <span><i class="attendance-dot today-tolerance"></i>Trabaja - Tolerancia (10 min)</span>
                    <span><i class="attendance-dot today-late"></i>Trabaja - Tarde</span>
                    <span><i class="attendance-dot today-rest-black"></i>Descansa</span>
                    <span><i class="attendance-dot today-absence"></i>Faltó</span>
                    <span><i class="attendance-dot today-vacation"></i>Vacaciona</span>
                </div>
            </section>
            <section class="attendance-legend-section attendance-legend-future">
                <h4>Días Futuros <small>Proyección y planificación</small></h4>
                <div class="attendance-legend-items">
                    <span><i class="attendance-dot future-work"></i>Trabajará</span>
                    <span><i class="attendance-dot future-double-same"></i>Dobleteará misma sede</span>
                    <span><i class="attendance-dot future-double-other"></i>Dobleteará otra sede</span>
                    <span><i class="attendance-dot future-shift-same"></i>Cambio de turno misma sede</span>
                    <span><i class="attendance-dot future-shift-other"></i>Cambio de turno otra sede</span>
                    <span><i class="attendance-dot future-rest"></i>Descansará</span>
                    <span><i class="attendance-dot future-vacation"></i>Vacacionará</span>
                </div>
            </section>
        </aside>
    `;
}

function abrirPerfilTrabajador(id) { return abrirPerfilPersonal(id); }

function renderizarAlertasPlanificacion(fecha) {
    let contenedor = document.querySelector("#planningAlerts");
    if (!contenedor) {
        contenedor = document.createElement("div");
        contenedor.id = "planningAlerts";
        contenedor.className = "planning-alerts";
        document.querySelector("#section-dashboard .content-wrapper, #section-dashboard")?.appendChild(contenedor);
    }
    const alertas = obtenerAlertasPlanificacion(fecha);
    contenedor.innerHTML = alertas.length ? `<h3>Alertas de planificación</h3>${alertas.map(alerta => `<div class="planning-alert ${escaparHTML(alerta.nivel)}"><i class="fa-solid fa-triangle-exclamation"></i>${escaparHTML(alerta.texto)}</div>`).join("")}` : `<h3>Alertas de planificación</h3><div class="planning-alert success"><i class="fa-solid fa-check"></i>La cobertura configurada no presenta alertas para hoy.</div>`;
}

let asistenciaConfirmacionEstado = { clave: "", bloqueada: false, confirmacion: null, puedeDesbloquear: false };
let asistenciaMarcasServidor = { clave: "", porClave: new Map() };
let asistenciaSyncSeq = 0;
let asistenciaPlantillaServidor = { clave: "", trabajadores: [] };

function obtenerTurnoKeyAsistencia(turnoId) {
    const turno = obtenerTurno(turnoId);
    return String(turno?.id_global || turnoId || "ALL").toUpperCase();
}

function usuarioPuedeGestionarBloqueada() {
    const rol = String(window.AGENDA_SCOPE?.role || "").toLowerCase();
    return ["admin_general", "rrhh", "personal_rrhh", "recursos_humanos"].includes(rol);
}

function obtenerPrioridadPuestoAsistencia(sedeId, turnoId, subareaId) {
    const turno = obtenerTurno(turnoId);
    const asig = (obtenerColeccion("asignacionesCatalogo") || []).find(a =>
        Number(a.sedeId) === Number(sedeId) &&
        String(a.turnoId) === String(turno?.id_global || turnoId)
    );
    const cfg = (asig?.puestos || []).find(p => Number(p.subareaId) === Number(subareaId));
    return Number(cfg?.prioridad ?? 9999);
}

function turnoTieneRefrigerio(turno, horario) {
    if (turno && turno.refrigerioMinutos !== undefined && turno.refrigerioMinutos !== null) {
        return Number(turno.refrigerioMinutos) > 0;
    }
    if (horario && horario.refrigerioMinutos !== undefined && horario.refrigerioMinutos !== null) {
        return Number(horario.refrigerioMinutos) > 0;
    }
    return false;
}

function formatearMinutosCorto(min) {
    const valor = Number(min || 0);
    if (valor <= 0) return "0m";
    const h = Math.floor(valor / 60);
    const m = valor % 60;
    return h ? (m ? `${h}h ${m}m` : `${h}h`) : `${m}m`;
}

function actualizarControlesBloqueoAsistencia(bloqueada, confirmacion) {
    const lockBadge = document.querySelector("#attendanceLockStatus");
    const btnConfirm = document.querySelector("#btnConfirmAttendance");
    const btnUnlock = document.querySelector("#btnUnlockAttendance");
    const puedeDesbloquear = usuarioPuedeGestionarBloqueada() || asistenciaConfirmacionEstado.puedeDesbloquear;
    if (lockBadge) {
        if (bloqueada) {
            const ver = confirmacion?.version ? ` v${confirmacion.version}` : "";
            lockBadge.innerHTML = `<i class="fa-solid fa-lock" aria-hidden="true"></i>Confirmada${ver}`;
            lockBadge.hidden = false;
        } else {
            lockBadge.hidden = true;
            lockBadge.innerHTML = "";
        }
    }
    if (btnConfirm) {
        btnConfirm.disabled = bloqueada;
        btnConfirm.innerHTML = bloqueada
            ? `<i class="fa-solid fa-lock"></i><span>Confirmada</span>`
            : `<i class="fa-solid fa-lock"></i><span>Confirmar asistencias</span>`;
    }
    if (btnUnlock) {
        btnUnlock.hidden = !(bloqueada && puedeDesbloquear);
    }
}

function sincronizarEstadoAsistenciaServidor(fecha, sedeId, turnoId) {
    if (typeof fetch !== "function" || !fecha || !sedeId) return;
    const turnoKey = obtenerTurnoKeyAsistencia(turnoId);
    const clave = `${fecha}|${sedeId}|${turnoKey}`;
    if (asistenciaConfirmacionEstado.clave === clave && asistenciaMarcasServidor.clave === clave) return;
    const seq = ++asistenciaSyncSeq;
    const paramsConf = new URLSearchParams({ fecha, id_sede: String(sedeId), id_turno: turnoKey });
    Promise.all([
        horariosJson(`/api/asistencia/confirmaciones?${paramsConf}`),
        horariosJson(`/api/asistencia/marcaciones?${paramsConf}`),
    ]).then(([conf, marcas]) => {
        if (seq !== asistenciaSyncSeq) return;
        if (conf) {
            asistenciaConfirmacionEstado = {
                clave,
                bloqueada: Boolean(conf.bloqueada),
                confirmacion: conf.confirmacion || null,
                puedeDesbloquear: Boolean(conf.puede_desbloquear),
            };
        }
        if (marcas && Array.isArray(marcas.asistencia)) {
            const mapa = new Map();
            marcas.asistencia.forEach(item => {
                mapa.set(String(item.id_ficha), item);
                if (item.dni) mapa.set(`dni:${item.dni}`, item);
            });
            asistenciaMarcasServidor = { clave, porClave: mapa };
            asistenciaPlantillaServidor = { clave, trabajadores: marcas.plantilla || [] };
        }
        pintarTablaAsistencia();
    }).catch(error => mostrarNotificacionHorarios(error.message, "error"));
}

async function confirmarAsistenciasActuales() {
    const fecha = document.querySelector("#attendanceDate")?.value || formatearFechaISO(new Date());
    const sedeId = Number(document.querySelector("#attendanceSedeFilter")?.value || window.AGENDA_SCOPE?.sedeId || 0);
    const turnoId = document.querySelector("#attendanceTurnoFilter")?.value || "";
    if (!fecha || !sedeId) {
        mostrarErrorHorarios("Selecciona una fecha y una sede válidas antes de confirmar.");
        return;
    }
    const sedeNombre = obtenerSede(sedeId)?.nombre || `Sede ${sedeId}`;
    const turnoNombre = turnoId ? (obtenerTurno(turnoId)?.nombre || "Seleccionado") : "Todos los turnos";
    const ok = await abrirDialogoHorarios({
        titulo: "Confirmar asistencias del día",
        texto: "Al confirmar, estas asistencias quedarán bloqueadas para edición por el Admin de sede. Solo RR. HH. o Administración General podrán desbloquearlas o editarlas con motivo.",
        contexto: [["Fecha", fecha], ["Sede", sedeNombre], ["Turno", turnoNombre]],
        campos: [{ nombre: "motivo", label: "Observación opcional", tipo: "textarea", obligatorio: false }],
        guardar: async valores => {
            const response = await fetch("/api/asistencia/confirmar", {
                method: "POST",
                credentials: "same-origin",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({
                    fecha,
                    id_sede: sedeId,
                    id_turno: obtenerTurnoKeyAsistencia(turnoId),
                    motivo: valores.motivo || "",
                }),
            });
            const data = await response.json();
            if (!response.ok) throw new Error(data.message || data.error || "No se pudo confirmar la asistencia.");
            asistenciaConfirmacionEstado = {
                clave: `${fecha}|${sedeId}|${obtenerTurnoKeyAsistencia(turnoId)}`,
                bloqueada: true,
                confirmacion: data.confirmacion || null,
                puedeDesbloquear: usuarioPuedeGestionarBloqueada(),
            };
        },
    });
    if (ok) {
        mostrarNotificacionHorarios("Asistencias confirmadas y bloqueadas correctamente.", "success");
        pintarTablaAsistencia();
    }
}

async function desbloquearAsistenciasActuales() {
    const fecha = document.querySelector("#attendanceDate")?.value || formatearFechaISO(new Date());
    const sedeId = Number(document.querySelector("#attendanceSedeFilter")?.value || window.AGENDA_SCOPE?.sedeId || 0);
    const turnoId = document.querySelector("#attendanceTurnoFilter")?.value || "";
    const sedeNombre = obtenerSede(sedeId)?.nombre || `Sede ${sedeId}`;
    const turnoNombre = turnoId ? (obtenerTurno(turnoId)?.nombre || "Seleccionado") : "Todos los turnos";
    const ok = await abrirDialogoHorarios({
        titulo: "Desbloquear asistencias confirmadas",
        texto: "Esta acción quedará registrada con una nueva versión y tu usuario en auditoría.",
        contexto: [["Fecha", fecha], ["Sede", sedeNombre], ["Turno", turnoNombre]],
        campos: [{ nombre: "motivo", label: "Motivo obligatorio", tipo: "textarea", obligatorio: true }],
        guardar: async valores => {
            const response = await fetch("/api/asistencia/desbloquear", {
                method: "POST",
                credentials: "same-origin",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({
                    fecha,
                    id_sede: sedeId,
                    id_turno: obtenerTurnoKeyAsistencia(turnoId),
                    motivo: valores.motivo,
                }),
            });
            const data = await response.json();
            if (!response.ok) throw new Error(data.message || data.error || "No se pudo desbloquear.");
            asistenciaConfirmacionEstado = {
                clave: `${fecha}|${sedeId}|${obtenerTurnoKeyAsistencia(turnoId)}`,
                bloqueada: false,
                confirmacion: data.confirmacion || null,
                puedeDesbloquear: true,
            };
        },
    });
    if (ok) {
        mostrarNotificacionHorarios("Asistencias desbloqueadas para revisión.", "success");
        pintarTablaAsistencia();
    }
}

function pintarTablaAsistencia() {
    const tabla = document.querySelector("#attendanceTableBody");
    if (!tabla || typeof obtenerAsistencias !== "function") return;
    const fecha = document.querySelector("#attendanceDate")?.value || formatearFechaISO(new Date());
    const sedeId = Number(document.querySelector("#attendanceSedeFilter")?.value || 0);
    const turnoId = Number(document.querySelector("#attendanceTurnoFilter")?.value || 0);
    const turnoKey = obtenerTurnoKeyAsistencia(turnoId);
    const claveActual = `${fecha}|${sedeId}|${turnoKey}`;
    const bloqueada = asistenciaConfirmacionEstado.clave === claveActual ? asistenciaConfirmacionEstado.bloqueada : false;
    const confirmacion = asistenciaConfirmacionEstado.clave === claveActual ? asistenciaConfirmacionEstado.confirmacion : null;
    const puedeEditarBloqueada = usuarioPuedeGestionarBloqueada();
    const bloquearEdicion = bloqueada && !puedeEditarBloqueada;

    actualizarControlesBloqueoAsistencia(bloqueada, confirmacion);

    const registros = obtenerAsistenciaDelDia(fecha);
    const subareas = obtenerColeccion("subareas") || [];
    const marcasMapa = asistenciaMarcasServidor.clave === claveActual ? asistenciaMarcasServidor.porClave : new Map();

    const roster = asistenciaPlantillaServidor.clave === claveActual ? asistenciaPlantillaServidor.trabajadores : null;
    const trabajadoresVisibles = (roster || [])
        .filter(item => !turnoId || Number(item.turnoId) === turnoId)
        .map(item => {
            const trabajador = { ...(obtenerTrabajador(item.trabajadorId) || {}), ...item, id: item.trabajadorId };
            const turno = obtenerTurno(item.turnoId);
            const horario = { ...(obtenerHorarioReal(trabajador.id, fecha) || {}), sedeId: item.sedeId,
                turnoId: item.turnoId, turno: turno?.nombre, horaInicio: turno?.horaInicio, horaFin: turno?.horaFin };
            const puestoObj = subareas.find(s => Number(s.id) === Number(trabajador.subareaId));
            const prioridad = obtenerPrioridadPuestoAsistencia(sedeId, turnoId || item.turnoId, trabajador.subareaId);
            return { trabajador, horario, puestoObj, prioridad };
        })
        .sort((a, b) =>
            a.prioridad - b.prioridad
            || String(a.puestoObj?.nombre || "ZZZ").localeCompare(String(b.puestoObj?.nombre || "ZZZ"))
            || nombreCompleto(a.trabajador).localeCompare(nombreCompleto(b.trabajador))
        );

    const idsVisibles = new Set(trabajadoresVisibles.map(item => Number(item.trabajador.id)));
    const registroPara = trabajadorId => registros.find(registro => Number(registro.trabajadorId) === Number(trabajadorId));
    const marcaSrvPara = trabajador => marcasMapa.get(String(trabajador.id)) || (trabajador.dni ? marcasMapa.get(`dni:${trabajador.dni}`) : null);

    // Determina dinámicamente si mostrar columnas de refrigerio
    const filasInfo = trabajadoresVisibles.map(({ trabajador, horario, puestoObj, prioridad }) => {
        const registro = registroPara(trabajador.id);
        const srv = marcaSrvPara(trabajador);
        const turno = obtenerTurno(horario?.turnoId || trabajador.turnoId);
        const tiposSrv = srv?.tipos || [];
        const horaDe = tipo => {
            const hit = tiposSrv.find(t => t.tipo === tipo);
            return hit?.timestamp ? hit.timestamp.slice(11, 16) : "";
        };
        const entradaReal = horaDe("entrada") || registro?.horaEntrada || "";
        const refSalida = horaDe("refrigerio_salida") || registro?.refrigerioSalida || "";
        const refRetorno = horaDe("refrigerio_retorno") || registro?.refrigerioRetorno || "";
        const salidaReal = horaDe("salida") || registro?.horaSalida || "";
        const tieneRef = turnoTieneRefrigerio(turno, horario) || Boolean(refSalida || refRetorno);
        return { trabajador, horario, puestoObj, prioridad, registro, srv, turno, entradaReal, refSalida, refRetorno, salidaReal, tieneRef };
    });

    const mostrarRefrigerio = filasInfo.some(info => info.tieneRef);
    const tablaEl = document.querySelector("#attendanceDataTable");
    tablaEl?.querySelectorAll("th[data-ref-col]").forEach(th => { th.hidden = !mostrarRefrigerio; });

    tabla.innerHTML = filasInfo.map(info => {
        const { trabajador, horario, puestoObj, prioridad, registro, srv, turno, entradaReal, refSalida, refRetorno, salidaReal, tieneRef } = info;
        const resumen = srv?.calculo
            ? {
                horasTrabajadas: srv.calculo.efectivas || 0,
                tardanza: Math.max(0, Number(srv.calculo.tardanza || 0) - Number(srv.calculo.tolerancia_entrada || 0)),
                horasExtras: srv.calculo.exceso?.total || 0,
            }
            : (registro ? calcularResumenAsistencia({ ...registro, horaEntrada: entradaReal || registro.horaEntrada, horaSalida: salidaReal || registro.horaSalida }) : null);

        const duplicado = Boolean(registro?.duplicado) || Boolean(srv?.alertas?.some(a => a.code === "duplicado"));
        const esFalta = registro?.estado === "falta" || horario?.estado === "falta";
        const esDescanso = horario?.estado === "descanso" && !entradaReal;
        const incompleto = !esFalta && !esDescanso && ((entradaReal && !salidaReal) || (!entradaReal && salidaReal));
        const tieneTardanza = Number(resumen?.tardanza || 0) > 0;
        const esAsistio = Boolean(entradaReal && salidaReal && !tieneTardanza && !duplicado && !esFalta);

        let estadoTexto = "Pendiente";
        let estadoClase = "att-badge-pendiente";
        let estadoIcono = `<i class="fa-solid fa-hourglass-half" aria-hidden="true"></i>`;
        if (bloqueada) {
            estadoTexto = "Confirmada";
            estadoClase = "att-badge-confirmada";
            estadoIcono = `<i class="fa-solid fa-lock" aria-hidden="true"></i>`;
        } else if (duplicado || esFalta) {
            estadoTexto = duplicado ? "Duplicado" : "Falta";
            estadoClase = "att-badge-falta";
            estadoIcono = `<i class="fa-solid fa-circle-xmark" aria-hidden="true"></i>`;
        } else if (esDescanso) {
            estadoTexto = "Descanso";
            estadoClase = "att-badge-descanso";
            estadoIcono = `<i class="fa-solid fa-bed" aria-hidden="true"></i>`;
        } else if (incompleto) {
            estadoTexto = "Incompleto";
            estadoClase = "att-badge-incompleto";
            estadoIcono = `<i class="fa-solid fa-triangle-exclamation" aria-hidden="true"></i>`;
        } else if (tieneTardanza) {
            estadoTexto = "Tardanza";
            estadoClase = "att-badge-tardanza";
            estadoIcono = `<i class="fa-solid fa-clock" aria-hidden="true"></i>`;
        } else if (esAsistio) {
            estadoTexto = "Presente / Temprano";
            estadoClase = "att-badge-presente";
            estadoIcono = `<i class="fa-solid fa-circle-check" aria-hidden="true"></i>`;
        }

        const chipsCalculo = [];
        if (resumen && (entradaReal || salidaReal)) {
            if (resumen.horasTrabajadas > 0) chipsCalculo.push(`<span class="calc-chip efectivas" title="Horas efectivas">Efectivas ${escaparHTML(formatearMinutosCorto(resumen.horasTrabajadas))}</span>`);
            if (resumen.tardanza > 0) chipsCalculo.push(`<span class="calc-chip tardanza" title="Minutos de tardanza">Tardanza ${resumen.tardanza}m</span>`);
            if (resumen.horasExtras > 0) chipsCalculo.push(`<span class="calc-chip exceso" title="Minutos de exceso">Exceso ${resumen.horasExtras}m</span>`);
        }
        const calculoHTML = chipsCalculo.length ? `<div class="calc-chips">${chipsCalculo.join("")}</div>` : `<span class="cell-muted">—</span>`;

        const puestoNombre = puestoObj?.nombre ? formatearNombreCatalogo(puestoObj.nombre) : "Sin puesto";
        const refSalidaCell = tieneRef ? (refSalida || "—") : `<span class="cell-muted">No aplica</span>`;
        const refRetornoCell = tieneRef ? (refRetorno || "—") : `<span class="cell-muted">No aplica</span>`;
        const disabledAttr = bloquearEdicion ? "disabled" : "";
        const lockNote = bloquearEdicion ? " (Bloqueada: asistencia confirmada)" : "";
        const progInicio = horario?.horaInicio || turno?.horaInicio || "—";
        const progFin = horario?.horaFin || turno?.horaFin || "—";
        const progRango = (progInicio !== "—" || progFin !== "—") ? `${progInicio} – ${progFin}` : "—";
        const refrigerioCompleto = Boolean(refSalida && refRetorno);
        const refrigerioTipo = refrigerioCompleto ? "refrigerio_salida" : (refSalida && !refRetorno ? "refrigerio_retorno" : "refrigerio_salida");
        const refrigerioIcono = refrigerioTipo === "refrigerio_retorno" ? "fa-rotate-left" : "fa-mug-saucer";
        const refrigerioTitulo = refrigerioCompleto ? "Refrigerio registrado" : (refrigerioTipo === "refrigerio_retorno" ? "Registrar regreso de refrigerio" : "Registrar salida a refrigerio");
        const refrigerioDisabled = bloquearEdicion || refrigerioCompleto ? "disabled" : "";
        const apoyoHTML = trabajador.es_apoyo
            ? `<span class="attendance-state att-badge-apoyo" title="Apoyo desde ${escaparHTML(trabajador.sedeOrigen || "otra sede")}"><i class="fa-solid fa-right-left" aria-hidden="true"></i>Apoyo</span><small class="attendance-support-origin">Desde ${escaparHTML(trabajador.sedeOrigen || "otra sede")}</small>`
            : "";

        return `<tr>
            <td><span class="table-chip chip-position" title="${prioridad < 9999 ? `Prioridad ${prioridad}` : "Sin prioridad configurada"}">${escaparHTML(puestoNombre)}</span></td>
            <td>
                <div class="worker-table-info">
                    ${renderizarAvatarTrabajador(trabajador)}
                    <div><button class="worker-name-button" type="button" onclick="abrirPerfilTrabajador(${trabajador.id})">${escaparHTML(nombreCompleto(trabajador))}</button></div>
                </div>
            </td>
            <td>${renderizarBadgeTurno(turno?.nombre || horario?.turno)}</td>
            <td class="time-cell time-prog attendance-prog"><span class="attendance-prog-range">${escaparHTML(progRango)}</span></td>
            <td class="time-cell time-real">${escaparHTML(entradaReal || "—")}</td>
            <td class="time-cell time-real" data-ref-col="salida" ${mostrarRefrigerio ? "" : "hidden"}>${refSalidaCell}</td>
            <td class="time-cell time-real" data-ref-col="regreso" ${mostrarRefrigerio ? "" : "hidden"}>${refRetornoCell}</td>
            <td class="time-cell time-real">${escaparHTML(salidaReal || "—")}</td>
            <td>${calculoHTML}</td>
            <td>
                <div class="attendance-state-stack">
                    <span class="attendance-state ${estadoClase}">${estadoIcono}${escaparHTML(estadoTexto)}</span>
                    ${apoyoHTML}
                </div>
            </td>
            <td>
                <div class="table-actions-group">
                    ${bloquearEdicion ? `<span class="table-action locked-indicator" title="Asistencia confirmada y bloqueada"><i class="fa-solid fa-lock"></i></span>` : ""}
                    <button class="table-action action-labeled action-entrada" type="button" ${disabledAttr} data-attendance-mark="${trabajador.id}" data-mark-type="entrada" title="Registrar entrada${lockNote}" aria-label="Registrar entrada"><i class="fa-solid fa-right-to-bracket" aria-hidden="true"></i><span>Entrada</span></button>
                    <button class="table-action action-labeled action-refrigerio" type="button" ${refrigerioDisabled} data-attendance-mark="${trabajador.id}" data-mark-type="${refrigerioTipo}" title="${refrigerioTitulo}${refrigerioCompleto ? "" : lockNote}" aria-label="${refrigerioTitulo}"><i class="fa-solid ${refrigerioIcono}" aria-hidden="true"></i><span>Refrigerio</span></button>
                    <button class="table-action action-labeled action-salida" type="button" ${disabledAttr} data-attendance-mark="${trabajador.id}" data-mark-type="salida" title="Registrar salida${lockNote}" aria-label="Registrar salida"><i class="fa-solid fa-right-from-bracket" aria-hidden="true"></i><span>Salida</span></button>
                    <button class="table-action action-labeled action-editar" type="button" ${disabledAttr} data-attendance-correct="${trabajador.id}" title="Editar: proponer corrección${lockNote}" aria-label="Editar: proponer corrección"><i class="fa-solid fa-pen" aria-hidden="true"></i><span>Editar</span></button>
                </div>
            </td>
        </tr>`;
    }).join("");

    tabla.querySelectorAll("[data-attendance-mark]").forEach(button => button.addEventListener("click", () => registrarMarcaServidorDesdeInterfaz(button.dataset.attendanceMark, button.dataset.markType)));
    tabla.querySelectorAll("[data-attendance-correct]").forEach(button => button.addEventListener("click", () => proponerCorreccionDesdeInterfaz(button.dataset.attendanceCorrect)));

    const filasResumen = filasInfo.map(info => {
        if (info.srv?.calculo) {
            const tardanza = Math.max(0, Number(info.srv.calculo.tardanza || 0) - Number(info.srv.calculo.tolerancia_entrada || 0));
            return {
                presente: Boolean(info.entradaReal),
                tardanza,
                clasificacion: typeof clasificarAsistencia === "function" ? clasificarAsistencia(tardanza, 0) : null,
                horasExtras: Number(info.srv.calculo.exceso?.total || 0),
            };
        }
        const local = info.registro ? calcularResumenAsistencia({ ...info.registro, horaEntrada: info.entradaReal || info.registro.horaEntrada, horaSalida: info.salidaReal || info.registro.horaSalida }) : null;
        return {
            presente: Boolean(info.entradaReal || info.registro?.horaEntrada),
            tardanza: Number(local?.tardanza || 0),
            clasificacion: local?.clasificacion || null,
            horasExtras: Number(local?.horasExtras || 0),
        };
    });
    const resumen = {
        total: filasInfo.length,
        presentes: filasResumen.filter(item => item.presente).length,
        tardanzas: filasResumen.filter(item => item.tardanza > 0).length,
        tardanzasLeves: filasResumen.filter(item => item.clasificacion?.estado === "tardanza_leve").length,
        tardanzasGraves: filasResumen.filter(item => item.clasificacion?.estado === "tardanza_grave").length,
        horasExtras: filasResumen.reduce((total, item) => total + item.horasExtras, 0),
    };
    const tarjetasAsistencia = [
        { clase: "kpi-total", icono: "fa-users", etiqueta: "Total", valor: resumen.total },
        { clase: "kpi-presentes", icono: "fa-user-check", etiqueta: "Presentes", valor: resumen.presentes },
        { clase: "kpi-tardanzas", icono: "fa-clock", etiqueta: "Tardanzas", valor: resumen.tardanzas },
        { clase: "kpi-leves", icono: "fa-hourglass-half", etiqueta: "Leves", valor: resumen.tardanzasLeves },
        { clase: "kpi-graves", icono: "fa-triangle-exclamation", etiqueta: "Graves", valor: resumen.tardanzasGraves },
        { clase: "kpi-horas-extra", icono: "fa-business-time", etiqueta: "Horas extra", valor: `${resumen.horasExtras} min` },
    ];
    const panel = document.querySelector("#attendanceSummary");
    if (panel) panel.innerHTML = tarjetasAsistencia.map(tarjeta => `<div class="attendance-kpi ${tarjeta.clase}"><span class="attendance-kpi-icon"><i class="fa-solid ${tarjeta.icono}" aria-hidden="true"></i></span><div class="attendance-kpi-copy"><small class="attendance-kpi-label">${escaparHTML(tarjeta.etiqueta)}</small><strong class="attendance-kpi-value">${escaparHTML(tarjeta.valor)}</strong></div></div>`).join("");
}

function renderizarAsistencia() {
    pintarTablaAsistencia();
    const fecha = document.querySelector("#attendanceDate")?.value || formatearFechaISO(new Date());
    const sedeId = Number(document.querySelector("#attendanceSedeFilter")?.value || 0);
    const turnoId = Number(document.querySelector("#attendanceTurnoFilter")?.value || 0);
    sincronizarEstadoAsistenciaServidor(fecha, sedeId, turnoId);
}

let selectedClosingPeriodId = null;

function closingCurrentSede() {
    const scope = window.AGENDA_SCOPE || {};
    if (scope.role !== "admin_general" && scope.sedeId) return Number(scope.sedeId);
    return Number(document.querySelector("#closingSedeFilter")?.value || 0);
}

async function cargarCierres() {
    const select = document.querySelector("#closingSedeFilter");
    if (select && !select.options.length) {
        select.innerHTML = obtenerSedes().filter(item => item.estado === "activo").map(item =>
            `<option value="${item.id}">${escaparHTML(item.nombre)}</option>`).join("");
    }
    try {
        const response = await fetch("/api/horarios/cierres");
        const data = await response.json();
        if (!response.ok) throw new Error(data.message || "No se pudieron cargar cierres");
        const tbody = document.querySelector("#closingTableBody");
        if (!tbody) return;
        const rows = data.periodos || [];
        tbody.innerHTML = rows.map(row =>
            `<tr data-closing-row="${row.id_periodo}">
                <td>${escaparHTML(row.fecha_inicio)} a ${escaparHTML(row.fecha_fin)}</td>
                <td>${escaparHTML(obtenerSedes().find(sede => Number(sede.id) === Number(row.id_sede))?.nombre || row.id_sede)}</td>
                <td><span class="closing-state">${escaparHTML(row.estado)}</span></td>
                <td>v${row.version}</td>
                <td>${escaparHTML(row.cerrado_en || "-")}</td>
                <td><button type="button" class="table-action" data-select-closing="${row.id_periodo}" title="Seleccionar periodo"><i class="fa-solid fa-check"></i></button></td>
            </tr>`).join("");
        tbody.querySelectorAll("[data-select-closing]").forEach(button => button.addEventListener("click", () => {
            selectedClosingPeriodId = Number(button.dataset.selectClosing);
            tbody.querySelectorAll("tr").forEach(row => row.classList.remove("selected"));
            button.closest("tr")?.classList.add("selected");
        }));
        const kpis = document.querySelector("#closingKpis");
        if (kpis) kpis.innerHTML = `<span>Periodos <strong>${rows.length}</strong></span><span>Cerrados <strong>${rows.filter(row => row.estado.includes("Cerrado")).length}</strong></span><span>En revisión <strong>${rows.filter(row => row.estado === "Enviado a cierre").length}</strong></span>`;
    } catch (error) {
        mostrarNotificacionHorarios(error.message, "error");
    }
}

async function closingAction(action) {
    if (action !== "create" && !selectedClosingPeriodId) {
        mostrarNotificacionHorarios("Selecciona un periodo", "error");
        return;
    }
    let url = "";
    let payload = {};
    if (action === "create") {
        url = "/api/horarios/cierres";
        payload = {
            id_sede: closingCurrentSede(),
            tipo: document.querySelector("#closingPeriodType")?.value || "mensual",
            fecha_inicio: document.querySelector("#closingStart")?.value,
            fecha_fin: document.querySelector("#closingEnd")?.value,
        };
    } else if (action === "reopen") {
        const motivo = await pedirMotivoHorarios("Reabrir periodo");
        if (!motivo) return;
        url = `/api/horarios/cierres/${selectedClosingPeriodId}/reabrir`;
        payload = { motivo };
    } else {
        url = `/api/horarios/cierres/${selectedClosingPeriodId}/${action}`;
        payload = {};
    }
    try {
        const response = await fetch(url, {
            method: action === "create" ? "POST" : "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(payload),
        });
        const data = await response.json();
        if (!response.ok) throw Object.assign(new Error(data.message || data.error || "No se pudo ejecutar"), data);
        if (action === "create") selectedClosingPeriodId = data.periodo.id_periodo;
        mostrarNotificacionHorarios(action === "create" ? "Periodo creado" : "Cierre actualizado", "success");
        cargarCierres();
    } catch (error) {
        const alerts = error.alerts || [];
        if (alerts.length) mostrarNotificacionHorarios(alerts.map(item => item.message).join(" | "), "error");
        else mostrarNotificacionHorarios(error.message, "error");
    }
}

function inicializarCierresReportes() {
    const select = document.querySelector("#closingSedeFilter");
    if (select) select.innerHTML = obtenerSedes().filter(item => item.estado === "activo").map(item =>
        `<option value="${item.id}">${escaparHTML(item.nombre)}</option>`).join("");
    const today = new Date();
    const start = new Date(today.getFullYear(), today.getMonth(), 1);
    const end = new Date(today.getFullYear(), today.getMonth() + 1, 0);
    document.querySelector("#closingStart")?.setAttribute("value", formatearFechaISO(start));
    document.querySelector("#closingEnd")?.setAttribute("value", formatearFechaISO(end));
    document.querySelector("#closingStart") && (document.querySelector("#closingStart").value = formatearFechaISO(start));
    document.querySelector("#closingEnd") && (document.querySelector("#closingEnd").value = formatearFechaISO(end));
    document.querySelector("#btnCreateClosing")?.addEventListener("click", () => closingAction("create"));
    document.querySelector("#btnSendClosing")?.addEventListener("click", () => closingAction("enviar"));
    document.querySelector("#btnClosePeriod")?.addEventListener("click", () => closingAction("cerrar"));
    document.querySelector("#btnReopenPeriod")?.addEventListener("click", () => closingAction("reopen"));
    document.querySelectorAll("[data-report-export]").forEach(button => button.addEventListener("click", () => {
        if (!selectedClosingPeriodId) {
            mostrarNotificacionHorarios("Selecciona un periodo", "error");
            return;
        }
        window.open(`/api/horarios/reportes/${encodeURIComponent(button.dataset.reportExport)}?id_periodo=${selectedClosingPeriodId}`, "_blank");
    }));
    cargarCierres();
}

function inicializarSolicitudes() {
    const filters = document.querySelectorAll("[data-request-filter]");
    filters.forEach(button => button.addEventListener("click", () => {
        filters.forEach(item => item.classList.remove("active"));
        button.classList.add("active");
        cargarSolicitudes(button.dataset.requestFilter);
    }));
    cargarSolicitudes("Pendientes");
}

let bandejaRevision = '0';
async function cargarSolicitudes(filtro) {
    const container = document.querySelector('#requestList');
    if (!container) return;
    const safe = escaparHTML;
    const MESES_CORTOS = ['Ene','Feb','Mar','Abr','May','Jun','Jul','Ago','Sep','Oct','Nov','Dic'];
    const TIPOS = {
        vacaciones: { label: 'Vacaciones', icon: 'fa-umbrella-beach', tone: 'vacaciones' },
        descanso: { label: 'Descanso', icon: 'fa-bed', tone: 'descanso' },
        permiso: { label: 'Permiso', icon: 'fa-file-lines', tone: 'permiso' },
        apoyo: { label: 'Apoyo', icon: 'fa-right-left', tone: 'apoyo' },
        intercambio: { label: 'Intercambio', icon: 'fa-arrows-rotate', tone: 'intercambio' },
        traslado: { label: 'Traslado de sede', icon: 'fa-location-arrow', tone: 'traslado' },
        incidencia: { label: 'Incidencia', icon: 'fa-triangle-exclamation', tone: 'incidencia' },
        merma: { label: 'Merma', icon: 'fa-arrow-trend-down', tone: 'merma' },
    };
    const tipoMeta = tipo => {
        const key = String(tipo || '').trim().toLowerCase();
        if (TIPOS[key]) return TIPOS[key];
        const raw = String(tipo || 'Solicitud').trim() || 'Solicitud';
        return { label: raw.charAt(0).toUpperCase() + raw.slice(1), icon: 'fa-file-lines', tone: 'permiso' };
    };
    const estadoMeta = estado => {
        const key = String(estado || '').trim().toLowerCase();
        if (key === 'en goce') return { tone: 'aprobada', icon: 'fa-umbrella-beach' };
        if (key.startsWith('aprob')) return { tone: 'aprobada', icon: 'fa-circle-check' };
        if (key.startsWith('rechaz')) return { tone: 'rechazada', icon: 'fa-circle-xmark' };
        if (key.startsWith('observ')) return { tone: 'observada', icon: 'fa-eye' };
        if (key.startsWith('anul')) return { tone: 'anulada', icon: 'fa-ban' };
        if (key.startsWith('borrador')) return { tone: 'borrador', icon: 'fa-pen' };
        if (key === 'vista') return { tone: 'vista', icon: 'fa-eye' };
        if (key === 'registrada') return { tone: 'registrada', icon: 'fa-file-lines' };
        return { tone: 'enviada', icon: 'fa-paper-plane' };
    };
    const parseIso = value => {
        const match = /^(\d{4})-(\d{2})-(\d{2})/.exec(String(value || ''));
        return match ? new Date(Number(match[1]), Number(match[2]) - 1, Number(match[3]), 12) : null;
    };
    const fechaCorta = value => {
        const day = parseIso(value);
        return day ? `${String(day.getDate()).padStart(2, '0')} ${MESES_CORTOS[day.getMonth()]} ${day.getFullYear()}` : (value ? String(value) : 'Sin fecha');
    };
    const fechaRango = (inicio, fin) => {
        const start = parseIso(inicio), end = parseIso(fin || inicio);
        if (!start) return 'Sin fecha';
        const days = end && end >= start ? Math.round((end - start) / 86400000) + 1 : 1;
        const span = end && end.getTime() !== start.getTime() ? `${fechaCorta(inicio)} al ${fechaCorta(fin)}` : fechaCorta(inicio);
        return `${span} (${days} ${days === 1 ? 'día' : 'días'})`;
    };
    const fechaHora = value => {
        if (!value) return 'Sin fecha';
        const stamp = new Date(value);
        if (Number.isNaN(stamp.getTime())) return String(value);
        const pad = number => String(number).padStart(2, '0');
        return `${pad(stamp.getDate())}/${pad(stamp.getMonth() + 1)}/${stamp.getFullYear()} ${pad(stamp.getHours())}:${pad(stamp.getMinutes())}`;
    };
    const iniciales = nombre => String(nombre || '').trim().split(/\s+/).filter(Boolean).slice(0, 2).map(part => part.charAt(0).toUpperCase()).join('') || '?';
    const cargoDe = s => {
        if (s.cargo) return String(s.cargo);
        const nombre = String(s.trabajador || '').trim();
        const worker = typeof obtenerTrabajadores === 'function' ? obtenerTrabajadores().find(w => nombreCompleto(w).trim() === nombre) : null;
        if (!worker) return '';
        const numeros = typeof obtenerNombresCargos === 'function' ? obtenerNombresCargos(worker) : '';
        const puesto = typeof obtenerColeccion === 'function' ? obtenerColeccion('subareas').find(p => String(p.id) === String(worker.subareaId))?.nombre : '';
        return numeros || puesto || '';
    };
    const personLine = s => {
        const cargo = cargoDe(s);
        const sede = [s.sede, s.sede_destino ? `→ ${s.sede_destino}` : ''].filter(Boolean).join(' ');
        return [cargo, sede].filter(Boolean).join(' · ') || 'Sin sede asignada';
    };
    const docCardHTML = (s, index, resolved) => {
        const meta = tipoMeta(s.tipo);
        const estado = String(s.estado || 'Registrada');
        const state = estadoMeta(estado);
        const workerName = String(s.trabajador || 'Sin ficha').trim();
        const codigo = String(s.codigo || '');
        const motivo = String(s.motivo || s.titulo || '').trim() || 'Sin detalle';
        const extra = s.tipo === 'merma' && s.producto ? `${s.producto.nombre} · ${s.producto.cantidad} ${s.producto.unidad}` : '';
        const perPerson = s.monto_por_persona
            ? `<li><i class="fa-solid fa-coins" aria-hidden="true"></i><span><b>Descuento:</b> ${safe(s.monto_texto || '')} · ${safe(s.monto_por_persona)}</span></li>`
            : '';
        const reviewer = s.revisado_rol || s.revisado_por || '';
        const footer = resolved
            ? `<footer class="request-resolution"><span class="request-result is-${state.tone}"><i class="fa-solid ${state.tone === 'rechazada' ? 'fa-circle-xmark' : 'fa-circle-check'}" aria-hidden="true"></i>${safe(estado)}${reviewer ? ` por ${safe(reviewer)}` : ''}</span><time class="request-date" datetime="${safe(s.revisado_en || '')}">${safe(fechaHora(s.revisado_en))}</time></footer><button type="button" class="request-btn request-btn-doc"><i class="fa-solid fa-file-lines" aria-hidden="true"></i>Ver documento</button>`
            : `<p class="request-doc-hint"><i class="fa-solid fa-eye" aria-hidden="true"></i>Abre el documento para marcarlo como Vista y revisar la evidencia antes de aprobar o rechazar.</p><button type="button" class="request-btn request-btn-doc"><i class="fa-solid fa-file-lines" aria-hidden="true"></i>Ver documento</button>`;
        return `<article class="request-card request-doc tone-${meta.tone} ${resolved ? 'is-resolved' : 'is-pending'}" style="--i:${index}" data-doc-open data-doc-source="${safe(s.origen)}" data-doc-id="${safe(s.id_solicitud)}" role="button" tabindex="0">
            <header class="request-card-head">
                <span class="request-type tone-${meta.tone}"><i class="fa-solid ${meta.icon}" aria-hidden="true"></i>${safe(meta.label)}</span>
                <span class="request-state is-${state.tone}"><i class="fa-solid ${state.icon}" aria-hidden="true"></i>${safe(estado)}</span>
            </header>
            <div class="request-person">
                <span class="request-avatar" aria-hidden="true">${safe(iniciales(workerName))}</span>
                <div class="request-person-copy"><strong>${safe(workerName)}</strong><small>${safe([s.cargo, s.sede, codigo].filter(Boolean).join(' · '))}</small></div>
            </div>
            <ul class="request-facts">
                <li><i class="fa-regular fa-calendar" aria-hidden="true"></i><span><b>Fecha:</b> ${safe(s.fecha_hora_texto || fechaCorta(s.fecha))}</span></li>
                <li><i class="fa-regular fa-comment-dots" aria-hidden="true"></i><span><b>Motivo:</b> ${safe(motivo)}${extra ? ` · ${safe(extra)}` : ''}</span></li>
                ${perPerson}
            </ul>
            ${footer}
        </article>`;
    };
    const cardHTML = (s, index, resolved) => {
        if (s.es_documento) return docCardHTML(s, index, resolved);
        const meta = tipoMeta(s.tipo);
        const estado = String(s.estado || '');
        const state = estadoMeta(estado);
        const workerName = String(s.trabajador || 'Sin ficha').trim();
        const motivo = String(s.motivo || '').trim() || 'Sin motivo adicional';
        const approved = state.tone === 'aprobada';
        const rejected = state.tone === 'rechazada' || state.tone === 'anulada';
        const resultVerb = approved ? 'Aprobado' : rejected ? (state.tone === 'anulada' ? 'Anulado' : 'Rechazado') : 'Observado';
        const resultIcon = approved ? 'fa-circle-check' : rejected ? 'fa-circle-xmark' : 'fa-circle-exclamation';
        const reviewer = s.revisado_rol || s.revisado_por || 'RR. HH.';
        const stepIcons = { done: 'fa-circle-check', current: 'fa-circle-half-stroke', pending: 'fa-circle', rejected: 'fa-circle-xmark' };
        const stepsHTML = Array.isArray(s.pasos) && s.pasos.length
            ? `<ol class="request-steps" aria-label="Línea de tiempo de la solicitud">${s.pasos.map((paso, i) => `<li class="request-step is-${safe(paso.state || 'pending')}"><span class="request-step-dot" aria-hidden="true"><i class="fa-solid ${stepIcons[paso.state] || stepIcons.pending}"></i></span><span><em>${i + 1}.</em> ${safe(paso.label || '')}</span></li>`).join('')}</ol>`
            : '';
        const footer = resolved
            ? `<footer class="request-resolution"><span class="request-result is-${state.tone}"><i class="fa-solid ${resultIcon}" aria-hidden="true"></i>${safe(`${resultVerb} por ${reviewer}`)}</span><time class="request-date" datetime="${safe(s.revisado_en || '')}">${safe(fechaHora(s.revisado_en))}</time></footer>`
            : s.puede_resolver
                ? `<div class="request-actions"><button type="button" class="request-btn request-btn-reject" data-request-action="rechazar" data-request-source="${safe(s.origen)}" data-request-id="${safe(s.id_solicitud)}"><i class="fa-solid fa-xmark" aria-hidden="true"></i>Rechazar</button><button type="button" class="request-btn request-btn-approve" data-request-action="aprobar" data-request-source="${safe(s.origen)}" data-request-id="${safe(s.id_solicitud)}"><i class="fa-solid fa-check" aria-hidden="true"></i>Aprobar</button></div>`
                : '<p class="request-waiting"><i class="fa-solid fa-hourglass-half" aria-hidden="true"></i>Pendiente de aprobación por RR. HH. o Admin General</p>';
        return `<article class="request-card tone-${meta.tone} ${resolved ? 'is-resolved' : 'is-pending'}" style="--i:${index}">
            <header class="request-card-head">
                <span class="request-type tone-${meta.tone}"><i class="fa-solid ${meta.icon}" aria-hidden="true"></i>${safe(meta.label)}</span>
                <span class="request-state is-${state.tone}"><i class="fa-solid ${state.icon}" aria-hidden="true"></i>${safe(estado || 'Pendiente')}</span>
            </header>
            <div class="request-person">
                <span class="request-avatar" aria-hidden="true">${safe(iniciales(workerName))}</span>
                <div class="request-person-copy"><strong>${safe(workerName)}</strong><small>${safe(personLine(s))}</small></div>
            </div>
            <ul class="request-facts">
                <li><i class="fa-regular fa-calendar" aria-hidden="true"></i><span><b>Fecha:</b> ${safe(fechaRango(s.fecha_inicio, s.fecha_fin))}</span></li>
                <li><i class="fa-regular fa-comment-dots" aria-hidden="true"></i><span><b>Motivo:</b> ${safe(motivo)}</span></li>
            </ul>
            ${stepsHTML}
            ${footer}
        </article>`;
    };
    try {
        const data = await horariosJson('/api/horarios/bandeja');
        bandejaRevision = data.revision;
        const solicitudes = (data.solicitudes || []).filter(s => !filtro || filtro === 'Pendientes' || s.tipo === filtro);
        const isDoc = s => !!s.es_documento;
        const pending = solicitudes.filter(s => isDoc(s) ? !s.resuelto : ['Enviada', 'Observada'].includes(s.estado));
        const history = solicitudes.filter(s => isDoc(s) ? !!s.resuelto : !['Enviada', 'Observada', 'Borrador'].includes(s.estado));
        const count = document.querySelector('#requestCount');
        if (count) count.textContent = pending.length;
        const render = (items, resolved) => items.length
            ? `<div class="request-grid">${items.map((s, index) => cardHTML(s, index, resolved)).join('')}</div>`
            : '<p class="request-empty"><i class="fa-regular fa-folder-open" aria-hidden="true"></i><span>No hay solicitudes en este bloque.</span></p>';
        const badge = total => `<span class="request-section-count">${total}</span>`;
        container.innerHTML =
            `<section class="request-section"><h3><i class="fa-solid fa-inbox" aria-hidden="true"></i>Pendientes de aprobación ${badge(pending.length)}</h3>${render(pending, false)}</section>` +
            `<section class="request-section"><h3><i class="fa-solid fa-clock-rotate-left" aria-hidden="true"></i>Historial de aprobaciones / resueltas ${badge(history.length)}</h3>${render(history, true)}</section>`;
        container.querySelectorAll('[data-request-action]').forEach(button => button.onclick = async () => {
            const actions = button.closest('.request-actions');
            const card = button.closest('.request-card');
            actions?.querySelectorAll('button').forEach(b => b.disabled = true);
            card?.classList.add('is-resolving');
            button.classList.add('is-loading');
            await resolverSolicitud(button.dataset.requestId, button.dataset.requestAction, button.dataset.requestSource);
        });
        container.querySelectorAll('[data-doc-open]').forEach(card => {
            const open = async () => {
                if (card.classList.contains('is-resolving')) return;
                card.classList.add('is-resolving');
                try { await abrirDocumentoSolicitud(card.dataset.docSource, card.dataset.docId); }
                finally { card.classList.remove('is-resolving'); }
            };
            card.onclick = open;
            card.onkeydown = event => { if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); open(); } };
        });
    } catch (error) { container.textContent = error.message; }
}
async function resolverSolicitud(id, accion, source = 'sql') {
    try {
        await guardarAccionAsistencia(`/api/horarios/bandeja/${source}/${id}/resolver`, { accion, revision: bandejaRevision });
        mostrarNotificacionHorarios(accion === 'aprobar' ? 'Solicitud aprobada' : 'Solicitud rechazada', 'success');
        await sincronizarAgendaConServidor();
        asistenciaPlantillaServidor = { clave: '', trabajadores: [] };
        asistenciaMarcasServidor = { clave: '', porClave: new Map() };
    } catch (error) { mostrarNotificacionHorarios(error.message, 'error'); }
    await cargarSolicitudes();
}

let solicitudDocEscape = null;
function _docFechaHora(value) {
    if (!value) return '—';
    const stamp = new Date(value);
    if (Number.isNaN(stamp.getTime())) return String(value);
    const pad = number => String(number).padStart(2, '0');
    return `${pad(stamp.getDate())}/${pad(stamp.getMonth() + 1)}/${stamp.getFullYear()} ${pad(stamp.getHours())}:${pad(stamp.getMinutes())}`;
}
function cerrarZoomDocumento() {
    document.querySelector('#docZoomOverlay')?.remove();
}
function abrirZoomDocumento(url, alt) {
    cerrarZoomDocumento();
    const safe = typeof escaparHTML === 'function' ? escaparHTML : value => String(value ?? '');
    const zoom = document.createElement('div');
    zoom.id = 'docZoomOverlay';
    zoom.className = 'doc-zoom-overlay active';
    zoom.innerHTML = `<button type="button" class="doc-zoom-close" aria-label="Cerrar ampliación"><i class="fa-solid fa-xmark" aria-hidden="true"></i></button><img src="${safe(url)}" alt="${safe(alt || 'Evidencia ampliada')}">`;
    zoom.addEventListener('click', event => {
        if (event.target === zoom || event.target.closest('.doc-zoom-close')) cerrarZoomDocumento();
    });
    document.body.appendChild(zoom);
}
function cerrarDocumentoModal() {
    document.querySelector('#documentoModal')?.remove();
    cerrarZoomDocumento();
    if (solicitudDocEscape) { document.removeEventListener('keydown', solicitudDocEscape); solicitudDocEscape = null; }
}
function mostrarDocumentoSolicitud(doc) {
    cerrarDocumentoModal();
    const safe = typeof escaparHTML === 'function' ? escaparHTML : value => String(value ?? '');
    const isMerma = doc.tipo === 'merma';
    const tone = isMerma ? 'merma' : 'incidencia';
    const typeIcon = isMerma ? 'fa-arrow-trend-down' : 'fa-triangle-exclamation';
    const estadoKey = String(doc.estado_key || 'registrada');
    const stateTone = estadoKey === 'aprobada' ? 'aprobada' : estadoKey === 'rechazada' ? 'rechazada' : estadoKey === 'vista' ? 'vista' : 'registrada';
    const stateIcon = estadoKey === 'aprobada' ? 'fa-circle-check' : estadoKey === 'rechazada' ? 'fa-circle-xmark' : estadoKey === 'vista' ? 'fa-eye' : 'fa-file-lines';
    const pasos = Array.isArray(doc.pasos) ? doc.pasos : [];
    const timeline = `<ol class="doc-steps" aria-label="Línea de tiempo del documento">${pasos.map((paso, i) => `<li class="doc-step is-${safe(paso.state || 'pending')}" data-step="${safe(paso.key || '')}">
        <span class="doc-step-icon" aria-hidden="true"><i class="fa-solid ${safe(paso.icon || 'fa-circle')}"></i></span>
        <div class="doc-step-copy">
            <strong>${i + 1}. ${safe(paso.label || '')}${paso.resultado ? ` <em class="doc-step-result">${safe(paso.resultado)}</em>` : ''}</strong>
            ${paso.fecha ? `<small>${safe(paso.fecha)}</small>` : ''}
            ${paso.actor ? `<small>${safe(paso.actor)}${paso.rol ? ` · ${safe(paso.rol)}` : ''}</small>` : ''}
            ${paso.detalle ? `<small class="doc-step-detail">${safe(paso.detalle)}</small>` : ''}
        </div>
        ${paso.done ? '<span class="doc-step-check" aria-label="Completado">✓</span>' : ''}
    </li>`).join('')}</ol>`;
    const people = Array.isArray(doc.involucrados) ? doc.involucrados : [];
    const peopleHTML = people.length
        ? `<ul class="doc-people">${people.map(person => `<li><strong>${safe(person.nombre)}</strong><small>${safe(person.cargo || 'Sin cargo')}${person.monto_texto ? ` · ${safe(person.monto_texto)}` : ''}</small></li>`).join('')}</ul>`
        : `<p>${safe(doc.trabajador || 'Sin ficha')}</p>`;
    const discountHTML = doc.monto_por_persona
        ? `<p class="doc-discount-highlight"><i class="fa-solid fa-coins" aria-hidden="true"></i> ${doc.descuento ? `Descuento total: <strong>${safe(doc.monto_texto || '')}</strong> · ` : ''}Descuento equitativo por persona: <strong>${safe(doc.monto_por_persona)}</strong></p>`
        : '';
    const clas = doc.clasificacion || {};
    const clasificacionHTML = `
        <div><span>Tipo</span><strong>${safe(clas.tipo || doc.titulo || '—')}</strong></div>
        ${clas.gravedad ? `<div><span>Gravedad</span><strong>${safe(clas.gravedad)}</strong></div>` : ''}
        <div><span>Área</span><strong>${safe(clas.area || '—')}</strong></div>
        <div><span>Subárea / Puesto</span><strong>${safe(clas.subarea || '—')}</strong></div>`;
    const producto = isMerma && doc.producto ? doc.producto : null;
    const productHTML = producto ? `<section class="doc-section"><h3><i class="fa-solid fa-box-open" aria-hidden="true"></i> Producto afectado</h3>
        <div class="doc-detail-grid">
            <div><span>Producto</span><strong>${safe(producto.nombre || '—')}</strong></div>
            <div><span>Cantidad</span><strong>${safe(String(producto.cantidad ?? ''))} ${safe(producto.unidad || '')}</strong></div>
            <div><span>Costo unitario</span><strong>${safe(producto.costo_unitario_texto || '—')}</strong></div>
            <div><span>Costo total</span><strong>${safe(producto.costo_total_texto || '—')}</strong></div>
        </div>
        ${doc.monto_por_persona ? `<p class="doc-discount-highlight"><i class="fa-solid fa-coins" aria-hidden="true"></i> Descuento equitativo por persona: <strong>${safe(doc.monto_por_persona)}</strong></p>` : ''}
    </section>` : '';
    const evidencias = Array.isArray(doc.evidencias) ? doc.evidencias.filter(item => item && item.url) : [];
    const evidenceHTML = evidencias.length
        ? `<section class="doc-section"><h3><i class="fa-regular fa-images" aria-hidden="true"></i> Evidencias <small>Clic en la imagen para ampliar</small></h3><div class="doc-evidence-grid">${evidencias.map(item => `<button type="button" class="doc-evidence-item" data-doc-zoom="${safe(item.url)}" aria-label="Ampliar ${safe(item.nombre || 'evidencia')}"><img src="${safe(item.url)}" alt="${safe(item.nombre || 'Evidencia fotográfica')}" loading="lazy"><span><i class="fa-solid fa-magnifying-glass-plus" aria-hidden="true"></i> Ampliar</span></button>`).join('')}</div></section>`
        : '<section class="doc-section"><h3><i class="fa-regular fa-images" aria-hidden="true"></i> Evidencias</h3><p class="doc-empty">Sin evidencia fotográfica adjunta.</p></section>';
    const resolutionHTML = doc.resuelto
        ? `<section class="doc-resolution ${estadoKey === 'rechazada' ? 'is-rechazada' : 'is-aprobada'}"><h3><i class="fa-solid ${estadoKey === 'rechazada' ? 'fa-circle-xmark' : 'fa-circle-check'}" aria-hidden="true"></i> ${safe(doc.estado || 'Resuelta')}</h3><p><strong>${safe(doc.revisado_rol || 'RR. HH. / Admin')}</strong> · ${safe(_docFechaHora(doc.revisado_en))}</p>${doc.motivo_resolucion ? `<p class="doc-resolution-reason">${safe(doc.motivo_resolucion)}</p>` : ''}</section>`
        : '';
    const footerHTML = !doc.resuelto && doc.puede_resolver
        ? `<footer class="doc-foot"><label class="doc-reason" for="docMotivo">Motivo de rechazo <small>Opcional al aprobar · Obligatorio para rechazar</small><textarea id="docMotivo" rows="2" maxlength="1000" placeholder="Escribe el motivo…"></textarea></label><p id="docStatus" class="doc-status" role="status" aria-live="polite"></p><div class="doc-foot-actions"><button type="button" class="doc-btn doc-btn-reject" data-doc-action="rechazar"><i class="fa-solid fa-xmark" aria-hidden="true"></i> Rechazar</button><button type="button" class="doc-btn doc-btn-approve" data-doc-action="aprobar"><i class="fa-solid fa-check" aria-hidden="true"></i> Aprobar</button></div></footer>`
        : `<footer class="doc-foot doc-foot-readonly"><p class="doc-foot-note">${doc.resuelto ? 'Documento resuelto. El historial conserva la fecha, el responsable y el motivo.' : 'Solo RR. HH. o Administración General puede aprobar o rechazar este documento.'}</p><div class="doc-foot-actions"><button type="button" class="doc-btn doc-btn-close" data-doc-close>Cerrar</button></div></footer>`;
    const overlay = document.createElement('div');
    overlay.id = 'documentoModal';
    overlay.className = 'modal-overlay doc-modal-overlay active';
    overlay.innerHTML = `<div class="doc-modal" role="dialog" aria-modal="true" aria-label="Documento ${safe(doc.codigo || '')}">
        <header class="doc-head">
            <div class="doc-head-top">
                <span class="doc-code">${safe(doc.codigo || '')}</span>
                <span class="request-type tone-${tone}"><i class="fa-solid ${typeIcon}" aria-hidden="true"></i>${safe(doc.tipo_label || (isMerma ? 'Merma' : 'Incidencia'))}</span>
                <span class="request-state is-${stateTone}"><i class="fa-solid ${stateIcon}" aria-hidden="true"></i>${safe(doc.estado || 'Registrada')}</span>
                <button type="button" class="doc-close" data-doc-close aria-label="Cerrar documento"><i class="fa-solid fa-xmark" aria-hidden="true"></i></button>
            </div>
            <h2 class="doc-title">${safe(doc.titulo || 'Documento')}</h2>
            <p class="doc-subtitle">${safe(isMerma ? 'Reporte de merma' : 'Reporte de incidencia')} · ${safe(doc.sede || 'Sin sede')}</p>
            ${timeline}
        </header>
        <div class="doc-body">
            <section class="doc-section doc-meta"><h3><i class="fa-regular fa-clock" aria-hidden="true"></i> Datos generales</h3>
                <div class="doc-meta-grid">
                    <div><span>Código</span><strong>${safe(doc.codigo || '—')}</strong></div>
                    <div><span>Fecha y hora</span><strong>${safe(doc.fecha_hora_texto || doc.fecha_texto || '—')}</strong></div>
                    <div><span>Sede</span><strong>${safe(doc.sede || '—')}</strong></div>
                    <div><span>Turno</span><strong>${safe(doc.turno || '—')}</strong></div>
                    <div><span>Encargado que registró</span><strong>${safe(doc.encargado || '—')}${doc.registrado_rol ? ` · ${safe(doc.registrado_rol)}` : ''}</strong></div>
                </div>
            </section>
            <section class="doc-section"><h3><i class="fa-solid fa-users" aria-hidden="true"></i> Involucrado(s)</h3>${peopleHTML}${discountHTML}</section>
            ${productHTML}
            <section class="doc-section"><h3><i class="fa-solid fa-list-check" aria-hidden="true"></i> Clasificación</h3><div class="doc-detail-grid">${clasificacionHTML}</div></section>
            <section class="doc-section"><h3><i class="fa-regular fa-comment-dots" aria-hidden="true"></i> ${isMerma ? 'Observaciones' : 'Descripción del incidente'}</h3><p class="doc-description">${safe(doc.descripcion || 'Sin descripción.')}</p></section>
            ${evidenceHTML}
            ${resolutionHTML}
        </div>
        ${footerHTML}
    </div>`;
    overlay.addEventListener('click', event => { if (event.target === overlay) cerrarDocumentoModal(); });
    overlay.querySelectorAll('[data-doc-close]').forEach(button => button.addEventListener('click', cerrarDocumentoModal));
    overlay.querySelectorAll('[data-doc-zoom]').forEach(button => button.addEventListener('click', () => abrirZoomDocumento(button.dataset.docZoom, button.querySelector('img')?.alt)));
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
            await guardarAccionAsistencia(`/api/horarios/bandeja/${encodeURIComponent(doc.origen)}/${encodeURIComponent(doc.id_solicitud)}/resolver`, {
                accion: action, motivo: reason, revision: bandejaRevision,
            });
            if (typeof mostrarNotificacionHorarios === 'function') mostrarNotificacionHorarios(action === 'aprobar' ? 'Documento aprobado' : 'Documento rechazado', 'success');
            const activeFilter = document.querySelector('[data-request-filter].active')?.dataset.requestFilter || '';
            cerrarDocumentoModal();
            await cargarSolicitudes(activeFilter || undefined);
        } catch (error) {
            if (statusEl) statusEl.textContent = error.message;
            buttons.forEach(item => { item.disabled = false; });
            button.classList.remove('is-loading');
        }
    }));
    document.body.appendChild(overlay);
    solicitudDocEscape = event => { if (event.key === 'Escape') { if (document.querySelector('#docZoomOverlay')) cerrarZoomDocumento(); else cerrarDocumentoModal(); } };
    document.addEventListener('keydown', solicitudDocEscape);
}
async function abrirDocumentoSolicitud(source, id) {
    try {
        const data = await guardarAccionAsistencia(`/api/horarios/bandeja/${encodeURIComponent(source)}/${encodeURIComponent(id)}/ver`, {});
        if (!data.ok || !data.documento) throw new Error('No se pudo abrir el documento.');
        mostrarDocumentoSolicitud(data.documento);
        const activeFilter = document.querySelector('[data-request-filter].active')?.dataset.requestFilter || '';
        await cargarSolicitudes(activeFilter || undefined);
    } catch (error) {
        if (typeof mostrarNotificacionHorarios === 'function') mostrarNotificacionHorarios(error.message, 'error');
        await cargarSolicitudes();
    }
}

async function horariosJson(url, options = {}) {
    const headers = new Headers(options.headers || {});
    const token = document.querySelector('meta[name="csrf-token"]')?.content || window.CSRF_TOKEN;
    if (token) headers.set('X-CSRFToken', token);
    const response = await fetch(url, { credentials: 'same-origin', ...options, headers });
    if (response.redirected || !response.headers.get('content-type')?.includes('application/json')) {
        throw new Error('La sesión venció o el servidor no devolvió JSON. Recarga e inicia sesión nuevamente.');
    }
    const data = await response.json();
    if (!response.ok) throw new Error(data.message || data.error || 'No se pudo guardar.');
    return data;
}
async function guardarAccionAsistencia(url, payload) {
    return horariosJson(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload) });
}

async function registrarMarcaServidorDesdeInterfaz(trabajadorId, tipo) {
    const fecha = document.querySelector("#attendanceDate")?.value || formatearFechaISO(new Date());
    const miembro = asistenciaPlantillaServidor.trabajadores.find(w => String(w.trabajadorId) === String(trabajadorId));
    const trabajador = obtenerTrabajador(trabajadorId) || (miembro ? { ...miembro, id: miembro.trabajadorId } : null);
    if (!trabajador) return;
    const horario = obtenerHorarioReal(trabajadorId, fecha);
    const sedeId = Number(document.querySelector("#attendanceSedeFilter")?.value || horario?.sedeId || trabajador.sedeId);
    const turnoId = document.querySelector("#attendanceTurnoFilter")?.value || horario?.turnoId || trabajador.turnoId;
    const turnoKey = obtenerTurnoKeyAsistencia(turnoId);
    const bloqueada = asistenciaConfirmacionEstado.clave === `${fecha}|${sedeId}|${turnoKey}` && asistenciaConfirmacionEstado.bloqueada;
    if (bloqueada && !usuarioPuedeGestionarBloqueada()) {
        mostrarNotificacionHorarios("Asistencia confirmada y bloqueada. Solo RR. HH. o Admin General pueden modificarla.", "warning");
        return;
    }
    const resultado = await abrirMarcacionHorarios({ trabajador, fecha, tipo, sedeId, confirmarMotivo: bloqueada, guardar: valores => guardarAccionAsistencia("/api/asistencia/marcaciones", {
        trabajadorId: trabajador.id, id_sede: sedeId, id_sede_destino: sedeId, id_turno: turnoKey,
        es_apoyo: valores.apoyo, fecha, tipo, motivo: valores.motivo,
        marca_timestamp: fecha + "T" + valores.hora + ":00",
    }) });
    if (resultado) {
        asistenciaMarcasServidor = { clave: "", porClave: new Map() };
        mostrarNotificacionHorarios("Marcación manual registrada", "success");
        renderizarAsistencia();
    }
}

async function proponerCorreccionDesdeInterfaz(trabajadorId) {
    const fecha = document.querySelector("#attendanceDate")?.value || formatearFechaISO(new Date());
    const trabajador = obtenerTrabajador(trabajadorId);
    if (!trabajador) return;
    const sedeId = Number(document.querySelector("#attendanceSedeFilter")?.value || obtenerHorarioReal(trabajadorId, fecha)?.sedeId || trabajador.sedeId);
    const turnoId = document.querySelector("#attendanceTurnoFilter")?.value || obtenerHorarioReal(trabajadorId, fecha)?.turnoId || trabajador.turnoId;
    const turnoKey = obtenerTurnoKeyAsistencia(turnoId);
    const bloqueada = asistenciaConfirmacionEstado.clave === `${fecha}|${sedeId}|${turnoKey}` && asistenciaConfirmacionEstado.bloqueada;
    if (bloqueada && !usuarioPuedeGestionarBloqueada()) {
        mostrarNotificacionHorarios("Asistencia confirmada y bloqueada. Solo RR. HH. o Admin General pueden proponer o aplicar cambios.", "warning");
        return;
    }
    try {
        const response = await fetch("/api/asistencia/marcaciones?" + new URLSearchParams({ fecha, id_sede: sedeId }));
        const data = await response.json();
        if (!response.ok) throw new Error(data.message || "No se pudieron consultar las marcaciones");
        const ficha = (data.plantilla || []).find(item => String(item.trabajadorId) === String(trabajadorId));
        const marcaItem = (data.asistencia || []).find(item => {
            if (ficha?.id_ficha != null) return Number(item.id_ficha) === Number(ficha.id_ficha);
            if (trabajador.dni) return item.dni === trabajador.dni;
            return Number(item.id_ficha) === Number(trabajadorId);
        });
        const marcas = marcaItem?.tipos || [];
        if (!marcas.length) { mostrarNotificacionHorarios("No hay marcaciones registradas para este trabajador en la fecha y sede seleccionadas.", "warning"); return; }
        const resultado = await abrirMarcacionHorarios({ trabajador, fecha, sedeId, marcas, guardar: valores => {
            const marca = marcas.find(item => String(item.id_marcacion) === valores.marca);
            return guardarAccionAsistencia("/api/rrhh/correcciones", {
                id_marcacion: marca.id_marcacion, motivo: valores.motivo,
                valor_propuesto: { marca_timestamp: marca.timestamp.slice(0, 10) + "T" + valores.hora + ":00", tipo: marca.tipo },
            });
        } });
        if (resultado) mostrarNotificacionHorarios("Corrección propuesta para revisión", "success");
    } catch (error) { mostrarErrorHorarios(error.message); }
}

async function registrarAsistenciaDesdeInterfaz(trabajadorId, tipo) {
    const fecha = document.querySelector("#attendanceDate")?.value || formatearFechaISO(new Date());
    const trabajador = obtenerTrabajador(trabajadorId);
    const horario = obtenerHorarioReal(trabajadorId, fecha);
    if (!trabajador || !horario || horario.estado !== "trabaja") return;
    const turno = obtenerTurno(horario.turnoId);
    const actual = obtenerAsistencias().find(registro => Number(registro.trabajadorId) === Number(trabajadorId) && registro.fecha === fecha && Number(registro.turnoId) === Number(turno.id));
    const resultado = await abrirMarcacionHorarios({ trabajador, fecha, tipo, sedeId: horario.sedeId || trabajador.sedeId, guardar: async valores => {
        registrarAsistencia({ ...actual, trabajadorId: Number(trabajadorId), fecha, turnoId: turno.id, horaProgramadaEntrada: horario.horaInicio, horaProgramadaSalida: horario.horaFin, horaEntrada: tipo === "entrada" ? valores.hora : actual?.horaEntrada, horaSalida: tipo === "salida" ? valores.hora : actual?.horaSalida, motivo: valores.motivo });
        await confirmarGuardadoAgenda();
    } });
    if (resultado) renderizarAsistencia();
}

async function guardarCambioPermanente(event) {
    event.preventDefault();
    const trabajador = obtenerTrabajador(window.trabajadorCambioPermanente);
    if (!trabajador) return;
    const selects = document.querySelectorAll("#permanentChangeForm select");
    const fecha = document.querySelector("#permanentChangeForm input[type=date]")?.value;
    const nuevaSede = Number(selects[0]?.value);
    const nuevoTurno = Number(selects[1]?.value);
    const sedeAnterior = trabajador.sedeId;
    const turnoAnterior = trabajador.turnoId;
    if (!fecha) { mostrarErrorHorarios("Indica desde qué fecha aplica el cambio."); return; }
    const historial = obtenerColeccion("historial");
    const cambio = { id: generarId("historial"), fecha, tipo: "cambio_permanente", trabajadorId: trabajador.id, datoAnterior: { sedeId: sedeAnterior, turnoId: turnoAnterior }, datoNuevo: { sedeId: nuevaSede, turnoId: nuevoTurno || trabajador.turnoId }, usuario: "Administrador" };
    historial.push(cambio);
    actualizarColeccion("historial", historial);
    if (fecha <= formatearFechaISO(new Date())) editarTrabajador(trabajador.id, { sedeId: nuevaSede, turnoId: nuevoTurno || trabajador.turnoId });
    try { await confirmarGuardadoAgenda(); } catch(error) { mostrarErrorHorarios(error.message); return; }
    cerrarModal();
    renderizarTodo();
}

async function asignarEstadoAgenda(trabajadorId, fecha, estado) {
    const filtro = obtenerFiltroAgenda();
    const turnoFallback = filtro.turnoId || obtenerTrabajador(trabajadorId)?.turnoId || 0;
    if (estado === "apoyo") {
        const seleccion = await abrirDialogoHorarios({ titulo: "Asignar apoyo", texto: "Selecciona la sede de destino para este apoyo.", campos: [{ nombre: "sede", label: "Sede destino", tipo: "select", obligatorio: true, valor: String(filtro.sedeId), opciones: obtenerSedes().filter(s => s.estado === "activo").map(s => [String(s.id), s.nombre]) }] });
        const sedeId = Number(seleccion?.sede);
        if (!sedeId) return;
        registrarApoyo({ trabajadorId, fecha, sedeId, turnoId: turnoFallback, motivo: "Apoyo asignado desde agenda" });
    } else if (estado === "doblete") {
        registrarDoblete({ trabajadorId, fecha, sedeId: filtro.sedeId, turnoExtraId: turnoFallback, motivo: "Doblete asignado desde agenda" });
    } else {
        registrarEstadoDia({ trabajadorId, fecha, estado, sedeId: filtro.sedeId, turnoId: turnoFallback });
    }
    try { await confirmarGuardadoAgenda(); } catch(error) { mostrarErrorHorarios(error.message); return; }
    renderizarTodo();
    abrirModalDetalleDia(fecha);
}

let trabajadorEditandoId = null;
let trabajadorConfidencialBase = {};

function cargarOpcionesTrabajador(trabajador = null) {
    const sede = document.querySelector("#workerLocation");
    const turno = document.querySelector("#workerShift");
    const area = document.querySelector("#workerArea");
    const subarea = document.querySelector("#workerSubarea");
    const cargo = document.querySelector("#workerPosition");
    const otros = document.querySelector("#workerOtherPositions");
    const vinculo = document.querySelector("#workerPositionLink");
    if (!sede || !turno || !area || !subarea || !cargo) return;
    const activos = nombre => obtenerColeccion(nombre).filter(item => item.estado !== "inactivo");
    const cargar = (select, lista, etiqueta, valor = select.value) => {
        select.replaceChildren(new Option(etiqueta, ""));
        lista.forEach(item => select.add(new Option(formatearNombreCatalogo(item.nombre), String(item.id))));
        select.value = String(valor || "");
    };
    const otrosSeleccionados = new Set((trabajador?.otrosCargos || []).map(String));
    const renderOtros = () => {
        if (!otros) return;
        otros.querySelectorAll('input').forEach(input => input.checked ? otrosSeleccionados.add(input.value) : otrosSeleccionados.delete(input.value));
        otrosSeleccionados.delete(cargo.value);
        otros.replaceChildren();
        activos("cargos").filter(item => String(item.id) !== cargo.value).forEach(item => {
            const label = document.createElement("label"); label.className = "worker-cargo-chip";
            const input = document.createElement("input"); input.type = "checkbox"; input.value = String(item.id); input.checked = otrosSeleccionados.has(input.value);
            label.classList.toggle("active", input.checked);
            input.addEventListener("change", () => label.classList.toggle("active", input.checked));
            const texto = document.createElement("span"); texto.textContent = formatearNombreCatalogo(item.nombre);
            label.append(input, texto); otros.append(label);
        });
    };
    otros?.replaceChildren();
    const actualizarCargo = (preferido = "", automatico = true) => {
        const cargoActualId = String(preferido || cargo.value || "");
        const disponibles = obtenerColeccion("cargos").filter(item =>
            (item.estado !== "inactivo" || String(item.id) === cargoActualId)
            && String(item.areaId) === area.value
            && (!item.subareaId || String(item.subareaId) === subarea.value)
        );
        const vinculados = disponibles.filter(item => String(item.subareaId) === subarea.value);
        cargar(cargo, disponibles, "Seleccionar cargo", preferido);
        if (!cargo.value && automatico && vinculados.length === 1) cargo.value = String(vinculados[0].id);
        if (vinculo) vinculo.hidden = !cargo.value || !vinculados.some(item => String(item.id) === cargo.value);
        renderOtros();
    };
    const actualizarPuestos = (preferido = "", cargoPreferido = "") => {
        cargar(subarea, activos("subareas").filter(item => String(item.areaId) === area.value), "Seleccionar puesto", preferido);
        actualizarCargo(cargoPreferido);
    };
    const actualizarAreas = (areaPreferida = area.value) => {
        const turnoSeleccionado = obtenerTurnos().find(item => String(item.id) === turno.value);
        const asignaciones = obtenerColeccion("asignacionesCatalogo").filter(item => String(item.sedeId) === sede.value && (!turno.value || String(item.turnoId) === String(turnoSeleccionado?.id_global || turno.value)));
        const habilitadas = new Set(asignaciones.flatMap(item => item.areaIds || []).map(String));
        const areas = activos("areas").sort((a,b) => Number(habilitadas.has(String(b.id))) - Number(habilitadas.has(String(a.id))));
        cargar(area, areas, "Seleccionar área", areaPreferida);
        [...area.options].forEach(opcion => { if (habilitadas.has(opcion.value)) opcion.textContent += " · Habilitada"; });
        actualizarPuestos();
    };
    cargar(sede, obtenerSedes().filter(item => item.estado === "activo"), "Seleccionar sede", trabajador?.sedeId);
    cargar(turno, obtenerTurnos().filter(item => item.estado === "activo"), "Seleccionar turno", trabajador?.turnoId);
    if (!agendaEsAdminGeneral()) {
        sede.value = String(window.AGENDA_SCOPE?.sedeId || trabajador?.sedeId || "");
        if (!agendaPuedeGestionarTurnos()) {
            const turnoActual = String(trabajador?.turnoId || "");
            const turnosPermitidos = obtenerTurnos().filter(item => String(item.id) === String(window.AGENDA_SCOPE?.turnoId) || (turnoActual && String(item.id) === turnoActual));
            cargar(turno, turnosPermitidos.length ? turnosPermitidos : obtenerTurnos(), "Seleccionar turno", turnoActual || window.AGENDA_SCOPE?.turnoId);
        }
    }
    // Reasignar handlers evita acumular escuchas al reabrir el formulario.
    sede.onchange = () => actualizarAreas();
    turno.onchange = () => actualizarAreas();
    area.onchange = () => actualizarPuestos();
    subarea.onchange = () => actualizarCargo();
    cargo.onchange = () => { if (vinculo) vinculo.hidden = true; renderOtros(); };
    actualizarAreas(trabajador?.areaId || "");
    actualizarPuestos(trabajador?.subareaId || "", trabajador?.cargos?.[0] || "");
}

async function abrirEditarTrabajador(id) {
    if (!edicionGeneralTrabajadores) return;
    const trabajador = obtenerTrabajador(id);
    if (!trabajador) return;
    if (!agendaPuedeGestionarDatosSensibles() && !agendaPuedeGestionarDatosEsenciales()) {
        mostrarErrorHorarios("No tienes permiso para editar trabajadores.");
        return;
    }
    if (!agendaPuedeGestionarDatosSensibles() && String(trabajador.sedeId) !== String(window.AGENDA_SCOPE?.sedeId || "")) {
        mostrarErrorHorarios("Solo puedes editar trabajadores de tu sede.");
        return;
    }
    trabajadorEditandoId = Number(id);
    trabajadorConfidencialBase = {};
    cargarOpcionesTrabajador(trabajador);
    configurarTabsTrabajador();
    const valores = {
        workerName: trabajador.nombre, workerLastName: trabajador.apellido, workerDni: trabajador.dni,
        workerPhone: trabajador.telefono, workerBirthday: trabajador.fechaNacimiento, workerEntryDate: trabajador.fechaIngreso,
        workerAddress: trabajador.direccion, workerEmergency: trabajador.emergenciaNumero, workerDegree: trabajador.gradoProfesional,
        workerProfession: trabajador.profesion, workerInstitution: trabajador.institucionEstudios, workerArea: trabajador.areaId, workerLocation: trabajador.sedeId,
        workerWeeklyHours: trabajador.jornadaSemanalHoras, workerShift: trabajador.turnoId, workerSubarea: trabajador.subareaId, workerStatus: trabajador.estado,
        workerBank: trabajador.banco, workerAccountNumber: trabajador.numeroCuenta, workerCci: trabajador.cci,
        workerContractType: trabajador.tipoContrato, workerPension: trabajador.pension, workerSalary: trabajador.sueldo, workerCts: trabajador.cts,
        workerPersonalEmail: trabajador.correoPersonal, workerEmergencyName: trabajador.emergenciaNombre,
        workerEmergencyRelationship: trabajador.emergenciaParentesco, workerCivilStatus: trabajador.estadoCivil,
        workerFamilyLoad: trabajador.cargaFamiliar, workerUniformSize: trabajador.tallaUniforme
    };
    Object.entries(valores).forEach(([idCampo, valor]) => { const campo = document.querySelector(`#${idCampo}`); if (campo) campo.value = valor ?? ""; });
    const descanso = document.querySelector("#workerRestDay");
    if (descanso) descanso.value = NOMBRES_DIAS[trabajador.diaDescanso];
    const cargos = document.querySelector("#workerPosition");
    if (cargos) cargos.value = String(trabajador.cargos?.[0] || "");
    document.querySelectorAll("#workerOtherPositions input[type=checkbox]").forEach(input => {
        input.checked = (trabajador.otrosCargos || []).includes(Number(input.value));
        input.closest(".worker-cargo-chip")?.classList.toggle("active", input.checked);
    });
    document.querySelector("#workerModalTitle").textContent = "Editar trabajador";
    const notice = document.querySelector("#workerEditNotice");
    if (agendaPuedeGestionarDatosSensibles()) {
        try {
            const privado = await horariosJson(`/api/horarios/trabajadores/${id}/confidenciales`);
            trabajadorConfidencialBase = { ...(privado.datos || {}) };
            Object.entries({ workerBank: privado.datos?.banco, workerAccountNumber: privado.datos?.numeroCuenta, workerCci: privado.datos?.cci, workerPension: privado.datos?.pension, workerSalary: privado.datos?.sueldo, workerCts: privado.datos?.cts })
                .forEach(([idCampo, valor]) => { const campo = document.querySelector(`#${idCampo}`); if (campo) campo.value = valor ?? ""; });
            notice?.classList.remove("active");
        } catch (error) {
            trabajadorConfidencialBase = {};
            mostrarNotificacionHorarios("No se pudieron cargar los datos confidenciales: " + (error.message || "intenta nuevamente."), "warning");
        }
    } else {
        notice?.classList.toggle("active", agendaEsAdminSala());
    }
    abrirModal("workerModal");
}

async function guardarConfidencialesTrabajador(workerId, datos) {
    if (!agendaPuedeGestionarDatosSensibles() || !workerId) return null;
    const cambios = {};
    ["banco", "numeroCuenta", "cci", "pension", "sueldo", "cts"].forEach(campo => {
        const nuevo = String(datos[campo] ?? "").trim();
        const previo = String(trabajadorConfidencialBase?.[campo] ?? "").trim();
        if (nuevo !== previo) cambios[campo] = nuevo;
    });
    if (!Object.keys(cambios).length) return null;
    const respuesta = await horariosJson(`/api/horarios/trabajadores/${workerId}/confidenciales`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ revision: agendaRevision, ...cambios })
    });
    if (respuesta?.revision) agendaRevision = respuesta.revision;
    return respuesta;
}

async function guardarTrabajadorFormulario(event) {
    event.preventDefault();
    const cargoId = Number(document.querySelector("#workerPosition")?.value);
    const cargoIds = obtenerColeccion("cargos").filter(cargo => Number(cargo.id) === cargoId).map(cargo => Number(cargo.id));
    const otrosCargos = Array.from(document.querySelectorAll("#workerOtherPositions input:checked")).map(input => Number(input.value)).filter(id => !cargoIds.includes(id));
    const areaId = Number(document.querySelector("#workerArea")?.value || 0);
    const subareaId = Number(document.querySelector("#workerSubarea")?.value || 0);
    const datos = {
        jornadaSemanalHoras: Number(document.querySelector("#workerWeeklyHours")?.value) || null,
        nombre: document.querySelector("#workerName")?.value.trim(), apellido: document.querySelector("#workerLastName")?.value.trim(), dni: document.querySelector("#workerDni")?.value.trim(),
        telefono: document.querySelector("#workerPhone")?.value.trim(), fechaNacimiento: document.querySelector("#workerBirthday")?.value, fechaIngreso: document.querySelector("#workerEntryDate")?.value,
        direccion: document.querySelector("#workerAddress")?.value.trim(), emergenciaNumero: document.querySelector("#workerEmergency")?.value.trim(), gradoProfesional: document.querySelector("#workerDegree")?.value,
        profesion: document.querySelector("#workerProfession")?.value.trim(), institucionEstudios: document.querySelector("#workerInstitution")?.value.trim(), areaId, subareaId, cargos: cargoIds, otrosCargos, sedeId: Number(document.querySelector("#workerLocation")?.value), turnoId: Number(document.querySelector("#workerShift")?.value),
        diaDescanso: ["Domingo", "Lunes", "Martes", "Miércoles", "Jueves", "Viernes", "Sábado"].indexOf(document.querySelector("#workerRestDay")?.value), estado: document.querySelector("#workerStatus")?.value || "activo",
        banco: document.querySelector("#workerBank")?.value || "",
        numeroCuenta: document.querySelector("#workerAccountNumber")?.value.trim() || "",
        cci: document.querySelector("#workerCci")?.value.trim() || "",
        tipoContrato: document.querySelector("#workerContractType")?.value.trim() || "",
        pension: document.querySelector("#workerPension")?.value || "",
        sueldo: document.querySelector("#workerSalary")?.value || "",
        cts: document.querySelector("#workerCts")?.value || "",
        correoPersonal: document.querySelector("#workerPersonalEmail")?.value.trim() || "",
        emergenciaNombre: document.querySelector("#workerEmergencyName")?.value.trim() || "",
        emergenciaParentesco: document.querySelector("#workerEmergencyRelationship")?.value.trim() || "",
        estadoCivil: document.querySelector("#workerCivilStatus")?.value || "",
        cargaFamiliar: document.querySelector("#workerFamilyLoad")?.value || "",
        tallaUniforme: document.querySelector("#workerUniformSize")?.value.trim() || ""
    };
    if (agendaEsAdminSala()) {
        const scope = window.AGENDA_SCOPE || {};
        datos.sedeId = Number(scope.sedeId) || datos.sedeId;
        Object.assign(datos, { banco: "", numeroCuenta: "", cci: "", tipoContrato: "", pension: "", sueldo: "", cts: "", direccion: "", correoPersonal: "", emergenciaNombre: "", emergenciaParentesco: "", emergenciaNumero: "", estadoCivil: "", cargaFamiliar: "", tallaUniforme: "", gradoProfesional: "", profesion: "", institucionEstudios: "" });
    }
    if (!datos.nombre || !datos.apellido || !datos.dni || !datos.sedeId || !datos.turnoId || (agendaEsAdminGeneral() && !datos.cargos.length)) {
        mostrarErrorHorarios("Completa nombre, apellido, DNI, sede, turno y un cargo válido.");
        return;
    }
    if (trabajadorEditandoId && !agendaPuedeGestionarDatosSensibles()) {
        const actual = obtenerColeccion("trabajadores").find(item => Number(item.id) === Number(trabajadorEditandoId));
        if (actual) {
            Object.assign(datos, {
                ...actual,
                nombre: datos.nombre, apellido: datos.apellido, dni: datos.dni, telefono: datos.telefono,
                fechaNacimiento: datos.fechaNacimiento, fechaIngreso: datos.fechaIngreso, sedeId: actual.sedeId,
                turnoId: datos.turnoId, areaId: datos.areaId, subareaId: datos.subareaId, cargos: datos.cargos,
                otrosCargos: datos.otrosCargos, diaDescanso: datos.diaDescanso, estado: datos.estado,
                jornadaSemanalHoras: datos.jornadaSemanalHoras
            });
        }
    }
    let workerId = trabajadorEditandoId;
    if (trabajadorEditandoId) editarTrabajador(trabajadorEditandoId, datos);
    else { const creado = agregarTrabajador(datos); workerId = creado?.id ?? null; }
    try { await confirmarGuardadoAgenda(); } catch(error) { mostrarErrorHorarios(error.message); return; }
    if (agendaPuedeGestionarDatosSensibles()) {
        try { await guardarConfidencialesTrabajador(workerId, datos); }
        catch (error) { mostrarErrorHorarios(error.message || "No se pudieron guardar los datos confidenciales."); }
    }
    trabajadorEditandoId = null;
    trabajadorConfidencialBase = {};
    event.target.reset();
    document.querySelector("#workerModalTitle").textContent = "Nuevo trabajador";
    cerrarModal();
    renderizarTodo();
}

function mostrarMoldeTrabajadores() {
    let modal = document.querySelector("#workerTemplateModal");
    if (!modal) {
        modal = document.createElement("div");
        modal.id = "workerTemplateModal";
        modal.className = "modal-overlay";
        document.body.appendChild(modal);
    }
    const areas = obtenerColeccion("areas").map(item => item.nombre).join(", ");
    const cargos = obtenerColeccion("cargos").map(item => item.nombre).join(", ");
    const sedes = obtenerSedes().map(item => `${item.id}: ${escaparHTML(item.nombre)}`).join(" | ");
    const turnos = obtenerTurnos().map(item => `${item.id}: ${escaparHTML(item.nombre)}`).join(" | ");
    modal.innerHTML = `<div class="modal worker-template-modal"><div class="modal-header"><div><h2>Molde de trabajadores</h2><p>Usa estos nombres y valores para importar o registrar sin errores.</p></div><button type="button" class="modal-close" data-template-close>×</button></div><div class="modal-body"><p><strong>Columnas (Datos esenciales):</strong> Nombre, Apellido, DNI, Celular, Cumpleaños, Fecha ingreso, Sede actual, Turno habitual, Día descanso, Área, Puesto/Subárea, Cargo principal, Estado, Jornada semanal, Otros cargos.</p><dl><dt>Sedes</dt><dd>${escaparHTML(sedes || "Sin sedes")}</dd><dt>Turnos</dt><dd>${escaparHTML(turnos || "Sin turnos")}</dd><dt>Áreas</dt><dd>${escaparHTML(areas || "Sin áreas")}</dd><dt>Cargos</dt><dd>${escaparHTML(cargos || "Sin cargos")}</dd><dt>Otros cargos</dt><dd>Selecciona uno o más cargos existentes con checkbox.</dd></dl></div></div>`;
    modal.classList.add("active");
    modal.querySelector("[data-template-close]").addEventListener("click", () => modal.classList.remove("active"));
}

function exportarDatosConfidencialesExcel() {
    fetch("/api/horarios/exportar-confidenciales", { credentials: "same-origin" }).then(async response => {
        if (!response.ok) {
            const data = await response.json().catch(() => ({}));
            throw new Error(data.message || "No se pudo exportar el Excel confidencial.");
        }
        return response.blob();
    }).then(blob => {
        const enlace = document.createElement("a");
        enlace.href = URL.createObjectURL(blob);
        enlace.download = `datos-confidenciales-${new Date().toISOString().slice(0, 10)}.xlsx`;
        enlace.click();
        URL.revokeObjectURL(enlace.href);
    }).catch(error => mostrarErrorHorarios(error.message || "No se pudo exportar el Excel confidencial."));
}

async function abrirDatosConfidencialesTrabajadores() {
    return abrirDialogoHorarios({
        titulo: "Datos confidenciales",
        texto: "Acceso exclusivo de Administración General y RR. HH. Incluye todas las columnas de la pestaña Datos confidenciales: pago y planilla, contacto de emergencia, familia y formación. El Excel de datos esenciales no incluye ni sobrescribe estos datos.",
        campos: [{ nombre: "accion", label: "Acción", tipo: "select", valor: "exportar", obligatorio: true,
            opciones: [["exportar", "Exportar Excel confidencial"], ["importar", "Importar Excel confidencial"]] }],
        guardar: async values => {
            if (values.accion === "importar") document.querySelector("#confidentialImportFile")?.click();
            else exportarDatosConfidencialesExcel();
        }
    });
}

async function enviarImportacionHorariosExcel(url, form, mensajePorDefecto) {
    const response = await fetch(url, {
        method: "POST",
        credentials: "same-origin",
        headers: { "X-Requested-With": "XMLHttpRequest" },
        body: form
    });
    const tipo = response.headers.get("content-type") || "";
    if (!tipo.includes("application/json")) {
        if (response.redirected || [401, 403, 419].includes(response.status)) {
            throw new Error("Tu sesión o el token de seguridad expiró. Recarga la página e inténtalo nuevamente.");
        }
        throw new Error(mensajePorDefecto);
    }
    const resultado = await response.json().catch(() => ({}));
    if (!response.ok || !resultado.ok) {
        throw new Error(resultado.message || resultado.error || mensajePorDefecto);
    }
    return resultado;
}

function importarDatosConfidencialesExcel(event) {
    const archivo = event.target.files?.[0];
    if (!archivo) return;
    const form = new FormData();
    form.append("archivo", archivo);
    form.append("revision", agendaRevision);
    form.append("csrf_token", document.querySelector('meta[name="csrf-token"]')?.content || window.CSRF_TOKEN || "");
    event.target.value = "";
    enviarImportacionHorariosExcel("/api/horarios/importar-confidenciales", form, "No se pudo importar el Excel confidencial.")
        .then(async resultado => {
            if (resultado.revision) agendaRevision = resultado.revision;
            if (typeof abrirResumenImportacionHorarios === "function") await abrirResumenImportacionHorarios(resultado);
            else mostrarNotificacionHorarios(`Datos confidenciales: ${resultado.actualizados || 0} actualizados, ${(resultado.errores || []).length} errores.`);
        })
        .catch(error => mostrarErrorHorarios(error.message));
}

function exportarTrabajadoresExcel() {
    fetch("/api/horarios/exportar-trabajadores", { credentials: "same-origin" }).then(response => {
        if (!response.ok) throw new Error("No se pudo generar el Excel.");
        return response.blob();
    }).then(blob => {
        const enlace = document.createElement("a");
        enlace.href = URL.createObjectURL(blob);
        enlace.download = `trabajadores-${new Date().toISOString().slice(0, 10)}.xlsx`;
        enlace.click();
        URL.revokeObjectURL(enlace.href);
    }).catch(() => mostrarErrorHorarios("Primero sincroniza la Agenda con el servidor e inténtalo nuevamente."));
    return;
    /* Fallback local para instalaciones sin persistencia habilitada. */
    const filas = obtenerTrabajadores().map(worker => [worker.nombre, worker.apellido, worker.dni, worker.telefono, worker.fechaNacimiento, worker.fechaIngreso, obtenerSede(worker.sedeId)?.nombre || "", obtenerTurno(worker.turnoId)?.nombre || "", NOMBRES_DIAS[worker.diaDescanso] || "", obtenerColeccion("areas").find(area => Number(area.id) === Number(worker.areaId))?.nombre || "", obtenerColeccion("subareas").find(subarea => Number(subarea.id) === Number(worker.subareaId))?.nombre || "", obtenerNombresCargos(worker), worker.estado || "activo", worker.jornadaSemanalHoras ?? "", (worker.otrosCargos || []).map(id => obtenerColeccion("cargos").find(cargo => Number(cargo.id) === Number(id))?.nombre || "").filter(Boolean).join(";")]);
    exportarCSV("trabajadores", ["Nombre", "Apellido", "DNI", "Celular", "Cumpleaños", "Fecha ingreso", "Sede actual", "Turno habitual", "Día descanso", "Área", "Puesto/Subárea", "Cargo principal", "Estado", "Jornada semanal", "Otros cargos"], filas);
}

function mostrarNotificacionHorarios(message, type = 'success') {
    let container = document.querySelector("#toastContainer");
    if (!container) {
        container = document.createElement("div");
        container.id = "toastContainer";
        container.className = "toast-container";
        document.body.appendChild(container);
    }
    const toast = document.createElement("div");
    toast.className = `toast ${type === 'error' ? 'error' : type === 'warning' ? 'warning' : 'success'}`;
    toast.setAttribute("role", type === 'error' ? "alert" : "status");
    const titulo = type === 'error' ? 'No se pudo completar' : type === 'warning' ? 'Revisa la información' : 'Cambios guardados';
    toast.innerHTML = `<i class="fa-solid ${type === 'error' ? 'fa-circle-exclamation' : 'fa-circle-check'}" aria-hidden="true"></i><div><strong>${titulo}</strong><p>${escaparHTML(message)}</p></div>`;
    container.appendChild(toast);
    setTimeout(() => toast.remove(), type === 'error' ? 6500 : 4000);
}

async function abrirModalRolCargoUnificado(id = null) {
    if (typeof window.abrirModalRolCargo !== "function") {
        mostrarNotificacionHorarios("No se pudo abrir el formulario de Rol / Cargo.", "error");
        return;
    }
    const cargoExistente = id ? obtenerColeccion("cargos").find(item => Number(item.id) === Number(id) || Number(item.roleId) === Number(id)) : null;
    await window.abrirModalRolCargo({
        roleId: cargoExistente?.roleId ?? id ?? null,
        onError: msg => mostrarNotificacionHorarios(msg, "error"),
        onSaved: async () => {
            await cargarCatalogosHorarios();
            await sincronizarAgendaConServidor();
            cargarOpcionesTrabajador();
            renderizarTodo();
            mostrarNotificacionHorarios("Rol / Cargo sincronizado con Gestión de Usuarios.", "success");
        },
    });
}

async function cambiarEstadoRolCargoUnificado(id, nextActivo) {
    const cargo = obtenerColeccion("cargos").find(item => Number(item.id) === Number(id) || Number(item.roleId) === Number(id));
    if (!cargo) return;
    if (cargo.esSistema && !nextActivo) {
        mostrarNotificacionHorarios("Administrador General no puede desactivarse.", "warning");
        return;
    }
    const accion = nextActivo ? "activar" : "desactivar";
    if (!await confirmarAccionHorarios(`¿Deseas ${accion} el Rol / Cargo "${formatearNombreCatalogo(cargo.nombre)}"? No se borrarán historiales ni usuarios.`)) return;
    try {
        await window.Punto29RoleCargoModal.cambiarEstado(cargo.roleId ?? cargo.id, nextActivo);
        await cargarCatalogosHorarios();
        await sincronizarAgendaConServidor();
        cargarOpcionesTrabajador();
        renderizarTodo();
        mostrarNotificacionHorarios(nextActivo ? "Rol / Cargo activado." : "Rol / Cargo desactivado.", "success");
    } catch (error) {
        mostrarNotificacionHorarios(error.message, "error");
    }
}

function abrirFormularioGestion(tipo, id = null) {
    if (tipo === "cargo") {
        abrirModalRolCargoUnificado(id);
        return;
    }
    if (tipo === "turno") {
        abrirModalTurnoHorario(id);
        return;
    }
    const existente = id ? (tipo === "sede" ? obtenerSede(id) : tipo === "turno" ? obtenerTurno(id) : obtenerColeccion(tipo === "subarea" ? "subareas" : "areas").find(item => Number(item.id) === Number(id))) : null;
    const etiquetas = { sede: "sede", turno: "turno", cargo: "cargo", area: "área", subarea: "subárea (puesto)" };
    let modal = document.querySelector("#managementFormModal");
    if (!modal) { modal = document.createElement("div"); modal.id = "managementFormModal"; modal.className = "modal-overlay"; document.body.appendChild(modal); }
    const areaOptions = obtenerColeccion("areas").map(area => `<option value="${area.id}" ${existente?.areaId === area.id ? "selected" : ""}>${escaparHTML(area.nombre)}</option>`).join("");
    const subareaOptions = obtenerColeccion("subareas").map(subarea => `<option value="${subarea.id}" ${existente?.subareaId === subarea.id ? "selected" : ""}>${escaparHTML(subarea.nombre)}</option>`).join("");
    const subareaAreaOptions = obtenerColeccion("areas").map(area => `<option value="${area.id}" ${existente?.areaId === area.id ? "selected" : ""}>${escaparHTML(area.nombre)}</option>`).join("");
    const contenido = tipo === "sede" ? `<label>Nombre<input name="nombre" required value="${escaparHTML(existente?.nombre || "")}"></label><label>Dirección<input name="direccion" value="${escaparHTML(existente?.direccion || "")}"></label><label>Mesas<input name="mesas" type="number" min="0" value="${escaparHTML(existente?.mesas || 0)}"></label>` : tipo === "turno" ? `<label>Nombre<input name="nombre" required value="${escaparHTML(existente?.nombre || "")}"></label><label>Hora de entrada<input name="horaInicio" type="time" required value="${escaparHTML(existente?.horaInicio || "")}"></label><label>Hora de salida<input name="horaFin" type="time" required value="${escaparHTML(existente?.horaFin || "")}"></label><label>Tolerancia (minutos)<input name="toleranciaMinutos" type="number" min="0" value="${escaparHTML(existente?.toleranciaMinutos || 10)}"></label>` : `<label>Nombre<input name="nombre" required value="${escaparHTML(existente?.nombre || "")}"></label>${tipo === "cargo" ? `<label>Área<select name="areaId" required><option value="">Seleccionar área</option>${areaOptions}</select></label><label>Subárea<select name="subareaId" required><option value="">Seleccionar subárea</option>${subareaOptions}</select></label>` : tipo === "subarea" ? `<label>Área<select name="areaId" required><option value="">Seleccionar área</option>${subareaAreaOptions}</select></label><label>Tipo de uso<select name="tipoSubarea"><option value="puesto" ${(existente?.tipoSubarea || "puesto") === "puesto" ? "selected" : ""}>Puesto / Cargo (Personal y Horarios)</option><option value="ambos" ${existente?.tipoSubarea === "ambos" ? "selected" : ""}>Ambos (Inventario y Personal)</option><option value="fisica" ${existente?.tipoSubarea === "fisica" ? "selected" : ""}>Ubicación física (solo Inventario)</option></select></label><label>Estado<select name="estado"><option value="activo" ${existente?.estado !== "inactivo" ? "selected" : ""}>Activa</option><option value="inactivo" ${existente?.estado === "inactivo" ? "selected" : ""}>Inactiva</option></select></label>` : tipo === "area" ? `<label>Estado<select name="estado"><option value="activo" ${existente?.estado !== "inactivo" ? "selected" : ""}>Activa</option><option value="inactivo" ${existente?.estado === "inactivo" ? "selected" : ""}>Inactiva</option></select></label>` : ""}`;
    modal.innerHTML = `<div class="modal"><div class="modal-header"><div><h2>${existente ? "Editar" : "Nuevo"} ${etiquetas[tipo]}</h2><p>Los cambios se sincronizan con el servidor.</p></div><button type="button" class="modal-close" data-management-close><i class="fa-solid fa-xmark"></i></button></div><form class="management-form"><div class="modal-body">${contenido}</div><div class="modal-footer"><button type="button" class="btn btn-secondary" data-management-close>Cancelar</button><button type="submit" class="btn btn-primary">Guardar</button></div></form></div>`;
    modal.classList.add("active");
    modal.querySelectorAll("[data-management-close]").forEach(button => button.addEventListener("click", () => modal.classList.remove("active")));
    modal.querySelector("form").addEventListener("submit", async event => {
        event.preventDefault();
        const datos = Object.fromEntries(new FormData(event.target));
        if (tipo === "sede") existente ? editarSede(id, { ...datos, mesas: Number(datos.mesas || 0) }) : agregarSede(datos.nombre, datos.direccion, { mesas: datos.mesas });
        if (tipo === "turno") existente ? editarTurno(id, { ...datos, toleranciaMinutos: Number(datos.toleranciaMinutos || 0) }) : agregarTurno(datos);
        if (tipo === "cargo") guardarCatalogo("cargos", existente, id, { nombre: datos.nombre, areaId: Number(datos.areaId) || null, subareaId: Number(datos.subareaId) || null, roleId: existente?.roleId, estado: existente?.estado || "activo" });
        if (tipo === "area") guardarCatalogo("areas", existente, id, { nombre: datos.nombre, estado: datos.estado || "activo" });
        if (tipo === "subarea") guardarCatalogo("subareas", existente, id, { nombre: datos.nombre, areaId: Number(datos.areaId) || null, tipoSubarea: datos.tipoSubarea || "puesto", estado: datos.estado || "activo" });
        try { await confirmarGuardadoAgenda(); } catch(error) { mostrarNotificacionHorarios(error.message, 'error'); return; }
        mostrarNotificacionHorarios(tipo === "subarea" ? "Puesto actualizado correctamente." : tipo === "area" ? "Área actualizada correctamente." : "Cambios guardados correctamente.", 'success');
        const savedPanel = tipo === "subarea" ? document.querySelector("#subareasManagementPanel") : tipo === "area" ? document.querySelector("#areasManagementPanel") : null;
        if (savedPanel) {
            savedPanel.classList.remove("catalog-save-pulse");
            void savedPanel.offsetWidth;
            savedPanel.classList.add("catalog-save-pulse");
        }
        modal.classList.remove("active"); cargarOpcionesTrabajador(); renderizarTodo();
    });
}


function guardarCatalogo(nombre, existente, id, cambios) {
    const lista = obtenerColeccion(nombre);
    if (existente) lista[lista.findIndex(item => Number(item.id) === Number(id))] = { ...existente, ...cambios };
    else lista.push({ id: generarId(nombre), ...cambios });
    actualizarColeccion(nombre, lista);
}

async function eliminarCatalogo(nombre, id) {
    if (!agendaEsAdminGeneral() || !await confirmarAccionHorarios("¿Eliminar este registro del catálogo? Revisa la selección antes de guardar.")) return;
    actualizarColeccion(nombre, obtenerColeccion(nombre).filter(item => Number(item.id) !== Number(id)));
    renderizarTodo();
}

// La plantilla puede seguir en la caché de Flask mientras app.js ya es nuevo.
// Resolver los recursos desde el botón evita depender del reinicio del servidor.
let recursosAsignacionesPendientes = null;
async function abrirConfiguracionAsignaciones(button) {
    if (button.disabled) return;
    button.disabled = true;
    try {
        if (!recursosAsignacionesPendientes) {
            recursosAsignacionesPendientes = (async () => {
                const load = (tag, attribute, path) => new Promise((resolve, reject) => {
                    const element = document.createElement(tag);
                    if (tag === 'link') element.rel = 'stylesheet';
                    element[attribute] = path;
                    const timeout = setTimeout(() => fail(), 15000);
                    const fail = () => {
                        clearTimeout(timeout); element.remove();
                        reject(new Error('No se pudo cargar la configuración. Recarga con Ctrl + F5 e inténtalo nuevamente.'));
                    };
                    element.onload = () => { clearTimeout(timeout); resolve(); };
                    element.onerror = fail;
                    document.head.append(element);
                });
                await Promise.all([
                    load('link', 'href', '/static/css/horarios-asignaciones.css?v=20261229-sync-v1'),
                    typeof abrirAsignacionesHorarios === 'function' && window.P29AssignmentVersion === '20261229-sync-v1' ? Promise.resolve() :
                        load('script', 'src', '/static/js/horarios-asignaciones.js?v=20261229-sync-v1')
                ]);
            })();
        }
        await recursosAsignacionesPendientes;
        await abrirAsignacionesHorarios();
    } catch (error) {
        recursosAsignacionesPendientes = null;
        mostrarNotificacionHorarios(error.message || 'No se pudo abrir la configuración.', 'error');
    } finally { button.disabled = false; }
}

function renderizarCatalogoCargosAreas() {
    const tabla = document.querySelector("#section-cargos tbody");
    if (!tabla) return;
    const section = document.querySelector("#section-cargos");
    let grid = document.querySelector("#catalogConfigGrid");
    if (!grid) {
        grid = document.createElement("div");
        grid.id = "catalogConfigGrid";
        grid.className = "catalog-config-grid";
        const existingTableCard = section?.querySelector(":scope > .table-card");
        section?.appendChild(grid);
        if (existingTableCard) grid.appendChild(existingTableCard);
    }
    const puedeGestionarRoles = agendaEsAdminGeneral() || (window.AGENDA_SCOPE?.role === "rrhh");
    const addPosBtn = document.querySelector("#btnAddPosition");
    if (addPosBtn) addPosBtn.classList.toggle("is-hidden", !puedeGestionarRoles);
    tabla.innerHTML = obtenerColeccion("cargos").map(cargo => {
        const workersCount = obtenerTrabajadores().filter(trabajador => (trabajador.cargos || []).includes(Number(cargo.id))).length;
        const areaNombre = formatearNombreCatalogo(obtenerColeccion("areas").find(area => Number(area.id) === Number(cargo.areaId))?.nombre);
        const activo = cargo.estado !== "inactivo";
        const desc = cargo.descripcion ? `<small style="display:block;color:#666666;font-weight:400;">${escaparHTML(cargo.descripcion)}</small>` : "";
        const acciones = puedeGestionarRoles
            ? `<button class="table-action" type="button" data-edit-cargo="${cargo.id}" title="Editar Rol / Cargo" aria-label="Editar Rol / Cargo"><i class="fa-solid fa-pen"></i></button>${cargo.esSistema ? "" : `<button class="table-action ${activo ? "danger" : ""}" type="button" data-toggle-cargo="${cargo.id}" data-next-active="${activo ? "0" : "1"}" title="${activo ? "Desactivar Rol / Cargo" : "Activar Rol / Cargo"}" aria-label="${activo ? "Desactivar" : "Activar"} Rol / Cargo"><i class="fa-solid ${activo ? "fa-ban" : "fa-circle-check"}"></i></button>`}`
            : "";
        return `<tr><td><strong>${escaparHTML(formatearNombreCatalogo(cargo.nombre))}</strong>${desc}</td><td>${escaparHTML(areaNombre)}</td><td>${workersCount}</td><td><span class="status-badge ${activo ? "active" : "inactive"}">${activo ? "Activo" : "Inactivo"}</span></td><td>${acciones}</td></tr>`;
    }).join("");
    tabla.querySelectorAll("[data-edit-cargo]").forEach(button => button.addEventListener("click", () => abrirModalRolCargoUnificado(button.dataset.editCargo)));
    tabla.querySelectorAll("[data-toggle-cargo]").forEach(button => button.addEventListener("click", () => cambiarEstadoRolCargoUnificado(button.dataset.toggleCargo, button.dataset.nextActive === "1")));
    let areasPanel = document.querySelector("#areasManagementPanel");
    if (!areasPanel) { areasPanel = document.createElement("div"); areasPanel.id = "areasManagementPanel"; areasPanel.className = "table-card catalog-areas-panel"; grid?.appendChild(areasPanel); }
    areasPanel.innerHTML = `<div class="card-header"><div><h3><i class="fa-solid fa-layer-group"></i>Áreas operativas</h3><span>${agendaEsAdminGeneral() ? "Crear, editar y eliminar áreas" : "Consulta de áreas configuradas"}</span></div>${agendaEsAdminGeneral() ? `<button class="btn btn-secondary btn-small" type="button" id="btnAddArea"><i class="fa-solid fa-plus"></i> Agregar</button>` : ""}</div><div class="catalog-area-list">${obtenerColeccion("areas").map(area => `<div><span>${escaparHTML(formatearNombreCatalogo(area.nombre))}</span><span class="status-badge ${area.estado === "activo" ? "active" : "inactive"}"><i class="fa-solid ${area.estado === "activo" ? "fa-circle-check" : "fa-circle-minus"}"></i>${area.estado === "activo" ? "Activo" : "Inactivo"}</span>${agendaEsAdminGeneral() ? `<button class="table-action" type="button" data-edit-area="${area.id}" title="Editar área" aria-label="Editar área"><i class="fa-solid fa-pen"></i></button><button class="table-action danger" type="button" data-delete-area="${area.id}" title="Eliminar área" aria-label="Eliminar área"><i class="fa-solid fa-trash"></i></button>` : ""}</div>`).join("")}</div>`;
    areasPanel.querySelector("#btnAddArea")?.addEventListener("click", () => abrirFormularioGestion("area"));
    areasPanel.querySelectorAll("[data-edit-area]").forEach(button => button.addEventListener("click", () => abrirFormularioGestion("area", button.dataset.editArea)));
    areasPanel.querySelectorAll("[data-delete-area]").forEach(button => button.addEventListener("click", () => eliminarCatalogo("areas", button.dataset.deleteArea)));
    let subareasPanel = document.querySelector("#subareasManagementPanel");
    if (!subareasPanel) { subareasPanel = document.createElement("div"); subareasPanel.id = "subareasManagementPanel"; subareasPanel.className = "table-card catalog-subareas-panel"; grid?.appendChild(subareasPanel); }
    const subareasPuestos = obtenerColeccion("subareas").filter(subarea => (subarea.tipoSubarea || "ambos") !== "fisica");
    const etiquetaTipoSubarea = tipo => tipo === "fisica" ? "Física" : (tipo === "puesto" ? "Puesto" : "Ambos");
    subareasPanel.innerHTML = `<div class="card-header"><div><h3><i class="fa-solid fa-sitemap"></i>Puestos / Subáreas</h3><span>Solo tipo Puesto / Ambos (las físicas se administran en Inventario y Permisos)</span></div>${agendaEsAdminGeneral() ? `<button class="btn btn-secondary btn-small" type="button" id="btnAddSubarea"><i class="fa-solid fa-plus"></i> Agregar</button>` : ""}</div><div class="catalog-area-list">${subareasPuestos.map(subarea => { const tipoSub = subarea.tipoSubarea || "ambos"; return `<div><span><strong>${escaparHTML(formatearNombreCatalogo(subarea.nombre))}</strong><small>${escaparHTML(formatearNombreCatalogo(obtenerColeccion("areas").find(area => Number(area.id) === Number(subarea.areaId))?.nombre))}</small><span class="subarea-type-chip is-${escaparHTML(tipoSub)}">${etiquetaTipoSubarea(tipoSub)}</span></span><span class="status-badge ${subarea.estado === "activo" ? "active" : "inactive"}"><i class="fa-solid ${subarea.estado === "activo" ? "fa-circle-check" : "fa-circle-minus"}"></i>${subarea.estado === "activo" ? "Activa" : "Inactiva"}</span>${agendaEsAdminGeneral() ? `<button class="table-action" type="button" data-edit-subarea="${subarea.id}" title="Editar puesto" aria-label="Editar puesto"><i class="fa-solid fa-pen"></i></button>` : ""}</div>`; }).join("")}</div>`;
    subareasPanel.querySelector("#btnAddSubarea")?.addEventListener("click", () => abrirFormularioGestion("subarea"));
    subareasPanel.querySelectorAll("[data-edit-subarea]").forEach(button => button.addEventListener("click", () => abrirFormularioGestion("subarea", button.dataset.editSubarea)));
    let assignmentsPanel = document.querySelector("#assignmentCatalogPanel");
    if (!assignmentsPanel) { assignmentsPanel = document.createElement("div"); assignmentsPanel.id = "assignmentCatalogPanel"; assignmentsPanel.className = "table-card catalog-assignment-panel"; grid?.appendChild(assignmentsPanel); }
    if (agendaEsAdminGeneral()) {
        assignmentsPanel.remove();
        let configureButton = section.querySelector('#btnConfigureAssignments');
        if (!configureButton) {
            configureButton = document.createElement('button');
            configureButton.id = 'btnConfigureAssignments';
            configureButton.type = 'button';
            configureButton.className = 'btn btn-primary';
            configureButton.innerHTML = '<i class="fa-solid fa-building-circle-check"></i> Configurar áreas y puestos';
            section.querySelector('.section-header').append(configureButton);
            configureButton.addEventListener('click', () => abrirConfiguracionAsignaciones(configureButton));
        }
    } else {
        assignmentsPanel.innerHTML = `<div class="card-header"><h3>Áreas y puestos habilitados por sede y turno</h3></div><div class="catalog-area-list">${obtenerColeccion("asignacionesCatalogo").map(item => `<div><span>Sede ${escaparHTML(item.sedeId)} · Turno ${escaparHTML(item.turnoId)}</span><span>${(item.areaIds || []).map(id => escaparHTML(obtenerColeccion("areas").find(area => Number(area.id) === Number(id))?.nombre || "")).join(", ")}</span></div>`).join("")}</div>`;
    }
}

function obtenerEtiquetaEstadoAgenda(estado) {
    const etiquetas = {
        trabaja: "Trabajo",
        descanso: "Descanso",
        permiso: "Permiso",
        falta: "Falta",
        vacaciones: "Vacaciones",
        apoyo: "Apoyo",
        doblete: "Doblete",
        cambio_turno: "Cambio de turno"
    };
    return etiquetas[estado] || "Trabajo";
}

function obtenerTipoTemporalFecha(fecha) {
    const hoy = new Date();
    hoy.setHours(0, 0, 0, 0);
    const fechaObj = new Date(`${fecha}T00:00:00`);

    if (fechaObj < hoy) return "pasado";
    if (fechaObj.getTime() === hoy.getTime()) return "hoy";
    return "futuro";
}

function validarOrdenHoras(horaEntrada, horaSalida, turno) {
    if (!horaEntrada || !horaSalida) return true;
    const entrada = minutosDesdeMedianoche(horaEntrada);
    const salida = minutosDesdeMedianoche(horaSalida);
    if (entrada === null || salida === null || entrada === salida) return false;
    if (salida > entrada) return true;

    const inicioProgramado = minutosDesdeMedianoche(turno?.horaInicio);
    const finProgramado = minutosDesdeMedianoche(turno?.horaFin);
    return inicioProgramado !== null && finProgramado !== null && finProgramado < inicioProgramado;
}

function obtenerBadgePuntualidad(trabajadorId, fecha) {
    const asistencia = obtenerAsistenciaTrabajador(trabajadorId).find(item => item.fecha === fecha);
    const horario = obtenerHorarioReal(trabajadorId, fecha);
    const turno = obtenerTurno(horario?.turnoId || obtenerTrabajador(trabajadorId)?.turnoId);
    const horaProgramada = horario?.horaInicio || turno?.horaInicio;
    const horaReal = asistencia?.horaEntrada || horario?.horaInicio;

    if (!horaProgramada || !horaReal) {
        return { texto: "Sin hora", clase: "status-muted" };
    }

    const tardanza = calcularTardanza(horaProgramada, horaReal, turno?.toleranciaMinutos || 0);
    return tardanza <= 0
        ? { texto: "Temprano", clase: "status-success" }
        : { texto: "Tarde", clase: "status-warning" };
}

function obtenerDetalleAgendaDiaria(trabajadorId, fecha) {
    const trabajador = obtenerTrabajador(trabajadorId);
    const horario = obtenerHorarioReal(trabajadorId, fecha);
    const turno = obtenerTurno(horario?.turnoId || trabajador?.turnoId);
    const asistencia = obtenerAsistenciaTrabajador(trabajadorId).find(item => item.fecha === fecha);
    const permiso = obtenerPermisoTrabajadorFecha(trabajadorId, fecha);
    const temporalidad = obtenerTipoTemporalFecha(fecha);
    const estadoBase = horario?.estado || "trabaja";
    const estadoVisual = obtenerEstadoVisualAgenda(horario);
    const estado = estadoVisual === "sin_estado" ? "trabaja" : (estadoBase === "work" ? "trabaja" : estadoVisual);
    const etiqueta = obtenerEtiquetaEstadoAgenda(estado);
    const esFuturo = temporalidad === "futuro";
    const entrada = esFuturo ? "-" : (asistencia?.horaEntrada || "-");
    const salida = esFuturo ? "-" : (asistencia?.horaSalida || "-");
    const puntualidad = esFuturo
        ? { texto: "Planificado", clase: "status-planned" }
        : !asistencia?.horaEntrada ? {texto:"Sin marcación", clase:"status-pending"} : obtenerBadgePuntualidad(trabajadorId, fecha);
    let detalleExtra = "";

    if (estado === "vacaciones" && permiso) {
        detalleExtra = `Vacaciones: ${escaparHTML(permiso.fechaInicio)} al ${escaparHTML(permiso.fechaFin)}`;
    }

    if (estado === "apoyo" && horario?.sede) {
        detalleExtra = `Apoyo: ${escaparHTML(horario.sede)}`;
    }

    if (horario?.doblete) {
        detalleExtra = `Doblete: ${escaparHTML(horario.doblete.sede || "Sede")} · ${escaparHTML(horario.doblete.turno || "turno")}`;
    }

    return {
        etiqueta,
        entrada,
        salida,
        puntalidad: puntualidad,
        horario,
        turno,
        detalleExtra,
        estado,
        temporalidad,
        esFuturo
    };
}

function renderizarCalendarioTrabajador(trabajadorId) {
    const grid = document.querySelector("#profileMonthGrid");
    if (!grid) return;
    const calendarioMes = new Date(agendaIndividualMes.getFullYear(), agendaIndividualMes.getMonth(), 1);
    const total = new Date(calendarioMes.getFullYear(), calendarioMes.getMonth() + 1, 0).getDate();
    const primerDia = (calendarioMes.getDay() + 6) % 7;
    const title = document.querySelector("#profileMonthTitle");
    const weekdays = document.querySelector("#profileWeekdays");
    const nombresCortos = ["Lun", "Mar", "Mié", "Jue", "Vie", "Sáb", "Dom"];
    if (title) title.textContent = calendarioMes.toLocaleDateString("es-PE", { month: "long", year: "numeric" }).replace(/^./, letra => letra.toUpperCase());
    if (weekdays) weekdays.innerHTML = nombresCortos.map(dia => `<span class="profile-weekday">${dia}</span>`).join("");

    grid.innerHTML = Array.from({ length: primerDia + total }, (_, index) => {
        if (index < primerDia) return `<div class="profile-month-empty" aria-hidden="true"></div>`;
        const dia = index - primerDia + 1;
        const fecha = new Date(calendarioMes.getFullYear(), calendarioMes.getMonth(), dia);
        const fechaISO = formatearFechaISO(fecha);
        const detalle = obtenerDetalleAgendaDiaria(trabajadorId, fechaISO);
        const clase = detalle.estado || "trabaja";
        const claseTemporal = `agenda-day-${detalle.temporalidad}`;
        const turnoIcono = (detalle.turno?.nombre || detalle.horario?.turno || "").toLowerCase().includes("noche") ? "fa-moon" : "fa-sun";
        const etiquetaTemporal = detalle.temporalidad === "hoy" ? "Hoy" : detalle.temporalidad === "pasado" ? "Pasado" : "Futuro";

        return `
            <div class="profile-month-day ${escaparHTML(clase)} ${claseTemporal}" data-worker-month-day="${fechaISO}" data-worker-id="${trabajadorId}" title="${etiquetaTemporal} · ${escaparHTML(detalle.horario?.sede || "Sin sede")}">
                <div class="profile-day-top"><strong>${dia}</strong><span class="profile-temporal-label">${etiquetaTemporal}</span></div>
                <span class="profile-shift"><i class="fa-solid ${turnoIcono}"></i> ${escaparHTML(detalle.esFuturo ? "Planificado" : (detalle.turno?.nombre || detalle.horario?.turno || "Sin turno"))}</span>
                <span class="state-label ${escaparHTML(clase)}">${escaparHTML(detalle.etiqueta)}</span>
                <span class="attendance-inline">${escaparHTML(detalle.entrada)} - ${escaparHTML(detalle.salida)}</span>
                <span class="punctuality-badge ${escaparHTML(detalle.puntalidad.clase)}">${escaparHTML(detalle.puntalidad.texto)}</span>
                ${detalle.detalleExtra ? `<span class="attendance-inline">${escaparHTML(detalle.detalleExtra)}</span>` : ""}
            </div>
        `;
    }).join("");

    grid.querySelectorAll("[data-worker-month-day]").forEach(button => {
        button.addEventListener("click", () => {
            abrirEdicionDiaTrabajador(Number(button.dataset.workerId), button.dataset.workerMonthDay);
        });
    });
}

function abrirEdicionDiaTrabajador(trabajadorId, fecha) { return abrirDiaPlanificado(trabajadorId, fecha); }

function inicializarMenuAgenda() {
    const panel = document.querySelector(".agenda-side-nav");
    const toggle = document.querySelector("#agendaNavToggle");
    if (!panel || !toggle) return;
    toggle.addEventListener("click", () => {
        const abierto = panel.classList.toggle("is-open");
        toggle.classList.toggle("is-open", abierto);
        toggle.setAttribute("aria-expanded", String(abierto));
    });
}

function actualizarBotonesTurnoAgenda() {
    const actual = (typeof agendaTurnoSeleccionado !== "undefined" && agendaTurnoSeleccionado) ? agendaTurnoSeleccionado : "all";
    document.querySelectorAll("[data-agenda-turno]").forEach(button => {
        const activo = button.dataset.agendaTurno === actual;
        button.classList.toggle("active", activo);
        button.setAttribute("aria-pressed", String(activo));
    });
}

function aplicarAlcanceAgenda() {
    const scope = window.AGENDA_SCOPE || {};
    if (scope.role === "admin_general") return;
    document.querySelector(".agenda-integrated")?.classList.add("agenda-restricted");
    const sede = document.querySelector("#agendaSedeFilter");
    const workerSede = document.querySelector("#workerFilterSede");
    const attendanceSede = document.querySelector("#attendanceSedeFilter");
    [sede, workerSede, attendanceSede].forEach(select => {
        if (!select) return;
        select.value = String(scope.sedeId || "");
        select.disabled = true;
    });
    const turnoScope = obtenerTurnos().find(item => Number(item.id) === Number(scope.turnoId));
    if (turnoScope) {
        agendaTurnoSeleccionado = (typeof esTurnoNoche === "function" ? esTurnoNoche(turnoScope) : turnoScope.nombre.toLowerCase().includes("noche")) ? "night" : "day";
    }
    document.querySelectorAll("[data-agenda-turno]").forEach(button => {
        button.disabled = !["admin_sala", "admin_almacen"].includes(scope.role);
    });
    actualizarBotonesTurnoAgenda();
    const attendanceTurno = document.querySelector("#attendanceTurnoFilter");
    if (attendanceTurno) {
        attendanceTurno.value = String(scope.turnoId || "");
        attendanceTurno.disabled = !["admin_sala", "admin_almacen"].includes(scope.role);
    }
    renderizarDashboard();
    renderizarCalendario();
    renderizarTrabajadores();
    renderizarAsistencia();
}

async function elegirMoldeTrabajadores() {
    const opciones = [["esencial", "Datos esenciales"]];
    if (agendaPuedeGestionarDatosSensibles()) opciones.push(["confidencial", "Datos confidenciales"]);
    return abrirDialogoHorarios({
        titulo: "Molde de importación",
        texto: agendaPuedeGestionarDatosSensibles()
            ? "Elige qué plantilla Excel deseas descargar: datos esenciales o datos confidenciales."
            : "Descarga la plantilla Excel de datos esenciales de trabajadores.",
        campos: [{ nombre: "molde", label: "Tipo de molde", tipo: "select", valor: "esencial", obligatorio: true, opciones }],
        guardar: async values => {
            if (values.molde === "confidencial") descargarMoldeConfidenciales();
            else descargarMoldeTrabajadores();
        }
    });
}

function descargarMoldeTrabajadores() {
    fetch("/api/horarios/molde-trabajadores", { credentials: "same-origin" }).then(async response => {
        if (!response.ok) {
            const data = await response.json().catch(() => ({}));
            throw new Error(data.message || "No se pudo descargar el molde de datos esenciales.");
        }
        return response.blob();
    }).then(blob => {
        const enlace = document.createElement("a"); enlace.href = URL.createObjectURL(blob); enlace.download = "molde_trabajadores.xlsx"; enlace.click(); URL.revokeObjectURL(enlace.href);
    }).catch(error => mostrarErrorHorarios(error.message || "No se pudo descargar el molde de datos esenciales."));
}

function descargarMoldeConfidenciales() {
    if (!agendaPuedeGestionarDatosSensibles()) return;
    fetch("/api/horarios/molde-confidenciales", { credentials: "same-origin" }).then(async response => {
        if (!response.ok) {
            const data = await response.json().catch(() => ({}));
            throw new Error(data.message || "No se pudo descargar el molde de datos confidenciales.");
        }
        return response.blob();
    }).then(blob => {
        const enlace = document.createElement("a"); enlace.href = URL.createObjectURL(blob); enlace.download = "molde_datos_confidenciales.xlsx"; enlace.click(); URL.revokeObjectURL(enlace.href);
    }).catch(error => mostrarErrorHorarios(error.message || "No se pudo descargar el molde de datos confidenciales."));
}

function importarTrabajadoresExcel(event) {
    const archivo = event.target.files?.[0];
    if (!archivo) return;
    const form = new FormData();
    form.append("archivo", archivo);
    form.append("revision", agendaRevision);
    form.append("csrf_token", document.querySelector('meta[name="csrf-token"]')?.content || window.CSRF_TOKEN || "");
    event.target.value = "";
    enviarImportacionHorariosExcel("/api/horarios/importar-trabajadores", form, "No se pudo importar.")
        .then(async resultado => {
            if (resultado.revision) agendaRevision = resultado.revision;
            if (typeof cargarCatalogosHorarios === "function" && typeof sincronizarAgendaConServidor === "function") {
                try {
                    await cargarCatalogosHorarios();
                    await sincronizarAgendaConServidor();
                    renderizarTodo();
                } catch (_) {}
            }
            if (typeof abrirResumenImportacionHorarios === "function") {
                await abrirResumenImportacionHorarios(resultado);
            } else {
                mostrarNotificacionHorarios(`Importación completada: ${resultado.creados || 0} creados, ${resultado.actualizados || 0} actualizados, ${(resultado.errores || []).length} errores.`);
            }
        })
        .catch(error => mostrarErrorHorarios(error.message));
}
