/* =========================================================
   STORAGE
========================================================= */

const STORAGE_KEY = "organizador_horarios_data";
function agendaStorageKey() { return STORAGE_KEY + ':' + (window.AGENDA_SCOPE?.userId || 'anonymous'); }
const REMOTE_WORKERS_CLEANUP_KEY = "horarios_remote_workers_cleaned_v1";
let catalogosHorarios = { sedes: [], turnos: [] };
let agendaPersistenciaLista = false;
let sincronizacionReintento = null;
let sincronizacionPendiente = null;

async function cargarCatalogosHorarios() {
    const respuesta = await fetch("/api/horarios/catalogos", { credentials: "same-origin" });
    if (!respuesta.ok) throw new Error("No se pudieron cargar los catálogos globales.");
    catalogosHorarios = await respuesta.json();
    const scope = window.AGENDA_SCOPE || {};
    if (scope.role !== "admin_general" && scope.turnoId) {
        const turnoGlobal = catalogosHorarios.turnos.find(turno => String(turno.id_global) === String(scope.turnoId));
        if (turnoGlobal) scope.turnoId = turnoGlobal.id;
    }
    return catalogosHorarios;
}

async function sincronizarAgendaConServidor() {
    const respuesta = await fetch("/api/horarios/datos", { credentials: "same-origin" });
    if (!respuesta.ok) throw new Error("No se pudieron cargar los datos persistidos.");
    const remoto = await respuesta.json();
    agendaRevision = remoto.revision || "0";
    if (remoto.exists && remoto.datos) {
        const datosRemotos = normalizarDatos(remoto.datos);
        datosRemotos.sedes = catalogosHorarios.sedes;
        datosRemotos.areas = catalogosHorarios.areas?.length ? catalogosHorarios.areas : datosRemotos.areas;
        datosRemotos.subareas = catalogosHorarios.subareas?.length ? catalogosHorarios.subareas : datosRemotos.subareas;
        datosRemotos.cargos = Array.isArray(catalogosHorarios.cargos) && catalogosHorarios.cargos.length
            ? catalogosHorarios.cargos
            : datosRemotos.cargos;
        datosRemotos.turnos = catalogosHorarios.turnos.length
            ? normalizarTurnosHorario(catalogosHorarios.turnos)
            : datosRemotos.turnos;
        localStorage.setItem(agendaStorageKey(), JSON.stringify(datosRemotos));
        agendaPersistenciaLista = true;
        return;
    }
    const datosInicialesRemotos = normalizarDatos({
        configuracion: {},
        sedes: catalogosHorarios.sedes,
        turnos: catalogosHorarios.turnos,
        areas: [],
        subareas: [],
        cargos: [],
        asignacionesCatalogo: [],
        planificacionDias: [], fechasEspeciales: [],
        trabajadores: [],
        permisos: [],
        excepciones: [],
        asistencias: [],
        historial: []
    });
    localStorage.setItem(agendaStorageKey(), JSON.stringify(datosInicialesRemotos));
    localStorage.setItem(REMOTE_WORKERS_CLEANUP_KEY, "1");
    // An empty database remains read-only until the first authorized change.
    agendaPersistenciaLista = true;

}

