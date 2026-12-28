# Auditoría técnica de Gestión de Personal y Horarios

Fecha: 26 de diciembre de 2026. Código base: commit `10962bcf93059b02a8f055e90d69a76dd2c61e65`. El árbol de trabajo no tenía cambios al iniciar la investigación.

## Alcance, evidencia y límites

Este documento describe la implementación encontrada en el repositorio, no una especificación deseada. Se revisaron las rutas del módulo, modelos, autorización, inicialización, formularios, funciones de dominio, calendarios, asistencia, importaciones, exportaciones y estilos. Las referencias `archivo:línea` señalan el comienzo de la función o bloque correspondiente. Los archivos de aplicación no se modificaron.

Se ejecutaron 16 comprobaciones aisladas con Node.js v26.13.1 sobre las funciones JavaScript originales. El programa reproducible es [auditoria_horarios_comprobaciones.cjs](auditoria_horarios_comprobaciones.cjs). Sustituye DOM, almacenamiento, temporizadores y red por objetos en memoria: no accede a una cuenta, no envía solicitudes reales y no modifica la base de datos.

No se inspeccionaron registros reales ni una sesión de producción. Por ello no se afirma cuántos trabajadores, roles personalizados o sedes existen actualmente en la instalación, ni que ya haya ocurrido pérdida de datos. Los defectos del backend señalados se sustentan en sus ramas de código; no se ejecutaron pruebas HTTP contra Flask. El comando `python` no está disponible en esta sesión. Las observaciones de estilos se basan en selectores y cascada, sin verificación visual en navegador.

La búsqueda en `tests/` no encontró referencias a `horarios`, `agenda`, `Asistencia` o `calcularTardanza`. Esto acredita ausencia de cobertura explícita localizada con esos términos, no que ninguna prueba general pudiera afectar indirectamente al módulo.

## 1. Arquitectura y estructura

### 1.1. Flujo real de datos

El módulo es una pantalla Jinja de Flask con navegación interna y JavaScript global. No utiliza un calendario externo como FullCalendar, ni componentes React/Vue. No existe un endpoint específico por permiso, marcación o excepción: el navegador ejecuta esas operaciones y envía colecciones JSON completas.

```mermaid
flowchart TD
    A[GET /horarios: Flask y Jinja] --> B[agenda.html y scripts globales]
    B --> C[GET catalogos: sedes y turnos SQL]
    B --> D[GET datos: JSON de agenda]
    D --> E[localStorage del navegador]
    E --> F[Reglas JS y renderizado]
    F --> G[actualizarColeccion]
    G --> E
    G --> H[PUT datos: último parche diferido]
    H --> I[AgendaPersistencia: una fila, id 1]
    F --> J[POST auditoria]
    J --> K[AgendaAuditoria]
    H --> K
    E --> L[CSV en navegador]
    I --> M[XLSX mediante openpyxl]
```

Inicio concreto, en `templates/horarios/js/app.js:27`:

1. `cargarCatalogosHorarios()` solicita `/api/horarios/catalogos`.
2. Para usuarios locales convierte el identificador global de turno, por ejemplo `MANANA`, a su identificador numérico de agenda, `1`.
3. `sincronizarAgendaConServidor()` solicita `/api/horarios/datos`.
4. Si existe documento remoto, lo normaliza y **reemplaza** la copia de `localStorage`.
5. Si no existe, crea colecciones vacías con catálogos globales y hace un PUT inicial. No migra realmente la copia local anterior, a pesar del texto de error sobre migración.
6. Inicializa botones, filtros y modales; renderiza; aplica alcance y perfil.
7. Si la carga falla, el `catch` registra el error en consola y continúa inicializando con los datos locales disponibles.

`calendario.js:1098` añade además un listener `DOMContentLoaded` que renderiza antes de completar la inicialización asíncrona principal. Puede producir una representación inicial con datos anteriores que luego se sustituye.

### 1.2. Rutas y contratos

Todas las siguientes rutas tienen `@login_required`. El control CSRF global también aplica a POST y PUT.

| Método y ruta | Función y evidencia | Comportamiento y autorización específica |
|---|---|---|
| GET `/horarios` | `app.py:4859`, `horarios` | Exige `can_view('horarios')`; renderiza `agenda.html` con vistas autorizadas, rol, sede y turno efectivos. Si no tiene acceso, redirección de prohibición. |
| GET `/horarios/<path:filename>` | `app.py:4866`, `horarios_asset` | Sirve archivos de `templates/horarios` mediante `send_from_directory`, también con permiso de lectura. |
| GET `/api/horarios/catalogos` | `app.py:4873`, `horarios_catalogos` | Lectura; combina sedes y turnos globales con configuraciones guardadas en el JSON. No restringe el catálogo a la sede local. |
| POST `/api/horarios/auditoria` | `app.py:4932`, `horarios_auditoria` | Exige escritura `insert`; inserta una auditoría con usuario de sesión. `accion` y `entidad` se recortan a 40 caracteres; guarda el cuerpo como JSON. |
| GET `/api/horarios/datos` | `app.py:4942`, `horarios_datos` | Lectura; devuelve `{exists, datos}`. Para usuarios no generales filtra trabajadores, permisos, excepciones y asistencias. |
| PUT `/api/horarios/datos` | misma función | Exige escritura `update`; acepta documento parcial de colecciones o `{patch: {coleccion: valor}}`, exactamente una colección en la segunda modalidad. Guarda el documento entero en la fila 1 y añade auditoría de sincronización. |
| GET `/api/horarios/exportar-trabajadores` | `app.py:5013` | Lectura; Excel de trabajadores persistidos. General: todos; otros: sede y turno base. |
| GET `/api/horarios/molde-trabajadores` | `app.py:5042` | Escritura `update`; Excel vacío con cabeceras y hoja de ayuda de catálogos. No exige rol general en el servidor. |
| POST `/api/horarios/importar-trabajadores` | `app.py:5068` | Escritura `update` **y** `admin_general`; multipart con campo `archivo`; importa/actualiza por DNI. |
| GET `/api/horarios/trabajadores` | `app.py:5147` | Lectura; devuelve exclusivamente `id`, `nombre` completo y `dni`; general todos, otros sede/turno base. |

No hay rutas específicas para aprobar permisos, rechazar apoyos, eliminar marcaciones, copiar semanas, liquidar pagos o exportar PDF. La eliminación lógica de elementos se puede expresar reemplazando su colección por PUT; no se utiliza un método DELETE del módulo.

### 1.3. Archivos y responsabilidades

| Archivo | Responsabilidad real |
|---|---|
| `app.py:4859` | Toda la interfaz HTTP de agenda, filtrado de alcance, validación estructural, persistencia, auditoría SQL y Excel. |
| `database.py:632` | Modelos `AgendaAuditoria` y `AgendaPersistencia`. |
| `database.py:18`, `:27`, `:33`, `:94`, `:140` | Sede, rol, permiso por rol, turno y usuario usados por catálogos y autorización. |
| `models.py:1` | Reexporta `database`; no contiene un segundo esquema de personal. |
| `database_config.py:1`, `app.py:2452` | Selección de motor; SQLite local por defecto y PostgreSQL requerido en producción según configuración de aplicación. No se comprobó qué motor está ejecutándose. |
| `user_management.py:13` | Etiquetas de roles; turnos canónicos; cambios de alcance por sesión autorizados. |
| `operational.py:135` | Administración de roles y matriz lectura/escritura del módulo desde `/admin/permisos`. |
| `templates/base.html:17` | Contexto global de sesión, token CSRF, carga de JavaScript común y navegación autorizada. |
| `static/js/local-first.js:680` | Intercepta `fetch` del mismo origen para inyectar CSRF y contexto operativo, y renueva token ante rechazo CSRF. La cola duradera de operaciones no incluye agenda. |
| `templates/horarios/agenda.html` | Una página con dashboard, agenda, trabajadores, sedes, turnos, cargos/áreas, asistencia, reportes y modales. Contiene datos ilustrativos estáticos, estilos integrados y controles reales mezclados. |
| `templates/horarios/js/storage.js` | Carga remota, normalización, copia local, IDs, actualización de colecciones, sincronización diferida, historial y funciones JSON auxiliares. |
| `templates/horarios/js/trabajadores.js` | Obtención y alcance local de trabajadores, altas/ediciones, auxiliares de eliminación/cambios permanentes y búsqueda. |
| `templates/horarios/js/permisos.js` | Lista de tipos de ausencia y escritura de permisos y excepciones. |
| `templates/horarios/js/horarios.js` | Resuelve el horario efectivo por persona y fecha; aplica precedencias; estadísticas y alertas de cobertura. |
| `templates/horarios/js/asistencia.js` | Registro de marcaciones, cálculo de minutos, tardanzas, salida anticipada, extras y resúmenes. |
| `templates/horarios/js/calendario.js` | Calendario mensual de 42 celdas, semanal de 7 días, filtros efectivos de agenda y detalle diario. |
| `templates/horarios/js/app.js` | Orquestación y eventos, renderizado de tablas, perfiles, modales, editor de día, exportadores conectados a botones e importación Excel. |
| `templates/horarios/js/reportes.js` | Serializador CSV y exportación de asistencia filtrada. |
| `templates/horarios/data/datos.js` | Objeto `DATOS_INICIALES` ilustrativo. La inicialización normal actual no lo utiliza para llenar trabajadores; solo lo referencia el auxiliar de restauración. |
| `templates/horarios/css/style.css` | Componentes, modales, estados, leyendas, colores temporales; contiene redefiniciones posteriores de los mismos selectores. |
| `templates/horarios/css/calendario.css` | Cuadrículas mensual/semanal, etiquetas y colores de agenda. |
| `templates/horarios/css/responsive.css` | Adaptación de presentación a anchuras de pantalla. |
| `static/js/reportes.js:1` | **Otro archivo diferente**: usa trabajadores de agenda como sugerencias de responsable en mermas/incidencias. No exporta los reportes de horarios. |
| `requirements.txt` | Flask, Flask-SQLAlchemy, Flask-Login, psycopg y openpyxl, entre otras dependencias; sin versiones fijadas. |

