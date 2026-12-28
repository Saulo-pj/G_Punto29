/* =========================================================
   HORARIOS
========================================================= */


/* =========================================================
   OBTENER EXCEPCIÓN
========================================================= */

function obtenerExcepcion(

    trabajadorId,

    fecha,

    tipo = null

) {

    const excepciones =

        obtenerExcepciones();

    return excepciones.find(e =>

        Number(e.trabajadorId) === Number(trabajadorId)

        &&

        e.fecha === fecha

        &&

        (!tipo || e.tipo === tipo)

    );

}


/* =========================================================
   OBTENER HORARIO REAL
========================================================= */

function obtenerHorarioReal(

    trabajadorId,

    fecha

) {

    const trabajador =

        obtenerTrabajador(trabajadorId);

    if (!trabajador) {

        return null;

    }


    const plan = obtenerColeccion("planificacionDias").find(p => Number(p.trabajadorId) === Number(trabajadorId) && p.fecha === fecha);
    if (plan && typeof horarioDesdePlan === "function") return horarioDesdePlan(plan, trabajador);
    const sede =

        obtenerSede(trabajador.sedeId);

    const turno =

        obtenerTurno(trabajador.turnoId);


    let resultado = {

        trabajadorId: trabajador.id,

        fecha,

        sedeId: trabajador.sedeId,

        sede: sede?.nombre || "",

        turnoId: trabajador.turnoId,

        turno: turno?.nombre || "",

        horaInicio: turno?.horaInicio || "",

        horaFin: turno?.horaFin || "",

        estado: "trabaja",

        tipo: "normal",

        motivo: ""

    };


    const cambiosPermanentes = obtenerColeccion("historial")
        .filter(item => Number(item.trabajadorId) === Number(trabajadorId) && item.tipo === "cambio_permanente" && item.fecha && item.fecha <= fecha)
        .sort((a, b) => String(a.fecha).localeCompare(String(b.fecha)));
    const cambioVigente = cambiosPermanentes[cambiosPermanentes.length - 1];
    if (cambioVigente?.datoNuevo) {
        resultado.sedeId = cambioVigente.datoNuevo.sedeId || resultado.sedeId;
        resultado.turnoId = cambioVigente.datoNuevo.turnoId || resultado.turnoId;
        const sedeVigente = obtenerSede(resultado.sedeId);
        const turnoVigente = obtenerTurno(resultado.turnoId);
        resultado.sede = sedeVigente?.nombre || resultado.sede;
        resultado.turno = turnoVigente?.nombre || resultado.turno;
        resultado.horaInicio = turnoVigente?.horaInicio || resultado.horaInicio;
        resultado.horaFin = turnoVigente?.horaFin || resultado.horaFin;
    }
    /* =====================================================
       DESCANSO GENERAL
    ===================================================== */

    const fechaObj = new Date(

        `${fecha}T00:00:00`

    );

    const diaSemana = fechaObj.getDay();


    /*
        JavaScript:

        0 = Domingo
        1 = Lunes
        2 = Martes
        ...
        6 = Sábado
    */

    if (

        Number(cambioVigente?.datoNuevo?.diaDescanso ?? trabajador.diaDescanso)

        ===

        Number(diaSemana)

    ) {

        resultado.estado = "descanso";

        resultado.tipo = "descanso";

    }

    const estadoDia = obtenerExcepcion(trabajadorId, fecha, "estado_dia");
    if (estadoDia) {
        resultado.estado = estadoDia.estado;
        resultado.tipo = estadoDia.estado;
        resultado.sedeId = estadoDia.sedeId || resultado.sedeId;
        resultado.turnoId = estadoDia.turnoId || resultado.turnoId;
        resultado.motivo = estadoDia.motivo || "";
        const sedeEstado = obtenerSede(resultado.sedeId);
        const turnoEstado = obtenerTurno(resultado.turnoId);
        resultado.sede = sedeEstado?.nombre || resultado.sede;
        resultado.turno = turnoEstado?.nombre || resultado.turno;
        resultado.horaInicio = turnoEstado?.horaInicio || resultado.horaInicio;
        resultado.horaFin = turnoEstado?.horaFin || resultado.horaFin;
    }


    /* =====================================================
       PERMISO
    ===================================================== */

    const permiso =

        obtenerPermisoTrabajadorFecha(

            trabajadorId,

            fecha

        );

    if (permiso && !estadoDia) {

        resultado.estado =

            permiso.tipo.toLowerCase();

        resultado.tipo = "ausencia";

        resultado.motivo =

            permiso.motivo || "";

    }


    /* =====================================================
       CAMBIO DE DESCANSO
    ===================================================== */

    const cambioDescanso =

        obtenerExcepcion(

            trabajadorId,

            fecha,

            "cambio_descanso"

        );

    if (cambioDescanso) {

        resultado.estado = "descanso";

        resultado.tipo = "descanso";

        resultado.motivo =

            cambioDescanso.motivo || "";

    }


    /* =====================================================
       CAMBIO DE TURNO
    ===================================================== */

    const cambioTurno =

        obtenerExcepcion(

            trabajadorId,

            fecha,

            "cambio_turno"

        );

    if (cambioTurno) {

        const nuevoTurno =

            obtenerTurno(

                cambioTurno.turnoId

            );

        const nuevaSede =

            obtenerSede(

                cambioTurno.sedeId

            );

        resultado.turnoId =

            cambioTurno.turnoId;

        resultado.turno =

            nuevoTurno?.nombre || "";

        resultado.horaInicio =

            nuevoTurno?.horaInicio || "";

        resultado.horaFin =

            nuevoTurno?.horaFin || "";

        resultado.sedeId =

            cambioTurno.sedeId;

        resultado.sede =

            nuevaSede?.nombre || "";

        resultado.estado = "trabaja";

        resultado.tipo = "cambio_turno";

        resultado.motivo =

            cambioTurno.motivo || "";

    }


    /* =====================================================
       APOYO
    ===================================================== */

    const apoyo =

        obtenerExcepcion(

            trabajadorId,

            fecha,

            "apoyo"

        );

    if (apoyo && apoyo.confirmado === true) {

        const turnoApoyo =

            obtenerTurno(

                apoyo.turnoId

            );

        const sedeApoyo =

            obtenerSede(

                apoyo.sedeId

            );

        resultado.turnoId =

            apoyo.turnoId;

        resultado.turno =

            turnoApoyo?.nombre || "";

        resultado.horaInicio =

            turnoApoyo?.horaInicio || "";

        resultado.horaFin =

            turnoApoyo?.horaFin || "";

        resultado.sedeId =

            apoyo.sedeId;

        resultado.sede =

            sedeApoyo?.nombre || "";

        resultado.estado = "trabaja";

        resultado.tipo = "apoyo";

        resultado.apoyoId = apoyo.id;

        resultado.apoyoConfirmado = apoyo.confirmado === true;

        resultado.motivo =

            apoyo.motivo || "";

    }


    /* =====================================================
       DOBLETE
    ===================================================== */

    const doblete =

        obtenerExcepcion(

            trabajadorId,

            fecha,

            "doblete"

        );

    if (doblete) {
        resultado.estado = "trabaja";

        const turnoExtra =

            obtenerTurno(

                doblete.turnoId

            );

        const sedeExtra =

            obtenerSede(

                doblete.sedeId

            );

        resultado.doblete = {

            turnoId: doblete.turnoId,

            turno:

                turnoExtra?.nombre || "",

            horaInicio:

                turnoExtra?.horaInicio || "",

            horaFin:

                turnoExtra?.horaFin || "",

            sedeId: doblete.sedeId,

            sede:

                sedeExtra?.nombre || ""

        };

    }




    return resultado;

}

