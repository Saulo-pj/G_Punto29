/* =========================================================
   CALENDARIO
========================================================= */

let fechaCalendario = new Date();

let modoCalendario = "mes";

let agendaTurnoSeleccionado = "all";

function obtenerFiltroAgenda() {
    const sedeId = Number(document.querySelector("#agendaSedeFilter")?.value || 0);
    if (!agendaTurnoSeleccionado || agendaTurnoSeleccionado === "all") {
        return { sedeId, turnoId: 0, turnoFiltro: "all" };
    }
    const filtro = agendaTurnoSeleccionado;
    const bloque = filtro === "night" ? "Noche" : "Día";
    const todos = obtenerTurnos();
    const activos = todos.filter(turno => (turno.estado || "activo") !== "inactivo");
    const deBloque = activos.filter(turno => obtenerBloqueTurno(turno) === bloque);
    const canonico = deBloque.find(turno => esTurnoCanonico(turno))
        || todos.find(turno => esTurnoCanonico(turno) && obtenerBloqueTurno(turno) === bloque);
    const turno = canonico || deBloque[0] || null;
    return { sedeId, turnoId: turno?.id || 0, turnoFiltro: filtro };
}

function obtenerTrabajadoresAgendaDelDia(fecha) {
    const filtro = obtenerFiltroAgenda();
    return obtenerTrabajadoresDelDia(fecha).filter(item => {
        const horario = item.horario;
        const area = document.querySelector("#filterArea")?.value;
        const search = document.querySelector("#searchWorker")?.value.trim().toLowerCase();
        if (area && area !== "all" && String(item.trabajador.areaId) !== area) return false;
        if (search && !nombreCompleto(item.trabajador).toLowerCase().includes(search)) return false;
        const coincideTurno = filtro.turnoFiltro && filtro.turnoFiltro !== "all"
            ? horarioPerteneceFiltroAgenda(horario, filtro.turnoFiltro)
            : (!filtro.turnoId || Number(horario.turnoId) === Number(filtro.turnoId));
        return (!filtro.sedeId || Number(horario.sedeId) === filtro.sedeId) && coincideTurno;
    });
}

function contarTrabajadoresAgendaDelDia(fecha) {
    const filtro = obtenerFiltroAgenda();
    const resumen = { total: 0, dia: 0, noche: 0, dobletes: 0, apoyos: 0, permisos: 0, faltas: 0, vacaciones: 0 };
    obtenerTrabajadoresAgendaDelDia(fecha).forEach(item => {
        const horario = item.horario;
        if (horario.estado === "trabaja") {
            resumen.total++;
            if (obtenerBloqueHorario(horario) === "Noche") resumen.noche++;
            else resumen.dia++;
        }
        if (horario.doblete) resumen.dobletes++;
        if (horario.tipo === "apoyo") resumen.apoyos++;
        if (horario.estado === "permiso") resumen.permisos++;
        if (horario.estado === "falta") resumen.faltas++;
        if (horario.estado === "vacaciones") resumen.vacaciones++;
    });
    return resumen;
}


/* =========================================================
   NOMBRES
========================================================= */

const NOMBRES_MESES = [

    "Enero",
    "Febrero",
    "Marzo",
    "Abril",
    "Mayo",
    "Junio",
    "Julio",
    "Agosto",
    "Septiembre",
    "Octubre",
    "Noviembre",
    "Diciembre"

];

const NOMBRES_DIAS = [

    "Domingo",
    "Lunes",
    "Martes",
    "Miércoles",
    "Jueves",
    "Viernes",
    "Sábado"

];


/* =========================================================
   CAMBIAR MES
========================================================= */

function cambiarMes(cantidad) {

    if (modoCalendario === "semana") { fechaCalendario.setDate(fechaCalendario.getDate() + cantidad * 7); renderizarCalendario(); return; }
    if (modoCalendario === "quincena") {
        const segunda = fechaCalendario.getDate() >= 16;
        if (cantidad > 0) fechaCalendario = segunda ? new Date(fechaCalendario.getFullYear(), fechaCalendario.getMonth() + 1, 1) : new Date(fechaCalendario.getFullYear(), fechaCalendario.getMonth(), 16);
        else fechaCalendario = segunda ? new Date(fechaCalendario.getFullYear(), fechaCalendario.getMonth(), 1) : new Date(fechaCalendario.getFullYear(), fechaCalendario.getMonth() - 1, 16);
        renderizarCalendario(); return;
    }
    fechaCalendario.setDate(1);
    fechaCalendario.setMonth(

        fechaCalendario.getMonth() +

        cantidad

    );

    renderizarCalendario();

}