### 1.4. Base de datos y esquema interno

**`agenda_persistencia`**, `database.py:644`:

| Columna | Definición |
|---|---|
| `id_agenda` | Integer, PK, default 1. Las rutas siempre consultan el ID 1. El esquema no impide otras filas, pero estas rutas no las usan. |
| `datos_json` | Text, obligatorio, default `'{}'`. No es una columna relacional por trabajador ni un JSON tipado en SQLAlchemy. |
| `actualizado_por` | String(50), FK a `usuarios.id_usuario`. |
| `actualizado_en` | DateTime con default y onupdate `datetime.utcnow`, obligatorio. |

**`agenda_auditoria`**, `database.py:632`:

`id_auditoria` Integer PK; `id_usuario` String(50) FK obligatoria; `accion` String(40) obligatoria; `entidad` String(40) obligatoria; `detalle_json` Text; `fecha_hora` DateTime UTC por defecto, obligatorio. Existe relación ORM `usuario`.

El documento interno contiene:

| Colección/campo | Estructura realmente usada |
|---|---|
| `trabajadores` | `id`, `nombre`, `apellido`, `dni`, `telefono`, `fechaNacimiento`, `fechaIngreso`, `direccion`, `emergenciaNumero`, `gradoProfesional`, `profesion`, `institucionEstudios`, `areaId`, `cargos` (array, UI espera principal), `otrosCargos` (array), `sedeId`, `turnoId`, `diaDescanso`, `estado`. |
| `areas` | `id`, `nombre`, `estado`. Son distintas del modelo SQL `Area`. |
| `cargos` | `id`, `nombre`, `areaId`, `estado`. No son roles de acceso. |
| `sedes` | `id`, `nombre`, `direccion`, `mesas`, `observaciones`, `minimosPorArea`, `estado`; algunos campos se normalizan con defaults. |
| `turnos` | `id`, opcional `id_global`, `nombre`, `horaInicio`, `horaFin`, `toleranciaMinutos`, `estado`. |
| `permisos` | `id`, `trabajadorId`, `fechaInicio`, `fechaFin`, `tipo`, `motivo`. No tiene estado de aprobación, goce ni horas. |
| `excepciones` | `id`, `trabajadorId`, `fecha`, `tipo`; según tipo, `estado`, `sedeId`, `turnoId`, `motivo`, `confirmado`, `confirmadoPor`, `confirmadoEn`. |
| `asistencias` | `id`, `trabajadorId`, `fecha`, `turnoId`, `horaProgramadaEntrada`, `horaProgramadaSalida`, `horaEntrada`, `horaSalida`, `tardanza`, `salidaAnticipada`, `horasTrabajadas`, `horasExtras`, `clasificacion:{estado,clase}`, `actualizadoEn`. No hay `sedeId` en los flujos normales de marcación. |
| `historial` | Esquema heterogéneo: eventos manuales con `valorAnterior/valorNuevo`, duplicados snake_case, o cambios permanentes con `datoAnterior/datoNuevo`, o eventos temporales mínimos. |
| `configuracion` | Defaults `limiteDescansosPorTurno:3`, `tardanzaLeveMaxima:15`; datos ilustrativos añaden empresa, sede/turno principal y `semanaInicio:1`. |

Los IDs internos se generan en el cliente como máximo existente más uno (`storage.js:278`). No hay restricciones SQL de DNI único, FK trabajador-permiso, FK cargo-área, unicidad de marcación o incompatibilidad horaria dentro de este JSON. Un trabajador de agenda tampoco tiene FK a `Usuario`: crear una ficha no crea una cuenta de acceso.

Los turnos globales canónicos son `MANANA`, `NOCHE`, `NA` (`user_management.py:41`); agenda excluye `NA` y mapea los otros a 1 y 2. Los horarios por defecto son 12:00–17:30 y 18:30–00:30. La función de catálogo contiene un cálculo numérico para otros IDs, pero `canonical_shifts()` solo devuelve los tres canónicos: esa rama no amplía por sí sola el catálogo actual.

### 1.5. Validación y escritura real

`_validar_datos_agenda`, `app.py:4894`, verifica únicamente:

- El documento es un diccionario.
- Las nueve colecciones conocidas son listas, si aparecen.
- `configuracion` es diccionario.
- Cada trabajador es diccionario, tiene ID verdadero y DNI no vacío al convertirlo a texto.
- `cargos` y `otrosCargos` son listas si aparecen.

No valida los elementos de permisos, asistencias, excepciones o historial; no comprueba formatos de hora, fechas, existencia de referencias, rangos, unicidad, estado permitido ni campos obligatorios de ficha distintos de ID/DNI.

El parche permite `areas`, `cargos`, `trabajadores`, `permisos`, `excepciones`, `asistencias`, `historial`, `configuracion`; **no permite `sedes` ni `turnos`**, aunque sus editores usan ese mecanismo. Un PUT no encapsulado en `patch` sí reconoce esas dos colecciones.

Cada PUT hace lectura-modificación-escritura del documento entero. No hay versión, ETag, comparación de revisión, bloqueo explícito de fila o resolución de conflictos. El commit contiene el cambio del documento y la auditoría de sincronización; no hace atómicas varias llamadas sucesivas del navegador.

## 2. Perfiles, roles y permisos

### 2.1. Roles existentes en código

`app.py:208` siembra siete nombres; `user_management.py:13` los presenta así:

| Identificador | Etiqueta | Lectura horarios por defecto | Escritura por defecto |
|---|---|---|---|
| `admin_general` | Administrador General | Sí, global | insert, update, delete |
| `admin_sala` | Administrador de Sede | Sí | insert, update |
| `admin_almacen` | Administrador de Producción | Sí | insert, update |
| `personal_prod` | Personal de Producción | No | No |
| `cajera` | Cajera | No | No |
| `bartender` | Bartender | No | No |
| `cocinero` | Cocinero | No | No |

No hay un rol literal `trabajador` ni autoservicio de marcación ligado a una ficha de personal. Se pueden crear roles adicionales en `/admin/permisos`, pero sus nombres efectivos requieren consultar la base instalada.

`Usuario.can_view`, `database.py:195`, concede acceso completo a `admin_general`; para otros consulta `PermisoRol` y, si existe fila del módulo, utiliza su booleano `lectura` en lugar del default. `can_write`, `:216`, exige primero lectura; una fila personalizada con `escritura=true` autoriza las acciones insert/update/delete. No hay un permiso independiente `approve`.

La matriz administrativa guarda `lectura = read or write` (`operational.py:181`). Los permisos personalizados pueden, por tanto, conceder horarios a cualquiera de los otros roles. La interfaz de agenda solo distingue general/no general y no recibe un indicador específico de solo lectura.

### 2.2. Matriz funcional y diferencias UI/servidor

| Operación | General | Admin sala/producción con defaults | Rol personalizado de solo lectura |
|---|---|---|---|
| Abrir módulo | Sí | Sí | Sí si lectura autorizada |
| Consultar personal | Todos | Alcance efectivo de sede y turno; detalles abajo | Mismo filtro no general |
| Ver catálogos de sedes/turnos | Todos | API devuelve todos; secciones sedes/turnos ocultas por CSS | Igual |
| Crear ficha desde UI | Sí | Botones de alta siguen conectados; el guardado genera ficha local, pero PATCH de IDs nuevos es rechazado | Puede ver controles; PUT rechazado |
| Editar ficha | Sí | Formulario conserva asignaciones y campos restringidos al editar; columna de acciones oculta por CSS; el backend no limita campos de un ID autorizado | PUT rechazado |
| Cambiar activo/inactivo | Selector de edición | Posible al llegar al editor; no permiso específico | PUT rechazado |
| Eliminar trabajador | Función auxiliar disponible; sin botón de borrado en tabla | Omisión en PATCH no elimina: backend fusiona con existentes | PUT rechazado |
| Registrar trabajo, falta, descanso, vacaciones | Sí | Controles diarios disponibles; PUT usa permiso update | Controles no bloqueados por capacidad; PUT rechazado |
| Apoyo, doblete, cambio temporal | Sí | Controles disponibles; se puede elegir destino fuera de sede | PUT rechazado |
| Confirmar apoyo | Botón si pendiente | Mismo botón; sin verificación específica de receptor en servidor | Cambio local posible, PUT rechazado |
| Cambiar asignación permanente | Botón en perfil | También se construye el botón; no guardia de rol en ese flujo | PUT rechazado |
| Crear/editar sedes o turnos | UI disponible, persistencia PATCH falla | Secciones ocultas; funciones de escritura requieren general | Ocultas |
| Gestionar áreas/cargos | Sí; borrar exige confirmación UI | Consulta; controles condicionados a general en render dinámico; PATCH de catálogos rechazado | Consulta |
| Importar trabajadores Excel | Sí | UI oculta y backend deniega | Backend deniega |
| Descargar molde | UI general | UI oculta, pero endpoint admite update | Backend deniega |
| Excel trabajadores | Sí | UI oculta, endpoint permite lectura con alcance | Endpoint permite lectura |
| CSV personal, horarios y asistencia | Sí | Sí, con datos locales disponibles | Sí |
| Aprobar/rechazar permisos laborales | No implementado | No implementado | No implementado |

Referencias: `app.js:56`, `:636`, `:1789`, `:1956`, `:2032`, `:2633`; `agenda.html:105`, `:1388`; `app.py:4966`.

Los derechos `delete` de `can_write` no constituyen una protección de borrado del JSON: el endpoint PUT solo pide `update`, incluso cuando el valor enviado elimina elementos de una colección.

### 2.3. Alcance por sede y turno

Backend GET, `app.py:4909`:

- General recibe el documento sin ese filtro.
- Otro usuario recibe trabajadores cuya `sedeId` y `turnoId` base coinciden con la sesión.
- También recibe trabajadores con **alguna** excepción `apoyo` o `cambio_turno` dirigida a su sede y turno.
- Esa excepción no tiene que corresponder al día consultado: el endpoint no recibe fecha. Tampoco exige `confirmado=true`.
- Para los IDs visibles recibe todos sus permisos, excepciones y asistencias, sin recortar fechas ni sedes históricas.
- El historial global y los catálogos quedan sin filtrar.

Frontend, `trabajadores.js:10`, vuelve a filtrar solo sede/turno **base**. Los apoyos entrantes que el backend agregó pueden desaparecer de las vistas. La semana usa además asignación base (`calendario.js:631`); mes y detalle diario usan horario efectivo.

El alcance procede de `current_user`, que puede estar envuelto en `SessionUser` (`user_management.py:86`). Admin sala y cajera, si tienen `puede_cambiar_sede`/`puede_cambiar_turno`, pueden cambiar el alcance de sesión sin cambiar su asignación persistida. Cajera sigue necesitando permiso explícito para entrar a horarios.

### 2.4. Autenticación, CSRF y auditoría

La ausencia de encabezados CSRF escritos directamente en `storage.js` **no es un defecto por sí sola**. `templates/base.html:31` carga `local-first.js`; su interceptación de `fetch` añade el token a solicitudes mutadoras del mismo origen. `app.py:2521` lo valida.

Hay dos historiales distintos:

1. `historial` dentro del JSON: enviado por el cliente, mutable y con varias estructuras. `registrarHistorialCambio` usa por defecto `usuario='Sistema'`, `idUsuario=1`; el editor fuerza `Administrador` y 1. No identifica fiablemente al usuario real.
2. `AgendaAuditoria`: el servidor toma `current_user.id_usuario`. El POST acepta detalle del cliente; la auditoría automática de PUT solo enumera colecciones y no contiene diferencias antes/después. No se encontró una ruta de lectura de esa auditoría para esta pantalla. La importación Excel no añade una fila `AgendaAuditoria`.

## 3. Estados, horarios y reglas de asistencia

### 3.1. Orden de resolución: la regla central

`obtenerHorarioReal`, `horarios.js:45`, construye el horario a partir de la ficha y aplica, en este orden:

1. Trabajo normal con sede/turno base.
2. Descanso semanal si `Number(diaDescanso) === fecha.getDay()`.
3. Excepción `estado_dia`: sobrescribe estado y eventualmente sede/turno/horas.
4. Primer permiso cuyo rango incluya la fecha: `estado = tipo.toLowerCase()`, `tipo = 'ausencia'`.
5. `cambio_descanso`: pone descanso.
6. `cambio_turno`: sustituye sede/turno y fuerza `estado='trabaja'`.
7. `apoyo`: sustituye sede/turno y fuerza trabajo, aunque esté sin confirmar.
8. `doblete`: añade objeto de turno/sede extra, **sin modificar el estado base**.
9. Último `cambio_permanente` con fecha menor o igual: sobrescribe sede/turno y horas después de las excepciones temporales.

`obtenerExcepcion` y `obtenerPermisoTrabajadorFecha` usan `.find()`: si hay duplicados o solapamientos, gana el primero del array para ese tipo, no el último guardado. El estado visual, `horarios.js:435`, da prioridad a doblete, luego apoyo, luego cambio de turno y después al estado base.

Por tanto, no existe una máquina de estados que impida combinaciones incompatibles. Una persona puede conservar una ausencia en permisos, una marcación en asistencias y un apoyo en excepciones; las vistas seleccionan qué mostrar por precedencia.

### 3.2. Trabajo normal y nocturno

Registro: es el estado por defecto, `estado:'trabaja', tipo:'normal'`. También se escribe mediante `registrarEstadoDia`. La ficha fija un turno; su horario se resuelve desde el catálogo. La lista diaria normal incluye únicamente fichas `estado === 'activo'`.

La programación existe para cualquier fecha consultada: no hay control de `fechaIngreso`, fecha de baja o rango de contrato en `obtenerHorarioReal`. Un trabajador puede aparecer programado antes de su ingreso.

Para trabajo pasado/hoy el editor individual exige entrada, salida, sede y turno; inicialmente prellena ambas horas con la programación. Guardar puede crear una asistencia completa sin que se hayan capturado marcaciones reales. El panel de asistencia pide horas mediante `prompt`.

El cruce de medianoche se interpreta a partir de horas, no de timestamps con fecha. No existe una entidad de turno partido con varios segmentos, pausa o refrigerio. El doblete es el único objeto adicional de turno, y no implementa múltiples segmentos arbitrarios.

No requiere aprobación. No hay cálculo de sueldo, recargo nocturno, pagos, descuento por tardanza o integración de nómina en este flujo.

### 3.3. Descanso

Tres representaciones:

- `trabajador.diaDescanso`: recurrente; 0 domingo, 1 lunes…6 sábado.
- `estado_dia` con `estado:'descanso'`: un día concreto.
- Permiso tipo `Descanso` por rango; adicionalmente existe `cambio_descanso` por fecha.

La función `cambiarDescansoSemana` solo agrega descanso en la fecha indicada; no elimina el descanso semanal original. El selector “Cambio de descanso” del modal temporal tiene `value='rest'`, pero `guardarCambioTemporal` no implementa esa rama: escribe historial y no cambia el descanso.

No hay aprobación. Se excluye del conteo `total` de trabajo; conserva las horas programadas en el objeto de horario. No borra asistencias existentes ni recalcula pagos. La alerta de exceso de descansos es informativa, no bloqueante.

### 3.4. Permiso

`registrarPermiso`, `permisos.js:68`, acepta trabajador, rango, tipo y motivo. Valida pertenencia a `TIPOS_AUSENCIA` y motivo no vacío si el tipo es exactamente `Permiso`. No valida rango ordenado, fechas presentes, trabajador existente o incompatibilidad con otros registros.

El formulario de incidencia ofrece “Turno afectado”, pero `guardarIncidencia` no lee ese campo. El permiso afecta la fecha completa en el resolvedor.

La paleta diaria puede escribir `estado_dia:'permiso'` sin motivo. El editor individual contiene ramas para permiso, pero sus listas actuales de estados no lo ofrecen ni en pasado, hoy ni futuro. Son caminos distintos e inconsistentes.

No existen categorías con goce/sin goce, solicitud por horas, saldo ni aprobación/rechazo. No se calcula remuneración. Si ya había asistencia, el permiso no la elimina: el CSV puede seguir exportando esos minutos.

### 3.5. Falta / inasistencia

Se registra como permiso `Falta` o como `estado_dia:'falta'`. El editor individual pasado/hoy exige motivo de falta. La paleta diaria no lo exige. No hay proceso que convierta automáticamente falta de marcación en falta al cerrar el día.

No exige aprobación. No descuenta pagos ni limpia marcaciones anteriores. El panel puede mostrar clasificación de asistencia sobre un día cuyo horario se ha cambiado después a falta.

### 3.6. Vacaciones

Se registra como permiso `Vacaciones` con rango inclusivo; la paleta también permite un estado diario aislado. El editor individual exige inicio, fin y motivo, pero no compara inicio con fin. El formulario genérico tiene motivo HTML obligatorio, sin validación adicional equivalente en el servidor.

No hay saldo acumulado, devengo, límite anual, antigüedad, días hábiles, feriados, aprobación ni cálculo de pago vacacional. El estado excluye trabajo del contador normal, pero no suprime asistencias antiguas. Cambiar el día a trabajo no elimina el permiso de vacaciones que luego vuelve a prevalecer.

### 3.7. Volteo, cambio de turno y doblete

No aparece un estado o función llamado `volteo` en el módulo. No se puede afirmar que sea sinónimo contractual de otro concepto. Las operaciones cercanas implementadas son:

| Operación | Datos y efecto |
|---|---|
| `cambio_turno` | Excepción de un día con sede, turno y motivo. Fuerza trabajo y reemplaza el turno principal. Se puede dirigir a otra sede. |
| `cambio_turno_otra` | Valor del selector futuro; **no** se persiste como tipo distinto: llama a `cambiarTurnoDia`, que guarda `cambio_turno`. |
| `doblete` | Excepción de un día; `turnoExtraId` se persiste bajo `turnoId`. Agrega `horario.doblete` con sede/turno/horas extra programadas. |
| `cambio_permanente` | Evento en historial con fecha de vigencia y objetos anterior/nuevo. Puede actualizar también la ficha si la fecha ya llegó. |

El editor futuro escoge como “turno contrario” el primer turno activo cuyo ID difiere del turno base; no hay reglas de alternancia ni descanso mínimo. Para doblete elimina uno anterior del mismo día/persona antes de agregar el nuevo. Cambio de turno y apoyo se acumulan sin esa deduplicación.

No hay validación de solapamiento entre base y adicional, sede alcanzable, doblete en descanso/vacaciones, tiempo de traslado o duración máxima. No requiere aprobación y no genera automáticamente dos registros de asistencia ni un pago doble. El contador de dobletes cuenta personas con el objeto extra, no horas ni turnos efectivamente marcados.

### 3.8. Apoyo entre sedes

`registrarApoyo`, `permisos.js:211`, agrega una excepción con destino y `confirmado:false` por defecto. `confirmarApoyo`, `:195`, establece `confirmado`, `confirmadoPor` y timestamp.

El modal diario ofrece confirmar un apoyo pendiente. La llamada pasa como `confirmadoPor` el ID de sede seleccionado, no el usuario autenticado. No hay endpoint de aprobación que valide que el actor pertenece al destino. El editor individual planificado escribe directamente `confirmado:true`, de modo que ese flujo elude incluso la confirmación visual.

El apoyo reemplaza el lugar/turno principal del día; no mantiene simultáneamente una fracción de jornada en origen. No divide horas ni genera transferencia económica. Afecta la ubicación que usa el filtro diario y mensual; la semana y el alcance local pueden seguir usando asignación base.