function obtenerEstadoVisualAgenda(horario) {
    if (!horario) return "sin_estado";
    if (horario.doblete) return "doblete";
    if (horario.tipo === "apoyo") return "apoyo";
    if (horario.tipo === "cambio_turno") return "cambio_turno";
    return horario.estado || "trabaja";
}


/* =========================================================
   OBTENER TRABAJADORES DEL DÍA
========================================================= */

function obtenerTrabajadoresDelDia(fecha) {

    const trabajadores =

        obtenerTrabajadores()

            .filter(

                t => t.estado === "activo"

            );


    return trabajadores.map(trabajador => ({

        trabajador,

        horario:

            obtenerHorarioReal(

                trabajador.id,

                fecha

            )

    }));

}


/* =========================================================
   CONTAR TRABAJADORES DEL DÍA
========================================================= */

function contarTrabajadoresDelDia(fecha) {

    const trabajadores =

        obtenerTrabajadoresDelDia(fecha);


    const resultado = {

        total: 0,

        dia: 0,

        noche: 0,

        dobletes: 0,

        descansos: 0,

        permisos: 0,

        faltas: 0,

        vacaciones: 0,

        suspensiones: 0,

        incapacidades: 0,

        apoyos: 0

    };


    trabajadores.forEach(item => {

        const horario = item.horario;


        if (

            horario.estado ===

            "trabaja"

        ) {

            resultado.total++;

        }


        if (

            horario.estado ===

            "trabaja"

        ) {

            const bloqueHorario = typeof obtenerBloqueHorario === "function"
                ? obtenerBloqueHorario(horario)
                : (/noche|tarde/i.test(horario.turno || "") ? "Noche" : "Día");
            if (bloqueHorario === "Noche") resultado.noche++;
            else resultado.dia++;

        }


        if (horario.doblete) {

            resultado.dobletes++;

        }


        if (

            horario.estado ===

            "descanso"

        ) {

            resultado.descansos++;

        }


        if (

            horario.estado ===

            "permiso"

        ) {

            resultado.permisos++;

        }


        if (

            horario.estado ===

            "falta"

        ) {

            resultado.faltas++;

        }


        if (

            horario.estado ===

            "vacaciones"

        ) {

            resultado.vacaciones++;

        }


        if (

            horario.estado ===

            "suspensión"

        ) {

            resultado.suspensiones++;

        }


        if (

            horario.estado ===

            "incapacidad"

        ) {

            resultado.incapacidades++;

        }


        if (

            horario.tipo ===

            "apoyo"

        ) {

            resultado.apoyos++;

        }

    });


    return resultado;

}