/* =========================================================
   IR A HOY
========================================================= */

function irAHoy() {

    fechaCalendario = new Date();

    renderizarCalendario();

}


/* =========================================================
   OBTENER DÍAS DEL MES
========================================================= */

function obtenerDiasMes(

    year,

    month

) {

    const primerDia = new Date(

        year,

        month,

        1

    );

    const ultimoDia = new Date(

        year,

        month + 1,

        0

    );


    return {

        diasMes: ultimoDia.getDate(),

        primerDiaSemana:

            (primerDia.getDay() + 6) % 7,

        diasAnterior:

            new Date(

                year,

                month,

                0

            ).getDate()

    };

}


/* =========================================================
   RENDER CALENDARIO
========================================================= */

function renderizarCalendario() {

    if (modoCalendario === "semana" || modoCalendario === "quincena") {

        renderizarSemana();

        return;

    }


    const contenedor =

        document.querySelector(

            "#calendarGrid"

        );

    if (!contenedor) return;


    const year =

        fechaCalendario.getFullYear();

    const month =

        fechaCalendario.getMonth();


    const datos =

        obtenerDiasMes(

            year,

            month

        );


    const totalCeldas = 42;

    let html = "";


    for (

        let i = 0;

        i < totalCeldas;

        i++

    ) {

        let numeroDia;

        let mesDia = month;

        let yearDia = year;

        let clase = "";


        if (

            i <

            datos.primerDiaSemana

        ) {

            numeroDia =

                datos.diasAnterior -

                datos.primerDiaSemana +

                i +

                1;

            mesDia--;

            clase = "other-month";

        }

        else if (

            i >=

            datos.primerDiaSemana +

            datos.diasMes

        ) {

            numeroDia =

                i -

                datos.primerDiaSemana -

                datos.diasMes +

                1;

            mesDia++;

            clase = "other-month";

        }

        else {

            numeroDia =

                i -

                datos.primerDiaSemana +

                1;

        }


        const fecha = new Date(

            yearDia,

            mesDia,

            numeroDia

        );


        const fechaISO =

            formatearFechaISO(

                fecha

            );


        const hoy =

            formatearFechaISO(

                new Date()

            );


        if (fechaISO === hoy) {

            clase += " today";

        }


        const resumen =

            contarTrabajadoresAgendaDelDia(

                fechaISO

            );


        html += `

            <div

                class="calendar-day ${escaparHTML(clase)}"

                data-fecha="${fechaISO}"

                onclick="abrirDetalleDia('${fechaISO}')"

            >

                <div class="day-number">

                    ${numeroDia}

                </div>


                <div class="day-worker-count">

                    <i class="fa-solid fa-users"></i>

                    <span>

                        ${resumen.total}

                        trabajadores

                    </span>

                </div>


                <div class="day-mini-stats">

                    <span class="mini-stat day">

                        D ${resumen.dia}

                    </span>


                    <span class="mini-stat night">

                        N ${resumen.noche}

                    </span>


                    ${

                        resumen.dobletes

                            ? `

                            <span class="mini-stat double">

                                +${resumen.dobletes}

                            </span>

                            `

                            : ""

                    }

                </div>


                <div class="day-events">

                    ${

                        resumen.apoyos

                            ? `

                            <div class="day-event support">

                                ${resumen.apoyos}

                                apoyo(s)

                            </div>

                            `

                            : ""

                    }


                    ${

                        resumen.permisos

                            ? `

                            <div class="day-event permission">

                                ${resumen.permisos}

                                permiso(s)

                            </div>

                            `

                            : ""

                    }


                    ${

                        resumen.vacaciones

                            ? `

                            <div class="day-event vacation">

                                ${resumen.vacaciones}

                                vacaciones

                            </div>

                            `

                            : ""

                    }


                    ${

                        resumen.faltas

                            ? `

                            <div class="day-event absence">

                                ${resumen.faltas}

                                falta(s)

                            </div>

                            `

                            : ""

                    }

                </div>

            </div>

        `;

    }


    contenedor.innerHTML = html;


    actualizarTituloCalendario();

}


/* =========================================================
   TITULO
========================================================= */