### 3.9. Otros tipos y estados

`TIPOS_AUSENCIA`, `permisos.js:5`: `Descanso`, `Permiso`, `Falta`, `Vacaciones`, `Suspensión`, `Incapacidad`, `Otro`. Los tres últimos son registrables en el formulario de incidencias y quedan como `suspensión`, `incapacidad`, `otro`. No tienen aprobación ni reglas médicas, documentos adjuntos, subsidios o pago en este módulo.

`contarTrabajadoresDelDia` cuenta suspensión e incapacidad, pero no hay tarjetas específicas para ambas en el dashboard ni eventos mensuales correspondientes. La semana usa la clase genérica de ausencia para estados distintos de permiso/vacaciones/descanso. El etiquetador individual devuelve “Trabajo” para tipos no incluidos en su mapa, incluyendo suspensión, incapacidad, otro y cambio de turno.

Otros valores técnicos: `sin_estado` si no hay horario; `ausencia`, `normal` como tipos del resultado; `activo/inactivo` de fichas/catálogos; `a_tiempo`, `tardanza_leve`, `tardanza_grave` de asistencia; `pendiente` como fallback visual, sin flujo de aprobación asociado; `pasado/hoy/futuro` calculados por fecha local. Se contempla convertir `work` a `trabaja` en el detalle individual, sin escritor normal que produzca `work`.

### 3.10. Cálculos exactos de asistencia

Referencia: `asistencia.js:7`.

- `minutosDesdeMedianoche`: acepta el patrón de dos dígitos, dos puntos, dos dígitos. Devuelve `horas*60+minutos`; no impone 0–23/0–59.
- `diferenciaMinutos`: si falta una hora devuelve 0; si fin ≥ inicio resta; en otro caso suma el cruce de 1440 minutos.
- `calcularTardanza`: resta entrada programada de real, aplica `max(0, diferencia-tolerancia)`. Si salida programada < entrada y entrada real es anterior a la programada y anterior al mediodía, interpreta entrada real al día siguiente.
- `calcularSalidaAnticipada`: diferencia programada-real ajustada si supera ±720 minutos; retorna solo positivos.
- `horasTrabajadas`: es **minutos**, aunque el nombre diga horas.
- `horasProgramadas`: minutos entre entrada y salida programadas.
- `horasExtras` usado realmente: `max(0, minutosTrabajados-minutosProgramados)`. Llegar temprano puede contar como extra; salir tarde después de entrar tarde puede no producir extra si la duración no supera la programada. No requiere autorización.
- Clasificación: tardanza neta ≤0 → `a_tiempo`; 1–15 → `tardanza_leve`; >15 → `tardanza_grave`. El parámetro `tolerancia` de `clasificarAsistencia` no se usa dentro de esa función. El límite leve configurable de `configuracion` no se pasa desde `calcularResumenAsistencia`; se utiliza el default 15.

Ejemplo con entrada 12:00 y tolerancia 10: 12:08 → tardanza 0 y a tiempo; 12:20 → tardanza 10, leve; 12:26 → tardanza 16, grave.

`registrarAsistencia` hace upsert por trabajador + fecha + turno, genera resumen y timestamp. La sede no forma parte de la clave. `registrarSalida` contiene la comprobación de entrada previa, pero el panel real llama directamente a `registrarAsistencia`, evitando esa protección.

`calcularHorasExtras(horaProgramadaSalida,horaSalidaReal)` es una función auxiliar distinta: interpreta salida anterior como día siguiente. No se encontró llamada a ella; el flujo actual usa la resta de duraciones descrita arriba.

## 4. Agendas, asistencia e interacción

### 4.1. Agenda mensual global

`calendario.js:175`: siempre construye 42 celdas, incluidos días del mes anterior/siguiente. Cada celda muestra número de día, cantidad programada para trabajo, contadores `D`, `N`, `+` dobletes y eventos de apoyos, permisos, vacaciones y faltas si son mayores que cero. `fa-users` acompaña el total; sol/luna seleccionan turno.

Filtra trabajadores activos según sede/turno efectivos por fecha, después del alcance local. No agrega una fila adicional por doblete al filtro del turno extra. El clic abre el detalle global del día.

La cabecera de HTML es lunes a domingo, pero el cálculo de relleno usa directamente `getDay()` con domingo=0; los días quedan desalineados con la cabecera. La semana y el calendario individual sí calculan comienzo en lunes.

### 4.2. Agenda semanal

`calendario.js:608`: calcula lunes de la semana que contiene `fechaCalendario`; genera una fila por trabajador activo de la sede/turno **base** y siete columnas. El nombre abre el perfil; una celda abre el modal del día completo, no directamente el editor de esa persona.

La celda muestra turno y horas para trabajo normal, o etiquetas `DOBLETE`, `APOYO`, `CAMBIO`, `DESCANSO` y tipo de ausencia en mayúsculas. Debajo muestra la sede principal resultante; en doblete no representa una segunda fila completa con sus marcaciones.

Los botones anterior/siguiente llaman siempre a `cambiarMes(-1/+1)`: incluso en modo semana avanzan por meses, no siete días. `setMonth` conserva el día del mes y puede saltar febrero al navegar desde un día 29–31.

### 4.3. Detalle diario y acciones rápidas

`app.js:1678`: modal con fecha, total trabajadores/día/noche/dobletes, lista filtrada y paleta por persona: trabajo, descanso, permiso, falta, vacaciones, doblete y apoyo.

- Trabajo/descanso/permiso/falta/vacaciones de la paleta escriben una excepción `estado_dia` de una fecha.
- Apoyo solicita ID de sede en `prompt`; solo comprueba que el número sea verdadero, no que exista la sede.
- Doblete usa el turno actualmente filtrado como extra, pudiendo ser igual al principal.
- Las tres acciones superiores “asignación”, “apoyo” y “doblete” abren el mismo modal; no preseleccionan su tipo respectivo.
- El formulario temporal ofrece cambio de turno/apoyo/doblete/cambio de descanso; solo implementa las tres primeras ramas.
- El formulario de incidencia agrega un permiso por rango. Su selector de turno no participa en el guardado.

No existe agenda diaria independiente con URL, eje horario o lista paginada: el detalle es este modal y el editor individual.

### 4.4. Perfil y calendario individual

`app.js:1789`: muestra nombre, DNI, sede, turno, cargo, área, descanso, total de registros de asistencia, tardanzas y minutos extra. Los totales abarcan toda la colección del trabajador, no solo el mes visible.

El calendario comienza en lunes, tiene celdas vacías iniciales y días del mes; muestra estado, temporalidad, turno, horas y badge de puntualidad. Navegación mensual y botón Hoy. La variable `agendaIndividualMes` es global, por lo que abrir otra persona conserva el mes anterior.

Para fechas futuras las horas se muestran `-` y el badge es “Planificado”. Para pasado/hoy, si faltan marcaciones se sustituyen por horas programadas; la puntualidad compara esas mismas horas y puede decir “Temprano” sin asistencia registrada.

Al editar un día:

| Temporalidad | Estados ofrecidos |
|---|---|
| Pasado | Trabajo registrado, Descanso, Faltó, Vacacionó |
| Hoy | Trabaja en curso, Descansa, Faltó, Vacaciona |
| Futuro | Trabajará, Doblete, Apoyo, Cambio de turno, Cambio de turno a otra sede, Descansará, Vacaciones |

Pasado/hoy ofrecen checkbox de doblete y campos adicionales. La rama de trabajo con checkbox guarda la excepción de doblete, pero ignora las horas y sede adicionales introducidas. Hay una rama `estado==='doblete'` que sí intentaría registrar esas horas, pero ese valor no está en el selector pasado/hoy.

Para fechas futuras se eliminan primero las asistencias de la persona/fecha y luego se guarda la planificación. No hay bloqueo de edición de períodos históricos ni de cierres.

### 4.5. Control de asistencia

`app.js:1832`: fecha + sede + turno; lista trabajadores activos cuyo horario efectivo coincida. Columnas exactas de UI: Trabajador, Turno, Entrada programada, Entrada real, Salida programada, Salida real, Estado, Acciones.

Los botones usan iconos `fa-right-to-bracket` y `fa-right-from-bracket`; solicitan hora HH:MM y registran manualmente. Solo actúan si el horario resuelto tiene estado trabajo. No es un reloj biométrico, captura automática de hora del servidor ni flujo de autoservicio.

La fila recupera la primera asistencia de trabajador/fecha, sin filtrar turno. En dobletes puede mostrar el registro equivocado. El resumen filtra por IDs de personas visibles, cuenta registros, presentes con entrada, tardanzas, leves, graves y suma minutos extra; también puede incluir registros de otros turnos de esas personas.

### 4.6. Inventario completo de filtros y ordenamientos