/* =========================================================
   OBTENER RESUMEN DE UNA SEMANA
========================================================= */

function obtenerResumenSemana(fechaInicio) {

    const resultado = [];

    const inicio = new Date(

        `${fechaInicio}T00:00:00`

    );


    for (let i = 0; i < 7; i++) {

        const fecha = new Date(inicio);

        fecha.setDate(

            inicio.getDate() + i

        );

        const fechaTexto =

            formatearFechaISO(fecha);


        resultado.push({

            fecha: fechaTexto,

            ...contarTrabajadoresDelDia(

                fechaTexto

            )

        });

    }


    return resultado;

}


/* =========================================================
   FECHA ISO
========================================================= */

function formatearFechaISO(fecha) {

    const year = fecha.getFullYear();

    const month = String(

        fecha.getMonth() + 1

    ).padStart(2, "0");

    const day = String(

        fecha.getDate()

    ).padStart(2, "0");


    return `${year}-${month}-${day}`;

}

function obtenerAlertasPlanificacion(fecha) {
    const alertas = [];
    const trabajadores = obtenerTrabajadores().filter(trabajador => trabajador.estado === "activo");
    const sedes = obtenerSedes().filter(sede => sede.estado === "activo");
    const turnos = obtenerTurnos().filter(turno => turno.estado === "activo");
    const limiteDescansos = Number(obtenerDatos().configuracion?.limiteDescansosPorTurno || 3);

    sedes.forEach(sede => {
        turnos.forEach(turno => {
            const grupo = trabajadores.filter(trabajador => Number(trabajador.sedeId) === Number(sede.id) && Number(trabajador.turnoId) === Number(turno.id));
            const descansos = grupo.filter(trabajador => obtenerHorarioReal(trabajador.id, fecha)?.estado === "descanso").length;
            if (descansos > limiteDescansos) alertas.push({ tipo: "descansos", nivel: "warning", texto: `${sede.nombre} · ${turno.nombre}: ${descansos} descansos, supera el límite de ${limiteDescansos}.` });

            const porArea = {};
            grupo.forEach(trabajador => {
                const horario = obtenerHorarioReal(trabajador.id, fecha);
                if (horario?.estado === "trabaja") porArea[trabajador.areaId] = (porArea[trabajador.areaId] || 0) + 1;
            });
            obtenerColeccion("areas").forEach(area => {
                const minimo = Number(sede.minimosPorArea?.[area.id] || 0);
                const presentes = porArea[area.id] || 0;
                if (minimo > 0 && presentes < minimo) alertas.push({ tipo: "minimo", nivel: "danger", texto: `${sede.nombre} · ${turno.nombre} · ${area.nombre}: faltan ${minimo - presentes} personas.` });
            });
        });
    });
    return alertas;

}

