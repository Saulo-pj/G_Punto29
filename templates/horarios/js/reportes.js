/* Exportacion de reportes sin acoplar la persistencia a la interfaz. */

function escaparCSV(valor) {
    if (/^[\s]*[=+@-]/.test(String(valor ?? ''))) valor = "'" + valor;
    return `"${String(valor ?? "").replace(/"/g, '""')}"`;
}

function exportarCSV(nombre, columnas, filas) {
    const contenido = [columnas, ...filas].map(fila => fila.map(escaparCSV).join(",")).join("\n");
    const enlace = document.createElement("a");
    enlace.href = URL.createObjectURL(new Blob(["\ufeff" + contenido], { type: "text/csv;charset=utf-8" }));
    enlace.download = `${nombre}-${new Date().toISOString().slice(0, 10)}.csv`;
    enlace.click();
    URL.revokeObjectURL(enlace.href);
}

function turnoKeyAsistenciaExport(turnoId) {
    if (typeof obtenerTurnoKeyAsistencia === "function") return obtenerTurnoKeyAsistencia(turnoId);
    const turno = typeof obtenerTurno === "function" ? obtenerTurno(turnoId) : null;
    return String(turno?.id_global || turnoId || "ALL").toUpperCase();
}

async function exportarAsistenciaExcel(fecha = "") {
    const boton = document.querySelector("#exportAttendance");
    const fechaRef = fecha || document.querySelector("#attendanceDate")?.value || formatearFechaISO(new Date());
    const sedeId = Number(document.querySelector("#attendanceSedeFilter")?.value || window.AGENDA_SCOPE?.sedeId || 0);
    const turnoRaw = document.querySelector("#attendanceTurnoFilter")?.value || "";
    const notificar = (message, tipo) => {
        if (typeof mostrarNotificacionHorarios === "function") mostrarNotificacionHorarios(message, tipo);
    };
    if (!sedeId) {
        notificar("Selecciona una sede antes de exportar la asistencia.", "warning");
        return;
    }
    const params = new URLSearchParams({ fecha: fechaRef, id_sede: String(sedeId) });
    if (turnoRaw) params.set("id_turno", turnoKeyAsistenciaExport(turnoRaw));
    if (boton) boton.disabled = true;
    try {
        const response = await fetch(`/api/asistencia/exportar?${params.toString()}`, { credentials: "same-origin" });
        if (!response.ok || response.redirected) {
            let message = "No se pudo exportar la asistencia a Excel.";
            try {
                const data = await response.json();
                if (data?.message) message = data.message;
            } catch (_) { /* respuesta no JSON (sesión vencida o error de servidor) */ }
            throw new Error(message);
        }
        const blob = await response.blob();
        const enlace = document.createElement("a");
        enlace.href = URL.createObjectURL(blob);
        enlace.download = `asistencia_${fechaRef}.xlsx`;
        document.body.appendChild(enlace);
        enlace.click();
        enlace.remove();
        URL.revokeObjectURL(enlace.href);
        notificar("Asistencia exportada a Excel correctamente.", "success");
    } catch (error) {
        notificar(error.message || "No se pudo exportar la asistencia a Excel.", "error");
    } finally {
        if (boton) boton.disabled = false;
    }
}

/* Alias de compatibilidad para pestañas que mantienen el bundle anterior en caché. */
function exportarAsistenciaCSV(fecha = "") {
    return exportarAsistenciaExcel(fecha);
}