let agendaRevision = '0';
let agendaParches = {};
let agendaGuardando = null;
let ultimoErrorAgenda = '';
let ultimoErrorAgendaEn = 0;
const agendaClavesValidas = new Set([
    'trabajadores','permisos','excepciones','asistencias','historial','areas','subareas',
    'cargos','sedes','turnos','asignacionesCatalogo','configuracion','planificacionDias','fechasEspeciales'
]);
const agendaAliases = {
    subarea:'subareas', puesto:'subareas', puestos:'subareas',
    subareasPuestos:'subareas', sub_areas:'subareas',
    asignaciones_catalogo:'asignacionesCatalogo'
};
function normalizarParchesAgenda(patches) {
    const limpio = {};
    for (const [nombre, valores] of Object.entries(patches || {})) {
        const clave = agendaAliases[nombre] || nombre;
        if (agendaClavesValidas.has(clave)) limpio[clave] = clave === 'asignacionesCatalogo'
            ? (Array.isArray(valores) ? valores : [])
            : valores;
    }
    return limpio;
}
function mostrarErrorAgendaUnaVez(message) {
    const ahora = Date.now();
    if (message === ultimoErrorAgenda && ahora - ultimoErrorAgendaEn < 3000) return;
    ultimoErrorAgenda = message;
    ultimoErrorAgendaEn = ahora;
    if (typeof mostrarNotificacionHorarios === 'function') mostrarNotificacionHorarios(message, 'error');
    else if (typeof window.LocalFirst?.toast === 'function') window.LocalFirst.toast(message);
}
function programarSincronizacionAgenda() {
    clearTimeout(sincronizacionPendiente);
    sincronizacionPendiente = setTimeout(() => confirmarGuardadoAgenda().catch(error => {
        mostrarErrorAgendaUnaVez(error.message);
    }), 250);
}
async function confirmarGuardadoAgenda() {
    clearTimeout(sincronizacionPendiente);
    if (agendaGuardando) await agendaGuardando;
    if (!Object.keys(agendaParches).length) return;
    const patch = normalizarParchesAgenda(agendaParches);
    agendaParches = {};
    if (!Object.keys(patch).length) return;
    const body = JSON.stringify({revision:agendaRevision, patch});
    console.info('HORARIOS_PUT_PAYLOAD', body);
    agendaGuardando = (async () => {
        const response = await fetch('/api/horarios/datos', {method:'PUT', credentials:'same-origin', headers:{'Content-Type':'application/json'}, body});
        if (!response.ok) {
            let detail = '';
            try {
                const payload = await response.json();
                detail = payload.message || payload.error || '';
            } catch (_) {}
            throw new Error(response.status === 409
                ? 'La agenda cambió. Recarga y revisa tus cambios.'
                : (detail ? `No se guardaron los cambios: ${detail}` : 'No se guardaron los cambios. Revisa los datos.'));
        }
        const result = await response.json();
        agendaRevision = result.revision;
    })();
    try { await agendaGuardando; }
    catch(error) { agendaParches = {...patch, ...agendaParches}; throw error; }
    finally { agendaGuardando = null; }
}

function agregarSede(nombre, direccion = "", extras = {}) {
    if (!agendaEsAdminGeneral()) return false;
    const sedes = obtenerSedes();
    sedes.push({ id: generarId("sedes"), nombre: nombre.trim(), direccion: direccion.trim(), mesas: Number(extras.mesas || 0), minimosPorArea: {}, estado: "activo" });
    actualizarColeccion("sedes", sedes);
    catalogosHorarios.sedes = sedes;
    return true;
}

function editarSede(id, cambios) {
    if (!agendaEsAdminGeneral()) return false;
    const sedes = obtenerSedes();
    const sede = sedes.find(item => Number(item.id) === Number(id));
    if (!sede) return false;
    Object.assign(sede, cambios);
    actualizarColeccion("sedes", sedes);
    catalogosHorarios.sedes = sedes;
    return true;
}

function agregarTurno(datos) {
    if (!agendaEsAdminGeneral()) return false;
    const turnos = obtenerTurnos();
    turnos.push({ id: generarId("turnos"), ...datos, toleranciaMinutos: Number(datos.toleranciaMinutos || 10), estado: "activo" });
    actualizarColeccion("turnos", turnos);
    catalogosHorarios.turnos = turnos;
    return true;
}

function editarTurno(id, cambios) {
    if (!agendaEsAdminGeneral()) return false;
    const turnos = obtenerTurnos();
    const turno = turnos.find(item => Number(item.id) === Number(id));
    if (!turno) return false;
    Object.assign(turno, cambios);
    actualizarColeccion("turnos", turnos);
    catalogosHorarios.turnos = turnos;
    return true;
}