let planningState = {
    idProgramacion: null,
    estado: "Borrador",
    asignaciones: [],
};

function planningSedeId() {
    const scope = window.AGENDA_SCOPE || {};
    if (scope.role !== "admin_general" && scope.sedeId) return Number(scope.sedeId);
    return Number(document.querySelector("#agendaSedeFilter")?.value || scope.sedeId || 0);
}

function planningTurnoId() {
    const scope = window.AGENDA_SCOPE || {};
    return scope.turnoId || null;
}

function planningDates() {
    const startInput = document.querySelector("#planningStart");
    const endInput = document.querySelector("#planningEnd");
    const start = new Date(`${startInput?.value || formatearFechaISO(new Date())}T00:00:00`);
    if (Number.isNaNaN(start.getTime())) return [];
    const end = new Date(`${endInput?.value || formatearFechaISO(new Date(start.getTime() + 6 * 86400000))}T00:00:00`);
    const dates = [];
    for (let cursor = new Date(start); cursor <= end; cursor.setDate(cursor.getDate() + 1)) {
        dates.push(formatearFechaISO(cursor));
    }
    return dates;
}

function planningMinutes(value) {
    const match = /^([01]?\d|2[0-3]):([0-5]\d)$/.exec(String(value || ""));
    return match ? (Number(match[1]) * 60 + Number(match[2])) : null;
}

function planningHours() {
    const totals = {};
    planningState.asignaciones.forEach(row => {
        if (!row.id_ficha || row.es_turno_abierto) return;
        const start = planningMinutes(row.hora_entrada);
        let end = planningMinutes(row.hora_salida);
        if (start == null || end == null) return;
        if (end <= start) end += 1440;
        const week = row.fecha ? row.fecha.slice(0, 10) : "";
        totals[row.id_ficha] = (totals[row.id_ficha] || 0) + ((end - start) / 60);
    });
    return totals;
}

function renderPlanningLiveHours() {
    const container = document.querySelector("#planningLiveHours");
    if (!container) return;
    const totals = planningHours();
    container.replaceChildren();
    obtenerTrabajadores().forEach(worker => {
        const fichaId = Number(worker.id);
        const hours = totals[fichaId] || 0;
        const badge = document.createElement("span");
        badge.textContent = `${worker.nombre || ""} ${worker.apellido || ""}: ${hours.toFixed(1)} h / 48 h`;
        if (hours > 48) badge.style.borderColor = "var(--p29-danger)";
        container.appendChild(badge);
    });
}