| Vista/control | Efecto real | Dónde se aplica |
|---|---|---|
| Mes y semana: `agendaSedeFilter` | Sede activa, lista dinámica; selecciona primera si no hay elección; bloqueada para local | Frontend |
| Mes y semana: botones `data-agenda-turno` | Primer turno activo cuyo nombre contiene “noche”, o primero que no lo contiene; bloqueados para local | Frontend |
| Mes/semana: período y Hoy | Cambia fecha de referencia; no envía filtro al servidor | Frontend |
| `filterSede` | Control estático “Todas / Sede 20 / Sede 17”; no leído por el render ni conectado a eventos de filtrado | Sin efecto |
| `filterArea` | Solo opción “Todas las áreas”; sin consumo por filtros efectivos | Sin efecto |
| `filterTurno` | “Todos / Día / Noche”; distinto del selector efectivo; no consumido | Sin efecto |
| `searchWorker` en agenda | Campo visible, sin listener ni lectura efectiva | Sin efecto |
| Detalle diario | Fecha clicada y filtros efectivos de agenda; no buscador propio | Frontend |
| Perfil individual | Persona elegida y mes; no filtro de estado/turno | Frontend |
| Trabajadores: `workerSearch` | Nombre completo o DNI; minúsculas y trim, sin normalización de tildes | Frontend |
| Trabajadores: `workerFilterSede` | All/ID 2/ID 1; lista estática, no toma sedes dinámicas. Local fuerza sede de sesión | Frontend |
| Trabajadores: `workerFilterStatus` | Todos, activos, inactivos; default Todos | Frontend |
| Trabajadores: turno | No selector general en esta tabla; local impone turno de sesión | Frontend |
| Trabajadores: área/cargo | El auxiliar admite área, pero el render pasa cadena vacía; no filtro de cargo conectado | Sin filtro UI efectivo |
| Asistencia: `attendanceDate` | Una fecha, inicial hoy local | Frontend |
| Asistencia: sede y turno | Listas dinámicas activas, locales bloqueadas | Frontend |
| Asistencia: nombre, DNI, cargo, puntualidad, rango | No implementados | — |
| Dashboard | Hoy local y trabajadores activos del alcance; no controles de filtro propios | Frontend |
| Catálogos | Sedes/turnos se muestran activos; cargos y áreas se recorren completos | Frontend |
| Reportes | Sin filtros propios; reglas específicas en sección 5 | Frontend/servidor según reporte |
| API datos/trabajadores/Excel | Alcance de sesión; sin filtros de búsqueda, orden, fecha o paginación por query string | Backend |

Las tablas de trabajadores, agenda y asistencia conservan orden de arrays; no hay ordenación interactiva por cabeceras ni paginación. Los eventos de actividad del dashboard sí se ordenan por timestamp/fecha descendente y se limitan a tres. El resolvedor ordena cambios permanentes por fecha ascendente y toma el último. El catálogo SQL de sedes se obtiene por ID; los turnos siguen el orden canónico. El molde lista sedes por nombre.

No se encontró implementación de arrastrar/soltar, copiar semana, repetir planificación por lote, selección múltiple de personas o edición masiva. Las operaciones de alcance múltiple existentes son permisos por rango, recurrencia del descanso base, importación Excel y reemplazo técnico de colecciones.

### 4.7. Colores, siglas e iconos

No existe un enum visual compartido. Los mismos conceptos usan colores distintos según vista; las reglas posteriores de CSS sobrescriben las anteriores.

| Concepto | Paleta diaria (`style.css:2874`) | Celda semanal (`calendario.css:628`) |
|---|---|---|
| Trabajo | Verde, texto `#166534`, fondo `#dcfce7` | Día: color warning `#9a6200` y fondo ámbar suave; Noche: info `#6941c6` y fondo violeta suave |
| Descanso | Gris, variables de superficie/muted | Gris |
| Permiso | Azul `#1d4ed8` / `#dbeafe` | Warning/ámbar |
| Falta | Rojo `#991b1b` / `#fee2e2` | Danger `#b42318`, fondo rojo suave |
| Vacaciones | Violeta `#6d28d9` / `#ede9fe` | Success `#16803c`, fondo verde suave |
| Doblete | Naranja `#9a3412` / `#ffedd5` | Regla final: violeta `#7E22CE`, texto blanco |
| Apoyo | Verde azulado `#0f766e` / `#ccfbf1` | Regla final: púrpura oscuro `#581C87`, texto blanco |
| Cambio de turno | Sin botón propio en esa paleta | Gradiente verde `#15803D` / ámbar `#D97706`, texto blanco |
| Suspensión/incapacidad/otro | Sin botón de paleta | Clase genérica `absence`, texto del estado en mayúsculas |

Perfil individual, reglas finales `style.css:3028`:

- Pasado: trabajo verde claro; descanso `#6B7280`; falta `#EF4444`; vacaciones `#FEF3C7`.
- Hoy: trabajo `#3B82F6`; descanso `#111827`; falta `#991B1B`; vacaciones `#FEF3C7`.
- Futuro: trabajo `#15803D`; doblete `#7E22CE`; apoyo `#581C87`; descanso `#D1D5DB`; vacaciones `#FEF3C7`.
- Permiso conserva reglas anteriores: azul claro base, cian hoy y ámbar futuro.
- El render individual asigna clase `cambio_turno`, pero no hay una regla de celda equivalente que materialice todos los colores de cambio de turno anunciados en la leyenda.

La leyenda adicional (`app.js:1744`, `style.css:3007`) anuncia temprano/tolerancia/tarde: pasado verde/amarillo/naranja, hoy cian/azul/azul oscuro; futuro diferencia doblete misma/otra sede y cambio misma/otra sede. Esa clasificación no se traduce en todas esas clases de las celdas: el render utiliza estado y temporalidad, no una clase por cada variante de puntualidad/destino. La leyenda fija “10 min” aunque la tolerancia sea configurable.

Asistencia: `attendance-on-time` verde; `attendance-late` ámbar; `attendance-late-severe` rojo; `attendance-rest` gris (`style.css:2894`). El badge del perfil usa “Temprano”/“Tarde”, sin una categoría separada de tolerancia. No se codifican estados con siglas universales T/D/P/F/V: el mes usa D/N/+ para contadores y la semana palabras completas.

## 5. Reportes, exportaciones e importación

### 5.1. Inventario de descargas

| Reporte | Generador | Archivo y contenido |
|---|---|---|
| Horario mensual, tarjeta 1 | `app.js:462` → `exportarCSV` | `horario-mensual-YYYY-MM-DD.csv`. Mes actual del navegador, desde día 1 hasta último día. No el mes seleccionado en agenda. |
| Horario semanal, tarjeta 2 | mismo bloque | `horario-semanal-YYYY-MM-DD.csv`. Hoy local y seis días siguientes, no necesariamente lunes-domingo ni la semana visible. |
| Personal, tarjeta 3 | `app.js:464` | `personal-YYYY-MM-DD.csv`. Nombre, Apellido, DNI, Sede, Turno. |
| Asistencia | `reportes.js:16` | `asistencia-YYYY-MM-DD.csv`. Fecha seleccionada y filtros de asistencia, con limitaciones indicadas debajo. |
| Trabajadores Excel | `app.py:5013`; llamada `app.js:2015` | Servidor: `trabajadores_YYYYMMDD.xlsx`. Descarga desde botón fuerza `trabajadores-YYYY-MM-DD.xlsx`. |
| Molde Excel | `app.py:5042`; llamada `app.js:2662` | `molde_trabajadores.xlsx`. Hoja Trabajadores vacía con 18 columnas y hoja Catalogos. |
| Respaldo JSON auxiliar | `storage.js:425` | `organizador-horarios-YYYY-MM-DD.json`, documento local completo, indentado a cuatro espacios. No se encontró botón que invoque esta función. |
| Fallback CSV de trabajadores | `app.js:2027` | Código después de `return`: no alcanzable desde `exportarTrabajadoresExcel`. Su nombre sería `trabajadores-YYYY-MM-DD.csv`. |

Las tarjetas mensual/semanal presentan iconos `fa-file-excel` y `fa-file-pdf` respectivamente (`agenda.html:2090`, `:2117`), pero ambas llaman al serializador CSV. No se encontró un generador PDF, DOC/DOCX ni reporte imprimible de horarios/asistencia. Las exportaciones de arqueo, inventario y checklist son de otros módulos y no consumen las colecciones de asistencia para liquidar personal.

### 5.2. CSV: librería, columnas, filtros y cálculos

No se usa librería externa: JavaScript nativo, `Blob`, `URL.createObjectURL` y enlace de descarga (`reportes.js:3`). Se agrega BOM UTF-8; delimitador coma; cada valor entre comillas; comillas internas duplicadas; filas separadas por LF. La fecha del **nombre** del archivo es UTC vía `toISOString`, aunque la selección del período se hace con fecha local.

**Mensual y semanal**, columnas exactas:

`Fecha, Nombre, Apellido, Sede, Turno, Estado, Entrada, Salida`.

Recorren `obtenerTrabajadores()` y todos los días del período. Respetan el alcance del frontend, pero no la sede/turno seleccionados en agenda para un general, ni nombre, área, cargo, estado activo o período visible. Incluyen también inactivos porque no se filtran antes de exportar. Por cada persona/fecha llaman a `obtenerHorarioReal`; entrada/salida son **programadas**, no marcaciones. `Estado` exporta `horario.estado`, no el estado visual: apoyo/cambio de turno pueden aparecer como `trabaja` y doblete no agrega una fila extra. No hay totales de horas, ausencias ni pagos.

**Personal**, columnas exactas:

`Nombre, Apellido, DNI, Sede, Turno`.

Usa todos los trabajadores del alcance base frontend, incluidos inactivos. No respeta buscador o filtros de la tabla de trabajadores y no calcula totales.

**Asistencia**, columnas exactas:

`Fecha, Trabajador, Entrada, Salida, Estado, Tardanza (min), Horas trabajadas (min), Horas extra (min)`.

Primero selecciona personas cuyo horario efectivo de la fecha coincide con sede y turno de asistencia. Luego exporta registros de esa fecha cuyo `trabajadorId` pertenezca a ese conjunto. No vuelve a filtrar `registro.turnoId`, así que puede incluir las dos marcaciones de una persona aunque se eligiera un solo turno. A diferencia de la tabla, no exige ficha activa. No añade filas por personas sin registro, no exporta DNI/sede/turno ni salida anticipada, no recalcula resúmenes y no agrega totales. El estado es `item.estado` si existe, en otro caso `item.clasificacion.estado`.

Si la función se invoca sin fecha, usa el horario de hoy para determinar personas, pero exporta todas sus asistencias históricas. El botón normal sí pasa la fecha del control.

### 5.3. XLSX de trabajadores

Librería: `openpyxl.Workbook`, guardado en `BytesIO`, servido por Flask `send_file`. Hoja `Trabajadores`. Columnas exactas y en este orden:

1. Nombre
2. Apellido
3. DNI
4. Telefono
5. Fecha nacimiento
6. Fecha ingreso
7. Direccion
8. Emergencia
9. Grado profesional
10. Profesion
11. Institucion de estudios
12. Area
13. Cargo principal
14. Otros cargos
15. Sede
16. Turno
17. Dia descanso
18. Estado

Los nombres se resuelven desde los catálogos del **JSON persistido**, no solicitando de nuevo el catálogo combinado. Cargo principal es el primer elemento de `cargos`; otros cargos se unen con `;`; descanso se convierte mediante `NOMBRES_DIAS_AGENDA`; estado ausente usa `activo`. No agrega fórmulas de totales, horas o salarios.

Filtros: general todos; local sede/turno base. No incluye apoyos entrantes por excepción y no respeta controles de tabla ni estado activo. Lee servidor, de modo que cambios locales no sincronizados no están incluidos. La fecha del nombre de servidor usa UTC.

### 5.4. Molde e importación Excel

Molde: mismas 18 columnas; cabecera en negrita; `freeze_panes='A2'`. Hoja `Catalogos`, columnas `Campo, Valores validos`, con cuatro filas: Sede (nombres SQL separados por ` | `), Turno (canónicos excepto NA), Area (instrucción para usar nombres de agenda), Cargo principal / Otros cargos (misma instrucción). No incorpora listas de validación de Excel ni ejemplos de trabajadores.

Importación, `app.py:5078`:

1. Abre la hoja activa con `openpyxl.load_workbook(read_only=True, data_only=True)`.
2. Materializa todas sus filas en una lista.
3. Normaliza cabeceras con trim y minúsculas; reconoce los alias exactos de las 18 cabeceras sin tildes del molde. Cabeceras desconocidas no se usan.
4. Omite silenciosamente filas sin nombre, apellido o DNI y DNI repetidos dentro del archivo.
5. Fechas Excel con `strftime` se convierten a YYYY-MM-DD; otras entradas se guardan como texto.
6. Busca trabajador existente por DNI; si no existe asigna max ID+1.
7. Copia valores no nulos como texto salvo campos que requieren resolución de catálogo.
8. Resuelve sede por nombre en SQL, normalizando `_` a espacio y minúsculas. Turno por nombre canónico en minúsculas.
9. Área y cargos se buscan en el JSON. Cargo principal desconocido aborta con 400; otros cargos desconocidos se omiten.
10. Descanso se busca por nombre de día; si no coincide conserva el previo o queda vacío en uno nuevo.
11. Estado se convierte a minúsculas, sin limitarlo a activo/inactivo.
12. Serializa el documento, marca usuario actual, hace commit y devuelve `importados: len(data)`.

No distingue conteo creados/actualizados/omitidos ni devuelve un listado de errores por fila. Sede, turno o área desconocidos no abortan como el cargo: pueden conservar asignaciones previas o quedar sin valor. No comprueba DNI de 8 dígitos ni unicidad global adicional. Si Excel almacenó DNI/teléfono como número, los ceros iniciales ya no se preservan. El input anuncia `.xlsx,.xls`, pero el lector utilizado es el de formatos modernos de openpyxl; no hay lector alternativo para `.xls` binario.

La función auxiliar de importación JSON (`storage.js:462`) no está conectada a un botón localizado. Guarda localmente, programa sincronización sin definir un parche nuevo y recarga inmediatamente; no representa una restauración remota fiable.

## 6. Auditoría de errores, inconsistencias y deuda técnica

Severidad según impacto potencial. **Reproducido** significa ejecutado en el programa aislado; **demostrable por flujo** identifica una rama directa del código sin prueba HTTP/DOM; **riesgo** requiere concurrencia, datos o entorno específico. Las recomendaciones describen correcciones propuestas; ninguna se aplicó.

### A01 — Crítico: pérdida de colecciones al guardar una operación compuesta

**Evidencia:** `storage.js:55`, `:247`; `app.js:2518`, `:2538`, `:1725`.

`actualizarColeccion` reemplaza `window.__agendaUltimoParche` con una sola colección. Cada llamada reinicia el timer de 250 ms. En el editor se guarda excepción, asistencia e historial consecutivamente: el único PUT pendiente termina conteniendo historial. La copia local muestra el cambio completo, pero el servidor no recibe las demás colecciones. Al recargar se impone el documento remoto.

**Reproducido, comprobaciones 1–2:** dos escrituras enviaron solo `historial`, mientras la excepción quedó local.

**Corrección propuesta:** operación única y atómica con todas las entidades modificadas, o cola por colección que no descarte entradas; indicar confirmación remota y no solo actualización visual.

### A02 — Crítico: un guardado local puede reemplazar datos de otras sedes

**Evidencia:** `app.py:4972` y `:4981`.

Solo la colección trabajadores recibe tratamiento de fusión para no generales. En permisos, excepciones, asistencias e historial se asigna `datos_actuales[nombre] = valor`. Un administrador local obtiene colecciones recortadas por GET y después envía esa colección local: el servidor la convierte en la colección global, eliminando elementos de otros ámbitos.

Además no valida el alcance de los IDs de esas colecciones en PATCH. Es un problema de integridad y autorización, sin necesidad de manipulación intencional para el caso de pérdida por reemplazo.

**Estado:** demostrable por flujo, sin ejecución contra BD. **Corrección propuesta:** mutaciones por entidad con autorización a partir de registros del servidor; conservar los registros ajenos y comprobar pertenencia antes de actualizar.

### A03 — Alto: PUT completo y PATCH aplican reglas de autorización distintas

**Evidencia:** `app.py:4970`, `:4989`.

PATCH prohíbe a no generales áreas/cargos/configuración, pero el PUT sin `patch` solo retira sedes y turnos. Puede actualizar los demás catálogos. En esa rama, el filtro de trabajadores toma la sede/turno declarados en el documento recibido, sin exigir que los IDs ya pertenecieran al alcance previo. El PATCH de trabajadores sí exige IDs existentes visibles, pero permite cambiar libremente los campos de esos IDs, incluida su asignación.

**Estado:** demostrable por flujo. **Corrección propuesta:** una política común para todas las modalidades, autorización basada en estado persistido y lista de campos editables por rol.

### A04 — Alto: sobrescritura concurrente e IDs colisionables

**Evidencia:** `storage.js:278`; `app.py:4959`, `:5007`.

Dos navegadores pueden leer el mismo documento/colección, generar el mismo max ID+1 y escribir resultados diferentes. No hay mecanismo de detección de revisión. Incluso parches de distintas colecciones pueden perder cambios si ambos procesos reconstruyen el JSON desde una lectura anterior.

**Estado:** riesgo de concurrencia identificado, no probado con procesos simultáneos. **Corrección propuesta:** IDs generados en servidor, entidades normalizadas o control optimista de versión y transacciones de mutación.

### A05 — Alto: almacenamiento local compartido entre usuarios y recuperación insegura de estado anterior

**Evidencia:** `storage.js:5`, `:24`; `app.js:27`; `app.py:2832`.

La clave `organizador_horarios_data` no incluye usuario, sede ni sesión. Logout limpia sesión del servidor, no esta clave. Si la carga remota falla, la UI sigue con la copia anterior. El filtro de trabajadores reduce parte de la exposición, pero no limpia todo el historial/catálogos ni elimina el documento del almacenamiento del mismo origen. Existe además riesgo de pérdida de cambios pendientes al recargar, porque la lectura remota reemplaza la copia local.

**Estado:** riesgo por flujo de fallo/cambio de usuario. **Corrección propuesta:** copia por propietario, limpieza al salir/cambiar identidad, y reconciliación explícita de pendientes antes de sustituir datos.

### A06 — Alto: confirmación visual de guardado sin confirmación persistente y reintento interminable

**Evidencia:** `storage.js:55`; `app.js:1990`, `:2616`.

Los formularios cierran y renderizan antes del PUT. Cualquier error, incluidos 400/403 permanentes, reprograma sincronización a los 1500 ms y luego 250 ms; no distingue falta de permisos de caída de red. No hay cola duradera, descarga pendiente al cerrar, resolución de conflicto o badge de error específico por operación. `agendaPersistenciaLista` no gobierna el guardado.

La cola de `local-first.js` no subsana esto: sus rutas operativas son pedidos/checklist/arqueo; agenda solo recibe el interceptor de CSRF.

### A07 — Alto: crear/editar sedes y turnos no persiste por la ruta usada

**Evidencia:** `storage.js:71`, `:91`; `app.py:4966`.

Esos editores llaman `actualizarColeccion('sedes'/'turnos')`; el backend rechaza esas colecciones en PATCH. La UI puede mostrar los valores locales mientras se reintenta el mismo 400. Tampoco crean filas SQL globales. Incluso si se guardara el JSON por otra vía, catálogo remoto solo enumera sedes SQL y turnos canónicos.

Hay una segunda inconsistencia: `obtenerSedes/Turnos` prioriza `catalogosHorarios` frente al documento normalizado. Una configuración de turno guardada sin `id_global` queda indexada por `1/2` en el backend, que busca `MANANA/NOCHE`; se pueden recuperar defaults.

### A08 — Alto: falta de validación semántica en servidor y referencias huérfanas

**Evidencia:** `app.py:4894`; `permisos.js:68`; `trabajadores.js:293`; `app.js:2060`.

No valida estados, horas, fechas, IDs únicos, referencias o formas internas de permisos/asistencias. Puede persistirse un elemento no diccionario que después haga fallar `.get()` en el filtrado; un DNI numérico puede pasar validación y luego romper `.includes()` en búsqueda; `cargos` omitido pasa pero rompe `.map()` en UI.

Eliminar trabajador o catálogo no limpia dependencias ni lo impide si está en uso. No hay FK internas que protejan los documentos.