function obtenerSedes() { return catalogosHorarios.sedes.length ? catalogosHorarios.sedes : obtenerColeccion("sedes"); }
function obtenerSede(id) { return obtenerSedes().find(sede => Number(sede.id) === Number(id)); }
function obtenerTurnos() { return catalogosHorarios.turnos.length ? catalogosHorarios.turnos : obtenerColeccion("turnos"); }
function obtenerTurno(id) { return obtenerTurnos().find(turno => String(turno.id) === String(id)); }

function normalizarTextoHorario_(valor) {
    return String(valor || "").normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase().trim();
}

function normalizarBloqueTurno(valor) {
    const norm = normalizarTextoHorario_(valor);
    if (!norm) return "";
    if (["noche", "night", "nocturno", "tarde", "tarde/noche"].includes(norm)) return "Noche";
    if (["dia", "day", "manana", "matutino", "dia/manana"].includes(norm)) return "Día";
    return "";
}

function esTurnoCanonico(turno) {
    const gid = String(turno?.id_global || "").toUpperCase();
    return gid === "MANANA" || gid === "NOCHE" || ["1", "2"].includes(String(turno?.id));
}

function obtenerBloqueTurno(turno) {
    if (!turno) return "Día";
    const directo = normalizarBloqueTurno(turno.bloque ?? turno.categoria ?? turno.filtroAgenda);
    if (directo) return directo;
    const gid = String(turno.id_global || "").toUpperCase();
    if (gid === "NOCHE") return "Noche";
    if (gid === "MANANA") return "Día";
    const nombre = normalizarTextoHorario_(turno.nombre);
    if (/\b(noche|tarde)\b/.test(nombre)) return "Noche";
    if (/\b(dia|manana)\b/.test(nombre)) return "Día";
    return "Día";
}

function esTurnoNoche(turno) {
    return obtenerBloqueTurno(turno) === "Noche";
}

function normalizarTurnosHorario(lista) {
    return (Array.isArray(lista) ? lista : []).map(turno => {
        const normalizado = { toleranciaMinutos: 10, ...turno };
        normalizado.bloque = obtenerBloqueTurno(normalizado);
        normalizado.personalizado = esTurnoCanonico(normalizado)
            ? false
            : normalizado.personalizado !== false;
        return normalizado;
    });
}

function minutosHoraTurno(hora) {
    if (!/^\d{2}:\d{2}$/.test(String(hora || ""))) return null;
    const [h, m] = String(hora).split(":").map(Number);
    if (h > 23 || m > 59) return null;
    return h * 60 + m;
}

function duracionTurnoMinutos(turno) {
    const inicio = minutosHoraTurno(turno?.horaInicio);
    const fin = minutosHoraTurno(turno?.horaFin);
    if (inicio === null || fin === null) return 0;
    return fin >= inicio ? fin - inicio : (1440 - inicio) + fin;
}

function formatearDuracionTurno(turno) {
    return `${(duracionTurnoMinutos(turno) / 60).toFixed(1)} h`;
}

function normalizarFiltroTurnoAgenda(filtro) {
    const f = String(filtro || "all").trim().toLowerCase();
    if (!f || f === "all" || f === "todos") return "all";
    if (f === "night" || f === "noche") return "Noche";
    return "Día";
}

function turnoPerteneceFiltroAgenda(turnoIdOFiltro, filtro) {
    const buscado = normalizarFiltroTurnoAgenda(filtro);
    if (buscado === "all") return true;
    const turno = turnoIdOFiltro && typeof turnoIdOFiltro === "object"
        ? turnoIdOFiltro
        : obtenerTurno(turnoIdOFiltro);
    if (!turno) return false;
    return obtenerBloqueTurno(turno) === buscado;
}