function renderPlanningMatrix() {
    const head = document.querySelector("#planningMatrixHead");
    const body = document.querySelector("#planningMatrixBody");
    if (!head || !body) return;
    const dates = planningDates();
    head.innerHTML = "<tr><th>Trabajador</th>" + dates.map(date => `<th>${escaparHTML(date)}</th>`).join("") + "</tr>";
    body.replaceChildren();

    obtenerTrabajadores().filter(worker => !planningSedeId() || Number(worker.sedeId) === planningSedeId()).forEach(worker => {
        const tr = document.createElement("tr");
        tr.innerHTML = `<td>${escaparHTML(nombreCompleto(worker))}<br><small>${escaparHTML(worker.estado || "activo")}</small></td>`;
        dates.forEach(date => {
            const assignment = planningState.asignaciones.find(row =>
                (String(row.id_ficha) === String(worker.id) || (worker.dni && row.dni === worker.dni))
                && row.fecha === date
            );
            const td = document.createElement("td");
            td.className = "planning-cell";
            const input = document.createElement("input");
            input.type = "text";
            input.placeholder = "08:00-17:00";
            input.value = assignment ? `${assignment.hora_entrada}-${assignment.hora_salida}` : "";
            input.dataset.worker = String(worker.id);
            input.dataset.date = date;
            input.addEventListener("input", () => {
                const match = /^([0-2]\d:[0-5]\d)\-([0-2]\d:[0-5]\d)$/.exec(input.value.trim());
                const existingIndex = planningState.asignaciones.findIndex(row =>
                    (String(row.id_ficha) === String(worker.id) || (worker.dni && row.dni === worker.dni))
                    && row.fecha === date
                );
                if (!match) {
                    if (existingIndex >= 0 && !input.value.trim()) planningState.asignaciones.splice(existingIndex, 1);
                    renderPlanningLiveHours();
                    return;
                }
                const assignmentData = {
                    id_ficha: worker.id,
                    id_sede: planningSedeId(),
                    id_turno: planningTurnoId(),
                    fecha: date,
                    hora_entrada: match[1],
                    hora_salida: match[2],
                    es_turno_abierto: false,
                };
                if (existingIndex >= 0) planningState.asignaciones[existingIndex] = assignmentData;
                else planningState.asignaciones.push(assignmentData);
                renderPlanningLiveHours();
            });
            td.appendChild(input);
            tr.appendChild(td);
        });
        body.appendChild(tr);
    });
}

async function planningRequest(url, options = {}) {
    const response = await fetch(url, options);
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw Object.assign(new Error(data.message || data.error || "No se pudo completar la acción"), data);
    return data;
}

async function planningLoad() {
    try {
        const data = await planningRequest("/api/horarios/programaciones");
        const latest = (data.programaciones || [])[0];
        if (latest) {
            planningState = { idProgramacion: latest.id_programacion, estado: latest.estado, asignaciones: latest.asignaciones || [] };
            document.querySelector("#planningStatus").textContent = latest.estado;
            document.querySelector("#planningStart").value = latest.fecha_inicio;
            document.querySelector("#planningEnd").value = latest.fecha_fin;
        } else {
            const start = formatearFechaISO(new Date());
            document.querySelector("#planningStart").value = start;
            document.querySelector("#planningEnd").value = formatearFechaISO(new Date(Date.now() + 6 * 86400000));
        }
        renderPlanningMatrix();
        renderPlanningLiveHours();
    } catch (error) {
        console.error(error);
    }
}

async function planningSave() {
    const payload = {
        id_sede: planningSedeId(),
        id_turno: planningTurnoId(),
        fecha_inicio: document.querySelector("#planningStart").value,
        fecha_fin: document.querySelector("#planningEnd").value,
        asignaciones: planningState.asignaciones,
    };
    if (planningState.idProgramacion) payload.id_programacion = planningState.idProgramacion;
    try {
        const data = await planningRequest("/api/horarios/programaciones", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(payload),
        });
        planningState.idProgramacion = data.programacion.id_programacion;
        planningState.estado = data.programacion.estado;
        document.querySelector("#planningStatus").textContent = data.programacion.estado;
        mostrarNotificacionHorarios("Programación guardada", "success");
    } catch (error) {
        mostrarNotificacionHorarios(error.message || "No se pudo guardar", "error");
    }
}