**Reproducido 5:** permiso para trabajador inexistente con rango invertido fue aceptado por la función de dominio frontend. **Corrección propuesta:** esquema tipado y validación de relaciones/rangos en servidor, más reglas explícitas de eliminación.

### A09 — Alto: datos de personal insertados en HTML sin escape consistente

**Evidencia:** `app.js:1697`, `:1802`, `:2038`, `:2069`, `:2383`, `:1231`.

La tabla principal usa `escaparHTML` en varios campos, pero perfiles, detalle diario, formularios de catálogos y actividad interpolan nombres, motivos u otros textos directamente en `innerHTML`. Es una superficie de inyección HTML/XSS persistente al visualizar valores importados o editados. El alcance exacto de una ejecución depende del contexto del valor y de defensas del navegador; no se ejecutó una carga maliciosa.

**Corrección propuesta:** `textContent`, atributos mediante DOM y escape contextual en todas las interpolaciones.

### A10 — Alto: asistencia real y programación se confunden en el perfil

**Evidencia:** `app.js:2115`, `:2144`, `:2281`.

Sin marcación, el perfil usa horas programadas y etiqueta “Temprano”. El formulario también prellena salida futura del turno actual y permite guardar ambas horas como registro completo.

**Reproducido 9:** día pasado sin asistencia devuelve `12:00`, `17:30`, `Temprano`.

**Corrección propuesta:** separar horas planificadas de reales; representar ausencia de dato como pendiente/sin marcación y no crear una salida real a partir de la programación.

### A11 — Alto: salida sin entrada y horas inválidas admitidas en el flujo real

**Evidencia:** `app.js:1861`; `asistencia.js:7`, `:69`, `:84`.

El botón de salida evita `registrarSalida` y llama al escritor genérico. No aplica `validarOrdenHoras`, ni verifica formato/rango del prompt. Una salida sin entrada recibe tardanza cero y puede clasificarse a tiempo.

**Reproducido 6–7:** salida sin entrada persistida localmente; `99:99` se interpreta como 6039 minutos.

**Corrección propuesta:** validación común frontend/backend; almacenar fecha-hora real y distinguir registro incompleto de puntual.

### A12 — Alto: ausencia de control de solapamiento y precedencias contradictorias

**Evidencia:** `horarios.js:139`, `:169`, `:229`, `:298`, `:371`.

Trabajo manual no elimina vacaciones; apoyo no confirmado puede imponerse sobre vacaciones; doblete en descanso se pinta doblete aunque el horario base siga descanso; no se impide mismo turno como doblete o dos apoyos simultáneos.

**Reproducido 3, 4 y 16.** **Corrección propuesta:** resolver incompatibilidades al escribir, con transiciones explícitas; no usar solo prioridad visual para ocultarlas.

### A13 — Alto: cambios permanentes alteran historia y anulan cambios temporales

**Evidencia:** `app.js:1874`; `horarios.js:415`.

Si la fecha de un cambio ya llegó, se modifica la ficha base inmediatamente; consultar fechas anteriores parte de la asignación nueva y no aplica automáticamente `datoAnterior`. El historial vigente se aplica al final y pisa apoyos/cambios temporales de fechas posteriores. Para un cambio futuro no hay tarea que migre la ficha cuando llega la fecha; su resolución funciona por historial, pero el alcance y la semana siguen usando la ficha base.

**Reproducido 13:** un cambio permanente previo anula sede/turno de una excepción temporal posterior. **Corrección propuesta:** asignaciones con vigencias como fuente histórica y precedencia de excepción diaria sobre la base vigente.

### A14 — Alto: confirmación de apoyo sin control de receptor

**Evidencia:** `permisos.js:195`; `app.js:1699`, `:2594`; `horarios.js:298`.

El valor `confirmado` no condiciona planificación. No se verifica identidad de destino y un flujo ya lo crea confirmado. “Confirmar apoyo” no equivale a una aprobación de negocio protegida.

### A15 — Medio/alto: alcance de lectura demasiado amplio e incompatible entre capas

**Evidencia:** `app.py:4909`; `trabajadores.js:10`; `calendario.js:631`.

Backend concede lectura de la ficha y todo su historial de permisos/asistencias por una excepción de cualquier fecha; entrega historial global sin filtrar. Frontend excluye al apoyo entrante al aplicar solo asignación base. El filtro semanal puede conservar al trabajador en origen y no mostrarlo en destino, mientras mes/día usan horario efectivo.

**Reproducido 11:** el filtro local elimina al trabajador entrante como apoyo. **Corrección propuesta:** alcance por fecha y asignación efectiva, con campos e historial mínimos necesarios.

### A16 — Medio: altas locales ofrecidas que el servidor rechaza

**Evidencia:** `agenda.html:1390`; `app.js:430`, `:1969`; `app.py:4975`.

El formulario contempla altas locales, pero sus IDs nuevos no pueden ser subconjunto de IDs autorizados existentes. El guardado PATCH recibe 403. El navegador ya añadió la ficha y puede presentarla hasta recarga.

### A17 — Medio: doblete incompleto en asistencia y reportes

**Evidencia:** `app.js:1844`, `:2530`; `reportes.js:24`; `calendario.js:20`.

El editor de trabajo con checkbox no usa horas/sede adicionales; lecturas de asistencia eligen el primer registro diario; filtros no incluyen el turno extra; CSV de horario no agrega turno extra y CSV de asistencia puede mezclar turnos. No hay cálculo consistente de doble jornada.

### A18 — Medio: duplicar excepción no actualiza el evento vigente

**Evidencia:** `permisos.js:211`, `:368`; `horarios.js:10`.

Apoyo y cambio de turno agregan registros; el resolvedor usa el primero. Corregir un cambio añadiendo otro puede no alterar lo visible. Permisos solapados tienen el mismo criterio.

**Reproducido 12.** **Corrección propuesta:** identidad de evento estable y operación de edición, o reglas explícitas de unicidad/precedencia temporal.

### A19 — Medio: calendario mensual desalineado y navegación temporal errónea

**Evidencia:** `agenda.html:1204`; `calendario.js:117`, `:241`, `:85`; `app.js:290`, `:1805`.

Cabecera lunes-domingo con desplazamiento domingo=0; flechas semanales avanzan meses; `setMonth` puede saltar meses cortos. **Reproducido 15:** 31 de enero de 2026 + un mes → 3 de marzo.

### A20 — Medio: filtros visibles sin implementación y sedes fijas

**Evidencia:** `agenda.html:1070`, `:1095`, `:1112`, `:1143`, `:1434`; `app.js:523`.

Buscador de agenda y tres selectores no afectan resultados. El filtro de sede de trabajadores solo incluye 1/2 y nombres ilustrativos. Usuarios de otras sedes pueden quedar con un valor sin opción; la vista general no permite filtrar las sedes nuevas desde ese control.

### A21 — Medio: primer render local nocturno puede usar el turno incorrecto

**Evidencia:** `app.js:46`, `:48`, `:49`, `:62`; `calendario.js:9`.

Se renderiza con `agendaTurnoSeleccionado='day'`; `aplicarAlcanceAgenda` cambia clases de botones y vuelve a renderizar, pero no cambia esa variable. `aplicarPerfilAgenda` la cambia después sin nuevo render. Para un local nocturno puede quedar la agenda vacía/diurna inicialmente hasta una interacción que repinte.

### A22 — Medio: contadores día incompatibles con el turno canónico Mañana

**Evidencia:** `horarios.js:536`; `calendario.js:35`; `user_management.py:41`.

Los contadores exigen nombre exactamente `día`; el catálogo global devuelve `Mañana`. El dashboard principal sí contempla mañana en su búsqueda, pero los contadores diarios no.

**Reproducido 10:** un trabajador activo en Mañana produce contador día=0.

### A23 — Medio: alertas de cobertura calculadas con asignación base

**Evidencia:** `horarios.js:766`.

Agrupa por sede/turno de ficha y luego solo comprueba estado trabajo, sin comprobar que la ubicación efectiva siga siendo ese grupo. Un apoyo saliente puede seguir contando en origen y faltar en destino. Se calculan mínimos para todas las sedes, incluso con un conjunto local incompleto. Los límites solo muestran alertas; no impiden guardar. No hay editor visible localizado de `minimosPorArea` o de los límites de configuración.

### A24 — Medio: estados imposibles de seleccionar y limpieza incompleta

**Evidencia:** `app.js:2232`, `:2539`, `:2563`, `:2605`.

Ramas permiso/doblete/apoyo para pasado/hoy existen, pero el selector solo ofrece trabajo/descanso/falta/vacaciones. Quitar checkbox de doblete no elimina la excepción antigua. Cambiar a descanso/falta no limpia asistencias ni otras excepciones. El bloque adicional de doblete se crea con `style='display:none'` si no había doblete; alternar solo `is-hidden` no retira ese estilo inline al activar el checkbox.

### A25 — Medio: “Cambio de descanso” e información de modales no corresponden a lo guardado

**Evidencia:** `agenda.html:2981`, `:3040`, `:3257`, `:3369`; `app.js:1716`, `:1733`, `:1810`.

La opción rest del formulario temporal no llama a `cambiarDescansoSemana`; turno afectado de incidencia se ignora. Las previsualizaciones de asignación del HTML contienen sedes/turnos ilustrativos que no se recalculan. El modal permanente usa el ID real en variable global, pero el flujo de apertura no actualiza `currentWorkerName`; la información mostrada puede no corresponder a la persona seleccionada.

### A26 — Medio: exportaciones no representan lo filtrado ni el tipo de archivo anunciado

**Evidencia:** `app.js:462`, `:2015`; `reportes.js:16`.

Tarjetas Excel/PDF generan CSV; mensual/semanal ignoran período de agenda; semanal usa hoy+6; tabla filtrada y descarga de personal/Excel difieren; asistencia incluye solo marcaciones y puede mezclar turnos; horario pierde tipo apoyo/doblete. Los informes no son una liquidación de horas ni una relación completa de faltas.