function obtenerBloqueHorario(horario) {
    if (!horario) return "Día";
    const tieneId = horario.turnoId !== null && horario.turnoId !== undefined && horario.turnoId !== "";
    const turno = tieneId ? obtenerTurno(horario.turnoId) : null;
    if (turno) return obtenerBloqueTurno(turno);
    const nombre = normalizarTextoHorario_(horario.turno);
    if (/\b(noche|tarde)\b/.test(nombre)) return "Noche";
    if (/\b(dia|manana)\b/.test(nombre)) return "Día";
    return "Día";
}

function horarioPerteneceFiltroAgenda(horario, filtro) {
    const buscado = normalizarFiltroTurnoAgenda(filtro);
    if (buscado === "all") return true;
    if (!horario) return false;
    const ids = [];
    if (horario.turnoId !== null && horario.turnoId !== undefined && horario.turnoId !== "") ids.push(horario.turnoId);
    if (horario.doblete) {
        const extra = horario.turnoExtraId || horario.segundoTurnoId || horario.doblete?.turnoExtraId || horario.doblete?.turnoId;
        if (extra) ids.push(extra);
    }
    const turnosResueltos = ids.map(id => obtenerTurno(id)).filter(Boolean);
    if (turnosResueltos.length) {
        return turnosResueltos.some(turno => obtenerBloqueTurno(turno) === buscado);
    }
    return obtenerBloqueHorario(horario) === buscado;
}

function registrarAuditoriaAgenda() {
    // The server records the complete before/after event in the data transaction.
    return Promise.resolve();
}


/* =========================================================
   INICIALIZAR
========================================================= */

function inicializarStorage() {

    const datosGuardados = localStorage.getItem(agendaStorageKey());

    if (!datosGuardados) {

        localStorage.setItem(agendaStorageKey(), JSON.stringify(normalizarDatos({
            configuracion: {}, sedes: [], turnos: [], areas: [], subareas: [], cargos: [], asignacionesCatalogo: [],
        planificacionDias: [], fechasEspeciales: [],
            trabajadores: [], permisos: [], excepciones: [], asistencias: [], historial: []
        })));

    }

}


/* =========================================================
   OBTENER DATOS
========================================================= */

function obtenerDatos() {

    const datos = localStorage.getItem(agendaStorageKey());

    if (!datos) {

        inicializarStorage();

        return normalizarDatos({
            configuracion: {}, sedes: [], turnos: [], areas: [], subareas: [], cargos: [], asignacionesCatalogo: [],
        planificacionDias: [], fechasEspeciales: [],
            trabajadores: [], permisos: [], excepciones: [], asistencias: [], historial: []
        });

    }

    return normalizarDatos(JSON.parse(datos));

}

function normalizarDatos(datos) {
    const valoresPorDefecto = {
        areas: [],
        subareas: [],
        cargos: [],
        asignacionesCatalogo: [],
        planificacionDias: [], fechasEspeciales: [],
        sedes: [],
        turnos: [],
        trabajadores: [],
        permisos: [],
        excepciones: [],
        asistencias: [],
        historial: [],
        configuracion: { limiteDescansosPorTurno: 3, tardanzaLeveMaxima: 15 }
    };
    const resultado = { ...valoresPorDefecto, ...datos, configuracion: { ...valoresPorDefecto.configuracion, ...(datos.configuracion || {}) } };
    resultado.sedes = resultado.sedes.map(sede => ({ mesas: 0, observaciones: "", minimosPorArea: {}, ...sede }));
    resultado.turnos = normalizarTurnosHorario(resultado.turnos);
    resultado.asignacionesCatalogo = Array.isArray(resultado.asignacionesCatalogo)
        ? resultado.asignacionesCatalogo
        : [];
    return resultado;

}


/* =========================================================
   GUARDAR DATOS
========================================================= */

function guardarDatos(datos) {

    localStorage.setItem(
        agendaStorageKey(),

        JSON.stringify(datos)

    );

}