async function planningAction(action) {
    if (!planningState.idProgramacion) await planningSave();
    try {
        const data = await planningRequest(`/api/horarios/programaciones/${planningState.idProgramacion}/${action}`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({}),
        });
        planningState.estado = data.programacion.estado;
        document.querySelector("#planningStatus").textContent = data.programacion.estado;
        mostrarNotificacionHorarios(action === "publicar" ? "Programación publicada" : "Programación enviada a revisión", "success");
    } catch (error) {
        const blockers = error.blockers || [];
        const container = document.querySelector("#planningAlerts");
        container.replaceChildren();
        blockers.forEach(blocker => {
            const badge = document.createElement("span");
            badge.className = "planning-alert-warning";
            badge.textContent = blocker.message;
            container.appendChild(badge);
        });
        mostrarNotificacionHorarios(error.message || "La publicación fue bloqueada", "error");
    }
}

function planningCopyWeek() {
    const dates = planningDates();
    if (dates.length < 7) {
        mostrarNotificacionHorarios("Selecciona al menos una semana", "error");
        return;
    }
    const sourceDays = dates.slice(0, 7);
    const copied = [];
    sourceDays.forEach(date => {
        planningState.asignaciones.filter(row => row.fecha === date).forEach(row => {
            const next = new Date(`${date}T00:00:00`);
            next.setDate(next.getDate() + 7);
            copied.push({ ...row, fecha: formatearFechaISO(next) });
        });
    });
    planningState.asignaciones = planningState.asignaciones.concat(copied);
    renderPlanningMatrix();
    renderPlanningLiveHours();
    mostrarNotificacionHorarios("Semana anterior copiada a los siguientes 7 días", "success");
}

function planningRotateRest() {
    const rows = planningState.asignaciones.filter(row => row.id_ficha);
    const ids = [...new Set(rows.map(row => row.id_ficha))];
    if (ids.length < 2) return;
    const pivot = ids.shift();
    ids.push(pivot);
    rows.forEach((row, index) => row.id_ficha = ids[index % ids.length]);
    renderPlanningMatrix();
    renderPlanningLiveHours();
    mostrarNotificacionHorarios("Descansos rotados", "success");
}

function planningAddOpenShift() {
    const date = planningDates()[0];
    if (!date) return;
    planningState.asignaciones.push({
        id_ficha: null,
        id_sede: planningSedeId(),
        id_turno: planningTurnoId(),
        fecha: date,
        hora_entrada: "08:00",
        hora_salida: "17:00",
        es_turno_abierto: true,
    });
    renderPlanningMatrix();
    renderPlanningLiveHours();
    mostrarNotificacionHorarios("Turno abierto agregado", "success");
}

function inicializarProgramacionHorario() {
    const card = document.querySelector("#planningProgrammingCard");
    if (!card) return;
    document.querySelector("#btnPlanningSave")?.addEventListener("click", planningSave);
    document.querySelector("#btnPlanningReview")?.addEventListener("click", () => planningAction("revisar"));
    document.querySelector("#btnPlanningPublish")?.addEventListener("click", () => planningAction("publicar"));
    document.querySelector("#btnPlanningCopy")?.addEventListener("click", planningCopyWeek);
    document.querySelector("#btnPlanningRotate")?.addEventListener("click", planningRotateRest);
    document.querySelector("#btnPlanningOpen")?.addEventListener("click", planningAddOpenShift);
    document.querySelector("#planningStart")?.addEventListener("change", renderPlanningMatrix);
    document.querySelector("#planningEnd")?.addEventListener("change", renderPlanningMatrix);
    planningLoad();
}