### A27 — Medio: fórmulas de hoja de cálculo no neutralizadas

**Evidencia:** `reportes.js:3`; `app.py:5034`.

CSV escapa delimitadores pero no prefijos interpretables como fórmulas por aplicaciones de hojas de cálculo. XLSX escribe texto de usuario directamente en celdas. Un valor de entrada con sintaxis de fórmula puede tener un significado distinto al texto al abrir el archivo. No se abrió una hoja de cálculo para validar ejecución.

**Corrección propuesta:** política de exportación que fuerce texto en campos de usuario y neutralice prefijos de fórmula, preservando el valor legible.

### A28 — Medio: importación permisiva y poco observable

**Evidencia:** `app.py:5078`.

Se omiten filas sin informe, se anuncian formatos no soportados por el lector, se aceptan fechas/textos/estados arbitrarios, se resuelven algunos catálogos con fallback silencioso y otros con error total. No llama a `_validar_datos_agenda` ni añade auditoría de importación. La excepción devuelve `str(error)` al cliente y no hace rollback explícito en esa rama. No se debe interpretar esto como prueba de commit parcial: el único commit de ese flujo ocurre al final; los errores previos pueden abortar antes de persistir.

### A29 — Medio: cálculos temporales y configuración incoherentes

**Evidencia:** `asistencia.js:20`, `:31`, `:58`; `app.js:2126`; `storage.js:169`.

Se usan horas sin fecha y heurísticas de 12 horas; jornadas superiores a 24 h no se representan. El badge individual no pasa salida programada a `calcularTardanza`, a diferencia del cálculo de asistencia, y puede clasificar mal una entrada después de medianoche. Los resúmenes persisten tardanza calculada con la tolerancia del momento; la tabla recalcula clase con tolerancia actual pero muestra texto/resumen persistidos, pudiendo disentir. La configuración `tardanzaLeveMaxima` no se consume en ese cálculo.

`calcularHorasExtras` auxiliar retorna 1380 minutos para salida 16:30 frente a 17:30 (**reproducido 8**), pero no se encontró uso activo: es deuda latente, no el algoritmo actual de extras.

### A30 — Medio: fecha local de navegador frente a UTC y ausencia de zona de negocio

**Evidencia:** `horarios.js:745`; `app.js:2093`; `reportes.js:11`; `database.py:639`.

Los días de agenda y la frontera pasado/hoy/futuro usan zona del navegador. Auditoría y nombres de descarga usan UTC. Aunque `database.py` define `America/Lima` para otros usos, agenda no aplica esa zona a su calendario. Con reloj/zona diferentes, cambia qué editor se ofrece y qué se considera hoy; una descarga por la noche de Lima puede llevar fecha UTC del día siguiente. No se verificó un fallo concreto de producción.

### A31 — Medio: rendimientos degradables por documento completo y consultas repetidas

**Evidencia:** `storage.js:150`, `:265`; `horarios.js:45`, `:766`; `calendario.js:217`; `app.py:5029`, `:5121`.

- Cada `obtenerColeccion` parsea y normaliza el documento completo; el resolvedor repite búsquedas de trabajador, catálogos, permisos, varios tipos de excepción e historial para cada persona/fecha.
- El mes calcula 42 días; semana 7 por persona; exportación mensual hasta 31 por persona. No hay índices en memoria por trabajador/fecha ni memoización.
- `actualizarColeccion` repinta dashboard inmediatamente en cada subcambio, con nuevas lecturas y alertas, y luego muchos flujos llaman a `renderizarTodo`.
- Cada PUT deserializa/serializa todo el JSON y puede reenviar toda una colección histórica por una marcación.
- Exportar Excel reconstruye diccionarios de áreas/cargos/sedes/turnos dentro del bucle de trabajadores.
- Importar consulta `Sede.query.all()` y turnos canónicos dentro del bucle, y materializa todas las filas pese a `read_only=True`.
- GET datos transmite toda la historia del alcance, sin período ni paginación.

Son patrones de costo demostrables, pero no se midieron latencias, memoria ni volumen real; no se atribuyen tiempos específicos.

### A32 — Medio: trazabilidad incompleta y mutable

**Evidencia:** `storage.js:206`; `app.py:4932`, `:5009`, `:5136`.

Historial del cliente con usuario fijo; eventos enviados por cliente; PUT audita nombres de colecciones sin diff; importación sin evento propio; no lector de auditoría del módulo. El POST de auditoría solo captura errores de red en cliente, no examina `response.ok`, por lo que un rechazo HTTP puede pasar inadvertido. Una fila de auditoría no demuestra que se guardaron todas las colecciones pretendidas en la UI.

### A33 — Bajo/medio: datos ilustrativos, código duplicado y caminos sin uso

**Evidencia:** `app.js:1381`, `:1424`, `:1934`, `:1998`, `:2026`; búsquedas de referencias en `templates/`, `static/`, `tests/`.

- Dos declaraciones de `abrirEditarTrabajador`: la posterior sustituye al placeholder anterior con `console.log` y comentario pendiente.
- `abrirModalDetalleDiaLegacy` no es la función llamada por el calendario actual.
- Fallback CSV después de `return`, inalcanzable.
- `mostrarMoldeTrabajadores` construye modal informativo, pero el botón llama a descargar XLSX.
- Sin llamadas localizadas fuera de sus definiciones: `generarDatosSemilla`, `restaurarDatosIniciales`, `exportarDatos`, `importarDatos`, `cambiarDescansoSemana`, `eliminarTrabajador`, `cambiarEstadoTrabajador`, `registrarEntrada`, `registrarSalida`, `calcularHorasExtras`, `obtenerResumenSemana`.
- `DATOS_INICIALES` se carga aunque el inicio normal usa colecciones vacías o servidor. La semilla adicional contiene `reportes`, colección no admitida por el PUT completo.
- `REMOTE_WORKERS_CLEANUP_KEY` se escribe pero no se consulta en el módulo.
- Clases de colores y tamaños se redefinen sucesivamente; leyendas no comparten un mapa con el render.
- `renderizarCatalogoCargosAreas`, `app.js:2074`, genera el badge de área con un atributo `class` sin cierre antes de `</span>` y sin texto de estado. Es HTML mal formado; el resultado visible depende de la recuperación del parser del navegador y no se verificó con DOM real.
- `obtenerEtiquetaEstadoAgenda` cae a Trabajo para estados no mapeados (**reproducido 14**).
- Se repiten listeners de cambio para algunos filtros; no altera su semántica, pero duplica renderizados.

### A34 — Bajo/medio: ficha de personal y controles de creación inconsistentes

**Evidencia:** `app.js:1956`; `trabajadores.js:84`; `agenda.html:2262`.

El HTML limita DNI a ocho caracteres, pero no exige ocho dígitos ni unicidad. El escritor de alta fuerza `estado:'activo'`, ignorando el estado elegido en el formulario nuevo. Cargo principal se busca por nombre exacto sin normalizar acentos; nombres duplicados pueden producir varios IDs pese a presentarse como principal. No se valida relación cargo-área ni antigüedad/fechas de nacimiento/ingreso.

### A35 — Bajo/medio: restricciones de interfaz no equivalen a permisos ni protección de datos

**Evidencia:** `agenda.html:105`; `app.js:56`, `:1832`.

Para locales se ocultan columnas cargo, área, estado y acciones, pero los datos siguen en JSON y el perfil los vuelve a presentar. Roles con lectura personalizada ven botones de escritura, reciben rechazos del servidor y conservan cambios locales. No hay modo solo lectura coherente a nivel de componentes.

## 7. Evidencia de ejecución y prioridades de corrección

Comando ejecutado desde la raíz del repositorio:

```text
node docs/auditoria_horarios_comprobaciones.cjs
```

Resultado: **16 comprobaciones completadas, salida 0**. Son reproducciones del comportamiento actual, no un certificado de que el módulo funciona correctamente.

| Comprobación | Resultado observado |
|---|---|
| 1 | Dos actualizaciones consecutivas enviaron únicamente `historial`. |
| 2 | La excepción anterior permaneció en copia local. |
| 3 | Trabajo manual no sustituyó vacaciones preexistentes. |
| 4 | Apoyo no confirmado se impuso sobre vacaciones. |
| 5 | Permiso invertido para trabajador inexistente fue aceptado. |
| 6 | Se registró salida sin entrada y clasificación a tiempo. |
| 7 | `99:99` se convirtió a 6039 minutos. |
| 8 | Auxiliar de extras produjo 1380 minutos por salida una hora antes. |
| 9 | Perfil sin marcación mostró horas programadas y Temprano. |
| 10 | Turno Mañana produjo contador día=0. |
| 11 | Filtro local excluyó a un trabajador entrante como apoyo. |
| 12 | Segundo cambio de turno no reemplazó al primero. |
| 13 | Cambio permanente previo pisó excepción temporal posterior. |
| 14 | Etiqueta individual de cambio de turno fue Trabajo. |
| 15 | Navegar un mes desde 31 de enero saltó a 3 de marzo. |
| 16 | Doblete en descanso conservó descanso y se pintó doblete. |

Orden propuesto para una intervención posterior:

1. Corregir sincronización compuesta y autorización de mutaciones antes de ampliar funcionalidades: A01–A04, A06–A08.
2. Separar entidades y validaciones de programación, asistencia y aprobaciones; proteger alcance y trazabilidad: A10–A18, A29, A32.
3. Unificar lectura por fecha/sede/turno efectivo; corregir calendarios, filtros, dobletes, exportaciones y estados: A19–A26.
4. Reducir exposición de almacenamiento e interpolaciones y asegurar archivos exportados: A05, A09, A27.
5. Consolidar catálogos, eliminar rutas de código sin uso y medir rendimiento con volumen representativo: A28, A31, A33–A35.

Estas prioridades son propuestas arquitectónicas derivadas de los hallazgos; el estado del código auditado continúa siendo el documentado en las secciones anteriores.