function registrarHistorialCambio({
    tipo = "cambio",
    campo = "estado",
    trabajadorId,
    fecha = formatearFechaISO(new Date()),
    usuario = "Sistema",
    valorAnterior = null,
    valorNuevo = null,
    detalle = "",
    idUsuario = 1
}) {
    const historial = obtenerColeccion("historial");

    historial.push({
        id: generarId("historial"),
        id_usuario: Number(idUsuario),
        trabajador_id: Number(trabajadorId),
        fecha_modificada: fecha,
        valor_anterior: valorAnterior,
        valor_nuevo: valorNuevo,
        timestamp: new Date().toISOString(),
        tipo,
        campo,
        trabajadorId: Number(trabajadorId),
        fecha,
        usuario,
        valorAnterior,
        valorNuevo,
        detalle,
        fechaHora: new Date().toISOString()
    });

    actualizarColeccion("historial", historial);
    registrarAuditoriaAgenda(tipo, "historial", { trabajadorId, fecha, detalle });
}


/* =========================================================
   ACTUALIZAR UNA COLECCIÓN
========================================================= */

function actualizarColeccion(nombre, datos) {

    const sistema = obtenerDatos();

    sistema[nombre] = datos;

    guardarDatos(sistema);
    agendaParches[nombre] = datos;
    programarSincronizacionAgenda();
    if (typeof renderizarDashboard === "function") renderizarDashboard();

}


/* =========================================================
   OBTENER COLECCIÓN
========================================================= */

function obtenerColeccion(nombre) {

    const datos = obtenerDatos();

    return datos[nombre] || [];

}


/* =========================================================
   GENERAR ID
========================================================= */

function generarId() {
    const words = new Uint32Array(2); crypto.getRandomValues(words);
    return (words[0] & 0xfffff) * 4294967296 + words[1] + 1;
}


/* =========================================================
   RESET
========================================================= */

function restaurarDatosIniciales() {

    localStorage.setItem(
        agendaStorageKey(),

        JSON.stringify(DATOS_INICIALES)

    );

    location.reload();

}