function actualizarTituloCalendario() {

    const elemento =

        document.querySelector(

            "#calendarMonth"

        );


    if (!elemento) return;


    elemento.textContent =

        `${NOMBRES_MESES[

            fechaCalendario.getMonth()

        ]} ${

            fechaCalendario.getFullYear()

        }`;

}


/* =========================================================
   CAMBIAR MODO
========================================================= */

function cambiarModoCalendario(modo) {

    modoCalendario = modo;

    document.querySelector("#monthlyCalendar")?.classList.toggle("hidden", modo !== "mes");
    document.querySelector("#weeklyCalendar")?.classList.toggle("hidden", modo === "mes");
    document.querySelector("#btnMonthView")?.classList.toggle("active", modo === "mes");
    document.querySelector("#btnWeekView")?.classList.toggle("active", modo === "semana");
    document.querySelector("#btnFortnightView")?.classList.toggle("active", modo === "quincena");

    if (modo === "mes") actualizarTituloCalendario();
    renderizarCalendario();

}


/* =========================================================
   SEMANA ACTUAL
========================================================= */

function obtenerInicioSemana(fecha) {

    const nuevaFecha = new Date(fecha);

    const dia = nuevaFecha.getDay();

    const diferencia =

        dia === 0

            ? -6

            : 1 - dia;


    nuevaFecha.setDate(

        nuevaFecha.getDate() +

        diferencia

    );


    return nuevaFecha;

}


/* =========================================================
   RENDER SEMANA
========================================================= */

function renderizarSemana() { return renderizarAgendaMatriz(); }

function crearCeldaSemanal(

    horario,

    fecha

) {

    if (!horario) {

        return `

            <div class="week-day-cell">

                -

            </div>

        `;

    }


    let contenido = "";
    const estadoVisual = obtenerEstadoVisualAgenda(horario);


    if (estadoVisual === "doblete") {
        contenido = `
            <div class="week-shift double">DOBLETE · ${escaparHTML(horario.doblete.turno)}</div>
        `;
    } else if (estadoVisual === "apoyo") {
        contenido = `
            <div class="week-shift support">APOYO · ${escaparHTML(horario.turno)}</div>
        `;
    } else if (estadoVisual === "cambio_turno") {
        contenido = `
            <div class="week-shift change-turn">CAMBIO · ${escaparHTML(horario.turno)}</div>
        `;
    } else if (estadoVisual === "descanso") {

        contenido = `

            <div class="week-shift rest">

                DESCANSO

            </div>

        `;

    }

    else if (estadoVisual !== "trabaja") {

        contenido = `

            <div class="week-shift ${

                horario.estado ===

                "permiso"

                    ? "permission"

                    : horario.estado ===

                      "vacaciones"

                        ? "vacation"

                        : "absence"

            }">

                ${escaparHTML(estadoVisual.toUpperCase())}

            </div>

        `;

    }

    else {

        const clase = obtenerBloqueHorario(horario) === "Noche" ? "night" : "day";


        contenido = `

            <div class="week-shift ${escaparHTML(clase)}">

                ${escaparHTML(horario.turno)}

                ·

                ${escaparHTML(horario.horaInicio)}

                -

                ${escaparHTML(horario.horaFin)}

            </div>

        `;

    }


    return `

        <div

            class="week-day-cell"

            onclick="abrirDetalleDia('${fecha}')"

        >

            ${contenido}

            <div class="week-location">

                ${escaparHTML(horario.sede || "")}

            </div>

        </div>

    `;

}


/* =========================================================
   TITULO SEMANAL
========================================================= */

function actualizarTituloSemana(inicio) {

    const elemento =

        document.querySelector(

            "#calendarMonth"

        );


    if (!elemento) return;


    const fin = new Date(inicio);

    fin.setDate(

        inicio.getDate() + 6

    );


    elemento.textContent =

        `${inicio.getDate()} ${

            NOMBRES_MESES[

                inicio.getMonth()

            ]

        } -

        ${fin.getDate()} ${

            NOMBRES_MESES[

                fin.getMonth()

            ]

        } ${fin.getFullYear()}`;

}


/* =========================================================
   DETALLE DEL DÍA
========================================================= */

function abrirDetalleDia(fecha) {

    if (

        typeof window

            .abrirModalDetalleDia ===

        "function"

    ) {

        window.abrirModalDetalleDia(

            fecha

        );

        return;

    }


    console.log(

        "Detalle del día:",

        fecha

    );

}


/* =========================================================
   INICIO
========================================================= */