function generarDatosSemilla() {
    const sedes = [
        { id: 1, nombre: "Sede 17" },
        { id: 2, nombre: "Sede 20" },
        { id: 3, nombre: "Almacén Central" }
    ];

    const turnos = [
        { id: 1, nombre: "Día", horaInicio: "12:00", horaFin: "17:30", bloque: "Día", personalizado: false, toleranciaMinutos: 10 },
        { id: 2, nombre: "Noche", horaInicio: "18:30", horaFin: "00:30", bloque: "Noche", personalizado: false, toleranciaMinutos: 10 }
    ];

    const nombres = [
        ["Carlos", "Ramírez"], ["Miguel", "Torres"], ["José", "Quispe"], ["Andrea", "Flores"],
        ["Luis", "Sánchez"], ["María", "Pérez"], ["Renzo", "Castro"], ["Diana", "Vargas"],
        ["Diego", "Mendoza"], ["Sara", "Rojas"], ["Javier", "Cárdenas"], ["Lucía", "Salazar"],
        ["Alberto", "García"], ["Patricia", "Vela"], ["Sebastián", "Silva"], ["Karen", "Duarte"],
        ["Marco", "Ponce"], ["Cecilia", "Nuñez"], ["Daniel", "Rios"], ["Fernanda", "Ortega"],
        ["Felipe", "López"], ["Valeria", "Moya"], ["Óscar", "Aguirre"], ["Natalia", "Ramos"]
    ];

    const trabajadores = [];
    let workerId = 1;

    sedes.forEach((sede, sedeIndex) => {
        turnos.forEach((turno, turnoIndex) => {
            for (let i = 0; i < 4; i++) {
                const [nombre, apellido] = nombres[(sedeIndex * 2 + turnoIndex * 4 + i) % nombres.length];
                const base = i + 1;
                trabajadores.push({
                    id: workerId++,
                    nombre,
                    apellido,
                    dni: String(70000000 + sedeIndex * 10000 + turnoIndex * 1000 + i * 17 + 1).slice(0, 8),
                    telefono: "9" + String(80000000 + sedeIndex * 9000 + turnoIndex * 2000 + i * 123),
                    cargos: [((sedeIndex * 2 + turnoIndex + i) % 8) + 1],
                    areaId: ((sedeIndex + turnoIndex + i) % 6) + 1,
                    sedeId: sede.id,
                    fechaNacimiento: "1990-01-01",
                    fechaIngreso: "2024-01-01",
                    gradoProfesional: "Técnico",
                    profesion: "Operación",
                    direccion: "Lima",
                    emergenciaNumero: "9" + String(70000000 + i * 112),
                    turnoId: turno.id,
                    diaDescanso: (i % 7),
                    estado: "activo"
                });
            }
        });
    });

    return {
        configuracion: {
            empresa: "Organizador de Horarios",
            sedePrincipal: "Sede 17",
            turnoPrincipal: "Día",
            semanaInicio: 1,
            limiteDescansosPorTurno: 3,
            tardanzaLeveMaxima: 15
        },
        sedes: sedes.map((sede, index) => ({
            id: sede.id,
            nombre: sede.nombre,
            direccion: "Dirección " + (index + 1),
            mesas: 0,
            observaciones: "",
            minimosPorArea: {},
            estado: "activo"
        })),
        turnos: turnos.map(turno => ({
            id: turno.id,
            nombre: turno.nombre,
            horaInicio: turno.horaInicio,
            horaFin: turno.horaFin,
            bloque: turno.bloque,
            personalizado: turno.personalizado,
            toleranciaMinutos: turno.toleranciaMinutos,
            estado: "activo"
        })),
        areas: [
            { id: 1, nombre: "Cocina", estado: "activo" },
            { id: 2, nombre: "Producción", estado: "activo" },
            { id: 3, nombre: "Salón", estado: "activo" },
            { id: 4, nombre: "Bar", estado: "activo" },
            { id: 5, nombre: "Administración", estado: "activo" },
            { id: 6, nombre: "Marketing", estado: "activo" }
        ],
        cargos: [
            { id: 1, nombre: "Chef", areaId: 1, estado: "activo" },
            { id: 2, nombre: "Ayudante de cocina", areaId: 1, estado: "activo" },
            { id: 3, nombre: "Mozo", areaId: 3, estado: "activo" },
            { id: 4, nombre: "Azafata", areaId: 3, estado: "activo" },
            { id: 5, nombre: "Bartender", areaId: 4, estado: "activo" },
            { id: 6, nombre: "Ayudante de bartender", areaId: 4, estado: "activo" },
            { id: 7, nombre: "Producción", areaId: 2, estado: "activo" },
            { id: 8, nombre: "Administrador", areaId: 5, estado: "activo" }
        ],
        trabajadores,
        permisos: [],
        excepciones: [],
        asistencias: [],
        historial: [],
        reportes: []
    };
}


/* =========================================================
   EXPORTAR
========================================================= */

function exportarDatos() {

    const datos = obtenerDatos();

    const archivo = new Blob(

        [JSON.stringify(datos, null, 4)],

        {
            type: "application/json"
        }

    );

    const url = URL.createObjectURL(archivo);

    const enlace = document.createElement("a");

    enlace.href = url;

    enlace.download =

        `organizador-horarios-${new Date()
            .toISOString()
            .slice(0, 10)}.json`;

    enlace.click();

    URL.revokeObjectURL(url);

}


/* =========================================================
   IMPORTAR
========================================================= */

function importarDatos(archivo) {

    const lector = new FileReader();

    lector.onload = function(event) {

        try {

            const datos = JSON.parse(

                event.target.result

            );

            guardarDatos(datos);
            programarSincronizacionAgenda();

            location.reload();

        } catch (error) {

            mostrarErrorHorarios(

                "El archivo no contiene datos válidos."

            );

        }

    };

    lector.readAsText(archivo);

}


/* =========================================================
   INICIO
========================================================= */

inicializarStorage();