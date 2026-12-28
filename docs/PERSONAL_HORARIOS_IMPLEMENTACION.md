# Personal y horarios: correcciones

## Estructura

Las rutas de horarios se extrajeron a `horarios_module.py`, conservando URLs y
nombres de endpoint. `app.py` solo registra el módulo. No se alteraron los
bloques de Pedidos, Checklist, Arqueo, Inventario, Movimientos, Cupones o Ajustes.

`horarios_service.py` recibe lotes `{revision, patch}` y valida todas sus
colecciones antes de escribir. Compara el documento anterior en el UPDATE;
si otra sesión lo cambió, devuelve 409. Guarda datos y auditoría antes/después
en una transacción. Un usuario local no puede reemplazar registros ajenos.
Los IDs nuevos ya no dependen de `max + 1`.

`personal_service.py` vincula altas de Usuario a una ficha de Personal dentro
de la transacción de usuario; reutiliza una ficha no vinculada con el mismo
DNI si la coincidencia es inequívoca. Personal no crea cuentas. La vinculación
no puede reasignarse ni borrarse mediante el PUT genérico. Los campos personales
compartidos se reflejan en el perfil; sus controles de contraseña se conservan.

Se mantiene la tabla existente `agenda_persistencia`, con `_revision` dentro
del JSON y `usuarioId` en las fichas vinculadas. No se añaden tablas. La
normalización completa del modelo laboral queda fuera de esta corrección.

## Uso y actualización

- Recargar las pestañas de Horarios después de desplegar: el contrato antiguo
  de PUT sin revisión se rechaza.
- Para cuentas anteriores al despliegue, ejecutar con el entorno y base de
  datos de la instalación: `flask --app app vincular-personal`.
  El comando es explícito, reutiliza la vinculación transaccional y revierte
  si encuentra fichas ambiguas. No se ejecutó contra la base real durante
  este trabajo.
- Ante un 409, recargar y revisar los cambios: no se mezclan silenciosamente
  dos ediciones concurrentes. La revisión es global al documento, de modo
  que incluso cambios independientes pueden exigir recarga.
- Los permisos existentes siguen vigentes: el enlace «Crear personal» no
  concede acceso adicional a quien no puede gestionar Horarios.

## Cliente

Los parches se agrupan y los formularios de guardado esperan confirmación
antes de cerrarse. Los errores no se reintentan indefinidamente. La caché se
separa por usuario y se limpia al cambiar de usuario o cerrar sesión.

Se corrigieron precedencias, asistencia sin marcación, cálculo de extras,
contador de Mañana, apoyos confirmados, filtros de agenda, navegación mensual,
alineación lunes-domingo y etiqueta de cambio de turno. Los textos dinámicos
se escapan y las exportaciones CSV/Excel neutralizan prefijos de fórmula.
Incidencias/Mermas consultan las fichas de Personal para sus sugerencias y
ofrecen el enlace de alta cuando no hay coincidencias.

## Verificación

- `node tests/horarios_regression_test.cjs`: regresiones equivalentes a las
  comprobaciones originales más CSV, escape HTML y alineación mensual.
- `python -m unittest tests.test_horarios_service tests.test_users`:
  atomicidad, alcance, revisión obsoleta, vínculo, actualización de perfil,
  configuración de catálogos por HTTP y neutralización de fórmulas Excel;
  además de las pruebas existentes de usuarios.
- Pruebas Python ejecutadas con SQLite en memoria y un intérprete aislado en
  `.codex-test-deps`; no se modificó la base real.
- Se comprobó que el resto de `app.py` coincide con HEAD tras excluir el
  bloque extraído de Horarios.

La auditoría original en `docs/auditoria_horarios_comprobaciones.cjs` conserva
sus expectativas de errores históricos. Para verificar la corrección se usa
el archivo de regresiones, no ese programa original.

No se validó esta revisión contra PostgreSQL ni con una sesión de producción.

## Sedes como fuente única y diseño compacto

La tabla SQL `sedes` gobierna IDs y nombres en todos los catálogos de HorarioPro.
`horarios_module.py` ya no añade sedes históricas desde `agenda_persistencia`;
el endpoint `/api/horarios/catalogos` conserva únicamente filas SQL y mezcla
extras compatibles sin permitir que el JSON cambie el nombre maestro.

En el cliente, `storage.js` reemplaza las sedes remotas con el catálogo SQL
cargado desde la API. Por ello no reaparece el nombre antiguo de una sede ni
desaparecen sedes nuevas después de sincronizar.

La configuración de `Cargos y áreas` usa tarjetas compactas en grid:
- Cargos y áreas operativas.
- Puestos/Subáreas y asignaciones por sede/turno.
- Selectores de sede y turno en una fila.
- Áreas y puestos habilitados en columnas con checkboxes.
- Altura controlada, scroll interno, iconos Font Awesome y feedback visual.

Las modificaciones se verifican con
`tests.test_horarios_service.HorariosServiceTest.test_site_catalog_uses_sql_names_and_lists_all_sites`.

## Corrección de `invalid_patch`

Los enlaces de CSS y JavaScript de `agenda.html` incluyen una versión fija
para impedir que el navegador conserve un cliente anterior. El backend acepta
alias explícitos conocidos: `puestos`, `subareasPuestos` y
`asignaciones_catalogo`.

Las claves arbitrarias desconocidas siguen siendo rechazadas con el nombre
exacto de la colección en `message`. Se añadió
`test_subarea_patch_alias_is_normalized`.

## Normalización final de Subáreas y asignaciones

El modal de editar/crear Subárea puede enviar `subareas`; el backend también
acepta los alias `subarea`, `puesto`, `puestos` y `subareasPuestos`. Todos se
normalizan a la colección oficial antes de validar el PATCH.

`asignacionesCatalogo` no puede bloquear el guardado cuando llega como `null`,
cadena vacía o campo ausente: se convierte a `[]` tanto al leer como al guardar.
Esta normalización existe en `horarios_service.py` y `storage.js`.

El catálogo `/api/horarios/catalogos` ahora toma Áreas y Subáreas directamente
de SQL (`areas` y `subareas`), evitando que el JSON antiguo o las colecciones
remotas oculten un Área nueva como `Oficina`.

El guardado conserva la revisión `_revision` y devuelve `200 OK` para ediciones
válidas de Subáreas. Las pruebas nuevas cubren clave oficial, alias singular,
asignaciones nulas y reflejo de Área SQL.

## Sincronización SQL completa de Áreas y Puestos

El problema de desconexión quedó corregido en tres capas:

1. `/api/horarios/catalogos` devuelve Áreas, Subáreas, Cargos y asignaciones
   generados por `ensure_role_catalog()` desde las tablas SQL.
2. `storage.js` reemplaza las colecciones remotas por esas colecciones maestras
   al sincronizar `/api/horarios/datos`.
3. `sync_master_from_agenda()` actualiza el registro existente identificado por
   ID al editar; si el registro no existe, lo crea sin duplicar por nombre
   normalizado.

Ejemplo: una Área `oficina` creada en Inventario aparece automáticamente en
HorarioPro, sus Puestos y las asignaciones por sede/turno.

Editar `cocina_caliente` conserva su ID, cambia su nombre/estado/área y devuelve
`200 OK` al guardar el PATCH `subareas`. La revisión `_revision` continúa
protegiendo la edición concurrente.

La fila visual de Puestos muestra el nombre como texto principal y el Área como
chip separado. Las pruebas nuevas verifican la exposición del Área maestra,
el guardado HTTP de Subáreas y la ausencia de `invalid_patch`.

## Propagación de renombres a Inventario

Al recibir un parche con `areas` o `subareas`, `catalog_sync_service.py`
actualiza directamente las tablas SQL maestras y las referencias heredadas:

- `Producto.area` recibe el nuevo nombre del Área.
- `Producto.subarea` recibe el nuevo nombre del Puesto.
- El campo `Usuario.subarea` se actualiza con el nombre maestro.
- Las fichas de trabajador conservan los IDs maestros y reciben el nombre actual.

El filtro y los selectores de Inventario continúan leyendo el catálogo SQL.
No se modificaron cálculos de stock, movimientos, pedidos, checklist, arqueo,
cupones ni otros módulos operativos.

`static/js/inventario.js` normaliza mayúsculas, tildes, espacios y guiones al
conectar cada Área con sus Subáreas, por ejemplo `COCINA 1` con sus puestos.

La prueba
`test_area_and_subarea_renames_propagate_to_inventory_text` verifica la
propagación completa de nombres entre HorarioPro y referencias de Inventario.

## Corrección raíz de edición solo de Área

El servidor ya no exige que un PATCH parcial de Áreas incluya todas las
Subáreas del catálogo. Antes, `sync_master_from_agenda()` comparaba cada
Subárea contra los IDs presentes únicamente en el parche `areas`, y lanzaba
`Subarea sin area valida`.

Ahora la pertenencia se valida contra la tabla SQL `areas`. Esto permite:
- PATCH con solo `areas`: `200 OK`.
- Conservación de todas las Subáreas existentes.
- Actualización real del nombre en SQL y reflejo inmediato en Inventario.

La base local fue reconciliada con `COCINA 1` en el Área ID 1 y el endpoint
de catálogos confirma el nombre nuevo.

## Protección contra errores repetidos de guardado

`storage.js` sanitiza el objeto `agendaParches` antes del PUT, acepta aliases
legados de Subárea y normaliza `asignacionesCatalogo`. Además evita repetir
notificaciones idénticas en una ventana corta.

`horarios_service.py` conserva el detalle de claves desconocidas cuando no
existe ninguna colección válida, pero no rechaza un PATCH válido por una clave
obsoleta adicional.

Los renombres maestros se propagan a las referencias históricas:
`DetallePedido.area_destino`, `PlantillaChecklistItem.area` y `Merma.area`,
además de `Producto.area/subarea`. No se alteraron cálculos ni vistas operativas.

## Fase 1: Usuarios, ficha, parámetros y auditoría laboral

### Entidades nuevas

- `fichas_trabajador`: ficha laboral separada de inventario.
- `horarios_planificados`: horario por ficha, fecha, sede y turno.
- `marcaciones_asistencia`: marcación real con `origen`, `id_dispositivo`,
  `codigo_externo` y `timestamp_dispositivo`, lista para ZKBioLink.
- `solicitudes_correccion_marcacion` y `correcciones_marcacion`: solicitud,
  aprobación y versión de corrección sin sobrescribir la marcación original.
- `parametros_laborales_sede`: vigencia, razón social, régimen, compensación,
  vacaciones, descanso sustitutorio, redondeo, refrigerio, tolerancias,
  sobretiempo y tipo de cierre.
- `feriados_laborales`: calendario maestro configurable por sede/Área.
- `documentos_trabajador`: metadatos privados de sanidad, contrato, DNI/anexos.
- `auditoria_rrhh`: registro inmutable de antes/después, actor y motivo.

Las entidades se crean mediante `db.create_all()`; no se ejecuta borrado ni
reemplazo de datos existentes. No participan en cálculos de stock o inventario.

### RBAC y alcance

Admin General y RR. HH. administran parámetros, fichas, documentos y aprobación.
Admin de Sede está restringido a su sede y solo puede proponer correcciones.
Nadie puede aprobar una solicitud creada por sí mismo. Las rutas verifican el
rol y el alcance de sede en el servidor.

### Contratos HTTP

- `GET/PUT /api/rrhh/parametros`
- `GET/POST /api/rrhh/fichas`
- `PUT /api/rrhh/fichas/<id>`
- `POST /api/rrhh/marcaciones`
- `POST /api/rrhh/correcciones`
- `POST /api/rrhh/correcciones/<id>/resolver`
- `GET/POST /api/rrhh/feriados`
- `GET/POST /api/rrhh/documentos`
- `GET /api/rrhh/documentos/<id>`

La lógica vive en `rrhh_config_service.py`; `horarios_module.py` registra rutas
y `app.py` no contiene la lógica laboral nueva.

### Documentos y adjuntos

Solo RR. HH. / Admin General pueden subir documentos. Se aceptan PDF, JPG y PNG
hasta 5 MB. Los archivos se guardan dentro de `instance/rrhh_private`, fuera de
`/static`. Admin de sede consulta solo el semáforo Vigente/Por vencer/Vencido.

### Cierres, feriados y recargos

Una sede puede operar con cierre quincenal (1-15 / 16-fin) o mensual.
Los parámetros obligatorios son vigentes por fecha y deben completar razón
social, régimen, compensación de tardanzas, vacaciones, descanso sustitutorio
y política de redondeo antes de activar cálculos laborales.

El restaurante se considera laborable en feriados nacionales; Oficina y
Producción pueden marcar descanso. El calendario maestro puede configurarse
por sede/Área.

### Verificación

- `node tests/horarios_regression_test.cjs`: 20/20.
- `python -m unittest tests.test_horarios_service tests.test_users`: 45/45.

## Fase 2: programación semanal/mensual

### Modelo separado

Se agregaron:

- `programaciones_horario`: período, sede, turno, área, estado y publicación.
- `asignaciones_horario`: asignaciones planificadas y huecos abiertos.
- `plantillas_horario`: plantillas por sede/turno/área.
- `excepciones_horario`: solicitudes de excepción con bloqueo/auditoría.
- `avisos_horario_publicacion`: aviso y confirmación de lectura por ficha.

Estas tablas no alteran marcaciones reales ni horarios planificados existentes.

### Ciclo de estados

`Borrador` → `En revisión` → `Publicado` → `Modificado` → `Cerrado`.

Guardar una programación publicada la convierte en `Modificado`. Publicar
valida todos los bloqueos duros y genera un aviso de lectura por cada ficha
asignada. El trabajador confirma desde el API; el usuario debe estar vinculado
a una ficha.

### Bloqueos validados en servidor

- Cruce de turnos en la misma fecha.
- La misma persona simultáneamente en dos sedes.
- Vacaciones o descanso médico.
- Persona cesada/baja/inactiva.
- Descanso menor a 12 horas entre turnos consecutivos.
- Más de 48 horas semanales.

Las alertas visuales incluyen turnos abiertos, dotación incompleta y feriados.
Los feriados siguen la regla de la Fase 1: Oficina/Producción descansa y
Restaurante puede laborar.

Admin de sede solo propone excepciones. RR. HH. / Admin General aprueban
excepciones con motivo obligatorio y sin aprobación propia del solicitante.

### Prueba local paso a paso

1. Crear o activar usuarios Admin de Sede, RR. HH. y un trabajador en SQLite.
2. Iniciar la aplicación Flask local.
3. Abrir `/horarios` e ingresar a la sección `Agenda`.
4. Seleccionar sede, turno y área.
5. Elegir fechas inicial/final y cargar trabajadores en la matriz.
6. Escribir horarios `08:00-17:00` en las celdas; el contador muestra horas
   acumuladas por trabajador.
7. Usar `Copiar semana`, `Rotar descansos` o `Turno abierto`.
8. Pulsar `Guardar`, luego `En revisión` y finalmente `Publicar`.
9. La publicación debe responder `422 publication_blocked` si encuentra
   cruces, doble sede, vacaciones, cesados, descanso insuficiente o exceso
   semanal. RR. HH. puede crear y aprobar una excepción con motivo.
10. Confirmar lectura desde
    `POST /api/horarios/programaciones/<id>/confirmar`.

### Verificación

- `node tests/horarios_regression_test.cjs`
- `python -m unittest tests.test_horarios_service tests.test_users`

Las pruebas Fase 2 cubren cruce de turno, doble sede, vacaciones y persona
cesada; todas deben ser bloqueadas por el servidor antes de publicar.

## Fase 3: marcación, incidencias y motor de horas

### Tres capas separadas

- **Horario planificado:** `horarios_planificados` y asignaciones de
  `programaciones_horario`.
- **Marcación real:** `marcaciones_asistencia`, con `origen`, `id_dispositivo`,
  `codigo_externo`, `timestamp_dispositivo`, `id_sede_destino`, `id_tramo`,
  `es_doblete` y `es_apoyo`.
- **Correcciones:** `solicitudes_correccion_marcacion` y
  `correcciones_marcacion` generan nuevas versiones sin alterar la marca
  original.

### Hoja de asistencia

La sección Asistencia muestra tabla compacta filtrable por fecha, sede, turno
y trabajador. Incluye Entrada, salida a refrigerio, regreso y salida, origen
Manual/ZKBioLink/API, cálculo resumido y semáforo. El sistema marca
duplicados e incompletos.

`asistencia_service.py` expone:

- `GET/POST /api/asistencia/marcaciones`
- `GET /api/asistencia/calculo`
- `GET/POST /api/asistencia/incidencias`
- `GET /api/asistencia/incidencias/<id>/adjunto`

La marcación manual conserva el campo `origen='manual'`. ZKBioLink podrá
llenar los campos preparados sin cambiar la estructura.

### Incidencias privadas

`incidencias_laborales` admite Tardanza, Falta, Permiso, Descanso médico,
Licencia, Suspensión, Abandono de turno y Salida anticipada.

Los adjuntos deben ser PDF/JPG/PNG y no superar 5 MB. Se guardan en
`instance/rrhh_private/incidencias`, fuera de `/static`, y se sirven mediante
ruta autenticada. Admin de sede no recibe diagnósticos médicos ni adjuntos
sensibles; RR. HH. / Admin General sí.

### Motor de cálculo

Los resultados se exponen por separado:

- Programadas
- Presencia
- Efectivas
- Tardanza y tolerancia
- Salida anticipada
- Exceso Pendiente/Autorizado/Observado
- Minutos nocturnos
- Saldo

Ejemplo base `12:00-20:45`, 45 minutos de refrigerio, entrada `12:12`,
refrigerio `16:00-16:45` y salida `21:30`: presencia 558 min, efectivas 513,
programadas 480, tardanza 12, exceso 45 y saldo +33.

### Correcciones

Admin de sede puede crear una solicitud con motivo/evidencia. No puede borrar
ni editar la marca original ni aprobar su propia solicitud. RR. HH. / Admin
General aprueban y crean una versión nueva conservando antes/después y auditoría.

### Prueba local paso a paso

1. Ejecutar la aplicación Flask local.
2. Iniciar como Admin de Sede y abrir `/horarios`, sección Asistencia.
3. Elegir fecha, sede y turno.
4. Registrar Entrada, salida/retorno de refrigerio y Salida.
5. Repetir el mismo tipo/tramo para comprobar el bloqueo duplicado.
6. Confirmar que una marca incompleta queda resaltada.
7. Proponer una corrección con lápiz y motivo.
8. Aprobarla como RR. HH. distinto al solicitante.
9. Crear una incidencia `Descanso médico` con PDF/JPG/PNG máximo 5 MB.
10. Entrar como Admin de sede y confirmar que solo ve tipo/estado.
11. Entrar como RR. HH. / Admin General y validar descarga del adjunto.

### Verificación

- `node tests/horarios_regression_test.cjs`: 20/20.
- `python -m unittest tests.test_horarios_service tests.test_users`: 49/49.
- `python -m unittest tests.test_asistencia_service`: 7/7.

## Fase 4: solicitudes, vacaciones, cobertura e intercambios

### Entidades nuevas

- `solicitudes_laborales`: vacaciones, apoyos e intercambios con flujo,
  plazo, aprobador titular/suplente y opinión de sede.
- `historial_solicitudes_laborales`: transiciones y motivo inmutable.
- `reservas_cobertura`: reserva temporal de candidato, sede y horario.
- `saldos_vacacionales`: saldo, gozados y pendientes por ficha/año.
- `notificaciones_solicitudes`: avisos al solicitante, sedes y RR. HH.

### Vacaciones

Estados obligatorios:

`Borrador → Enviada → Observada → Aprobada/Rechazada/Anulada → En goce → Gozada`.

La solicitud guarda el período sin modificar el horario oficial. La vista
previa calcula 30 días para régimen General y 15 para MYPE, cruces vacacionales
y cobertura mínima.

Admin de sede envía con opinión. RR. HH. / Admin General observan, aprueban
o rechazan con motivo. Al aprobar se descuentan días y se bloquean fechas en
`horarios_planificados`. Nadie puede aprobar su propia solicitud.

### Buscar quién cubre

El servidor clasifica candidatos en:

- Libres.
- Posibles con condición: doblete, sobretiempo o apoyo.
- No disponibles con motivo exacto.

La reserva es temporal y bloquea simultaneidad para el mismo candidato,
fecha y horario. Al expirar puede reservarse nuevamente.

Si origen y destino tienen razones sociales distintas, el apoyo queda marcado
como `Requiere revisión legal` y no se aplica automáticamente.

### Intercambios

A solicita, B acepta y el servidor valida habilidad, descanso, horas y cruces.
Admin de sede aprueba intercambios locales que cumplen reglas. Intercambios
entre sedes o con sobretiempo requieren RR. HH. / Admin General.

### Bandeja Solicitudes

La pestaña incluye filtros Pendientes, Vacaciones, Apoyos e Intercambios,
antigüedad, plazo, semáforo y acciones compactas. La UI sirve para operar;
todas las decisiones se vuelven a validar en los endpoints.

### Prueba local paso a paso

1. Iniciar sesión como Admin de Sede.
2. Crear una solicitud de vacaciones y revisar el preview.
3. Enviar con opinión y confirmar que el horario oficial no cambió.
4. Resolver como RR. HH. distinto al solicitante.
5. Verificar el saldo descontado y los días bloqueados.
6. Buscar cobertura desde Agenda y revisar los tres grupos.
7. Reservar un candidato y repetir para comprobar el conflicto.
8. Crear apoyo con distinta razón social y revisar el estado legal.
9. Crear intercambio entre sedes o con sobretiempo y verificar escalamiento.

### Verificación

- `node tests/horarios_regression_test.cjs`
- `python -m unittest tests.test_horarios_service tests.test_users`
- `python -m unittest tests.test_asistencia_service`
- `python -m unittest tests.test_solicitudes_service`

## Cuentas locales para revisión

- Admin General: `admin` / `Punto29Admin2026`
- RR. HH.: `rrhh_demo` / `Punto29Demo2026`
- Admin Sede 17: `admin17` / `Punto29Demo2026`
- Admin Sede 20: `admin20` / `Punto29Demo2026`
- Cocinero Sede 17: `cocina17` / `Punto29Demo2026`
- Cajera Sede 17: `caja17` / `Punto29Demo2026`
- Cocinero Sede 20: `cocina20` / `Punto29Demo2026`
- Cajera Sede 20: `caja20` / `Punto29Demo2026`

Las cuentas son locales de prueba. El login fue comprobado incluyendo la
validación CSRF. Las cuentas demo tienen ficha vinculada y aparecen en
Agenda/Personal.

## Fase 5: cierres, reportes y exportación

### Entidades y snapshot

- `periodos_cierre`: corte quincenal/mensual, sede, estado y versión.
- `snapshots_periodo`: datos y parámetros congelados al cerrar.
- `conformidades_periodo`: conformidad/observación del trabajador.

Un periodo cerrado no se recalcula ante cambios posteriores de parámetros.
Solo RR. HH./Admin General puede reabrirlo con motivo. Cada reapertura
incrementa la versión y queda registrada en auditoría.

### Flujo

`Abierto → Enviado a cierre → Cerrado / Bloqueado → Reabierto`.

Admin de sede crea/envía. RR. HH./Admin General cierra. El checklist previo
detecta marcas incompletas, duplicadas, correcciones pendientes y solicitudes
sin resolver.

### Reportes

La pestaña Reportes permite periodo, sede, área, puesto y estado. Presenta
horas programadas/efectivas/saldo, tardanzas, faltas, permisos, médicos,
sobretiempo 25%/35%, nocturnas, feriados, apoyos y dotación.

Sueldos/costos individuales se exponen solo a RR. HH./Admin General y al
propio trabajador.

### Exportación

- Excel: Resumen General, Detalle por Trabajador, Apoyos e Incidencias.
- PDF: encabezado Punto 29 y pie de firma/conformidad.
- CSV/XLSX planilla: DNI, trabajador, razón social, régimen, faltas,
  tardanzas, sobretiempo, nocturnas, feriados y observaciones.

### Prueba local paso a paso

1. Abrir `/horarios`, sección Reportes.
2. Crear periodo mensual o quincenal.
3. Enviar a cierre como Admin de Sede.
4. Resolver el checklist y cerrar como RR. HH./Admin General.
5. Intentar editar asistencia o programación dentro del periodo cerrado.
6. Cambiar parámetros posteriores y comprobar el snapshot.
7. Reabrir con motivo obligatorio.
8. Registrar conformidad del trabajador.
9. Exportar Excel, PDF y planillas.
10. Comprobar aislamiento al exportar otra sede.

## Refactor UX/UI minimalista

Controles de 40 px, radio de 8 px, texto en una sola línea y transición de
150 ms. Los controles secundarios usan outline blanco y el primario usa carbón.
El icono de Importar Excel es SVG lineal de 18 px.

La leyenda distingue D/N y estados con colores únicos: Trabajo esmeralda,
Descanso pizarra, Permiso ámbar, Falta rojo, Vacaciones cian, Doblete morado
y Apoyo índigo oscuro.

Tablas reemplazan vacíos por — o Sin asignar. Áreas, puestos y cargos usan
Title Case limpio. Personal por sede suma 100 % y ofrece Sin sede asignada.

Solicitudes tiene Empty State centrado. Cargos y áreas usa footer sticky.
Asistencia tiene tooltips claros. Reportes usa grid full-width. El módulo
incluye skeleton de carga y estados activos de tabs.

## Corrección responsive de Asistencia y Reportes

Asistencia separa el título/subtítulo de la barra de filtros. En escritorio,
Fecha, Sede y Turno quedan en una fila y Exportar CSV se alinea a la derecha.
En móvil, los controles usan ancho completo o dos columnas y el botón ocupa
toda la fila.

Los botones Exportar usan 40 px de alto, radio 8 px, overflow oculto y fondo
carbón limpio. La animación externa con capas blancas/doradas fue eliminada.

Reportes coloca título/subtítulo arriba y el panel de periodos, filtros,
KPIs, tabla y exportaciones debajo a ancho completo. Las tarjetas se apilan
limpiamente en pantallas móviles.

## Agenda matriz semanal/quincenal

Cada asignación sede/turno puede guardar puestos con prioridad, dotación normal
y dotación Rush. La tarjeta usa footer sticky y scroll interno limitado.

La Agenda presenta puestos ordenados por prioridad, columnas de días,
cobertura normal/Rush y resumen de mañana, tarde/noche y horas totales.
Los domingos, feriados y fechas especiales aplican automáticamente dotación Rush.

El modal diario tiene un único selector pastel: Trabajo, Descanso, Permiso,
Vacaciones, Doblete y Apoyo. Falta no se programa; se registra en Asistencia.
Los días con asistencia real quedan bloqueados, con candado e icono del resultado.

Los botones dorados de descarga fueron retirados de HorarioPro. Solo queda
el botón oscuro compacto de 40 px y el panel dorado secundario se oculta
completamente para evitar asimetrías visuales.

## UI local: diálogos, asignaciones y cascada — 27/12/2026

Trabajo local, sin commit ni push. No se modificó backend en esta tarea:
se reutilizan los endpoints existentes. No se editó `app.py` ni la lógica o
vistas de Pedidos, Checklist, Arqueo, Inventario, Dashboard Inventario,
Movimientos o Cupones. Los cambios previos del workspace se conservan.

### Diálogos y asistencia

Inventario inicial: **35 llamadas** (26 `alert`, 7 `prompt`, 2 `confirm`)
en `templates/horarios/js/app.js` y `storage.js`. Se reemplazaron todas.
`js/dialogos.js` ofrece un modal propio con `<dialog>`, título, icono,
descripción, Cancelar/Guardar y campos tipados. Cancelar/Escape no guardan;
el foco vuelve al control anterior. El envío evita doble clic y conserva
campos y mensaje de error si la API falla. No sobrescribe APIs del navegador.

Las cuatro marcaciones de Asistencia muestran trabajador, sede, turno programado,
fecha, hora sugerida y motivo/nota opcional. Las entradas/salidas toman la hora
programada; refrigerio sugiere la hora actual de Lima. Los badges informativos
usan tolerancias vigentes de `/api/rrhh/parametros`; la referencia del turno
se indica como provisional mientras no se dispone de esos parámetros.
El regreso compara con la salida a refrigerio registrada. La salida a
refrigerio no inventa una hora programada cuando no existe.

La corrección consulta `/api/asistencia/marcaciones` por fecha y sede y permite
elegir la marca/tipo/tramo. Muestra anterior/nuevo y requiere motivo; conserva
el tipo real en `/api/rrhh/correcciones`, sin sustituirlo siempre por Entrada.
La aprobación y conservación de la marca original siguen en el servidor.

Los demás motivos (cierres y solicitudes), eliminación de catálogo y sede de
apoyo usan también modales propios. Los mensajes informativos/errores usan
toasts con título e icono. `css/dialogos.css` concentra colores y controles;
`agenda.html` carga los recursos con una versión nueva para evitar caché antigua.

### Asignaciones de áreas y puestos

El formulario de asignaciones tiene un cuerpo con scroll y un footer hermano,
fuera de ese scroll. El botón ya no se superpone a los checkboxes. Áreas y
puestos tienen listas con altura máxima y scrollbar discreto. Los puestos
incluyen badge del área y se filtran por las áreas marcadas, con contadores.
Desmarcar un área desmarca sus puestos para no guardar referencias incoherentes.
Los checkboxes tienen foco dorado fino y checkmark carbón.

### Nuevo/Editar trabajador

- Fila 1: Sede actual, Turno habitual, Día de descanso.
- Fila 2: Área, Puesto/Subárea, Cargo principal, Estado.
- Fila 3: Otros cargos.

Las áreas habilitadas por sede/turno se priorizan y etiquetan. El puesto solo
lista subáreas del área elegida. Si existe un único cargo vinculado al puesto,
se completa automáticamente y aparece la etiqueta de vínculo; si existen
varios, se elige explícitamente. El cargo se identifica por ID para evitar
ambigüedad de nombres y se excluye de Otros cargos. Al editar, la cadena se
precarga; al reabrir se reemplazan los handlers para evitar escuchas duplicadas.

### Verificación ejecutada

- `node tests/horarios_regression_test.cjs`: **20/20**.
- `node tests/horarios_ui_test.cjs`: **OK**, cascada, precarga, exclusión de cargo,
  asignaciones, cuatro tipos de marcación, cancelación, motivo obligatorio,
  errores sin pérdida de datos y corrección con fecha/tipo originales.
- `python -m unittest tests.test_horarios_service tests.test_users`: **49/49**
  con el intérprete aislado disponible; `python` no está en PATH y `.venv`
  referencia una instalación ausente. Comando equivalente ejecutado:

```powershell
.\.codex-test-deps\python-runtime\python.exe -c "import sys,runpy; sys.path[:0]=['.', '.codex-test-deps/python313', '.venv/Lib/site-packages']; sys.argv=['unittest','tests.test_horarios_service','tests.test_users']; runpy.run_module('unittest',run_name='__main__')"
```

Se verificó sintaxis JavaScript y ausencia de llamadas nativas con:

```powershell
rg -n '\b(prompt|alert|confirm)\s*\(' templates/horarios
```

La búsqueda no devuelve coincidencias. Las pruebas usan DOM simulado y SQLite
en memoria; no sustituyen una revisión visual en un navegador real.

### Cómo probar los tres cambios en local

1. **Diálogos:** abrir `/horarios` y recargar. En Asistencia elegir fecha y sede,
   pulsar Entrada, Salida a refrigerio, Regreso y Salida. Revisar trabajador,
   turno, hora y nota; probar Cancelar antes de guardar una marca de prueba.
   Cambiar la entrada más allá de la tolerancia para ver el badge. Con una
   marca existente, pulsar el lápiz, elegir marca, cambiar hora y comprobar que
   no permite guardar sin motivo. Confirmar que muestra anterior/nuevo.
2. **Asignaciones:** como Admin General abrir Cargos y áreas. En «Áreas y puestos
   por sede y turno», marcar un área, comprobar badges y contadores, desplazar
   ambas listas y verificar que Guardar asignación permanece separado. Desmarcar
   el área y comprobar que sus puestos se desmarcan. Guardar y recargar.
3. **Trabajador:** abrir Nuevo trabajador. Elegir sede/turno, área y puesto;
   comprobar cargo automático y etiqueta cuando existe un vínculo único.
   Verificar que el cargo principal no aparece en Otros cargos. Cambiar de área
   y comprobar que no quedan puestos de la anterior. Editar una ficha existente
   y revisar la precarga de toda la cadena, incluidos otros cargos.

## Corrección visual de Agenda — 27/12/2026

Se eliminó el overlay skeleton persistente que podía cubrir la pestaña Agenda
y volver visualmente transparentes sus controles. El contenedor semanal ya no
incluye cabeceras estáticas obsoletas; `agenda-matriz.js` genera la matriz real.
Los assets usan `20261227-agenda-fix-4` para evitar caché antigua.

## Reparacion de esquema local de Asistencia

El endpoint de contexto de Agenda podia devolver HTTP 500 y HTML porque el
SQLite existente no tenia columnas que el modelo actual de marcaciones y
planificacion ya requiere. `rrhh_schema_service.py` agrega al iniciar solo las
columnas que falten, con valores predeterminados compatibles. No reconstruye
tablas ni borra o sobrescribe marcas. Tambien completa los dos campos
opcionales de evidencia de solicitudes de correccion.

La migracion se ejecuto en `instance/mi_app.db` y
`/api/horarios/agenda-contexto` responde `200 application/json`. La prueba
automatizada incluye una marca previa y confirma que permanece intacta. Para
probar la vista, recargar `/horarios` con Ctrl+F5 y abrir Agenda; ya no debe
aparecer `Unexpected token '<'`.

Verificacion:

- `python -m unittest tests.test_rrhh_schema_service tests.test_horarios_service tests.test_users`
- `node tests/horarios_regression_test.cjs`

## Rediseño Asistencia del día, Confirmación/Bloqueo y Trabajadores DNI upsert — 27/12/2026

Trabajo estrictamente local (sin commit ni push). No se modificó `app.py` ni
la lógica, matemática o vistas de Pedidos, Checklist, Arqueo de caja, Inventario,
Dashboard Inventario, Movimientos ni Validador de cupones.

### Parte 1: Asistencia del día y bloqueo por confirmación

- **Barra superior en una fila:** `Fecha` | `Sede` | `Turno` | `Exportar CSV` |
  `Confirmar asistencias` (y `Desbloquear` visible para RR. HH. / Admin General
  cuando la asistencia está confirmada).
- **CSS corregido en todos los anchos:** las anulaciones de botones y barras
  ahora viven fuera de `@media (max-width: 1100px)` en `css/dialogos.css`,
  eliminando la capa/borde amarillo superpuesto de `.p29-download-button`.
- **Nuevo orden de columnas:** `Puesto` (ordenado por prioridad en
  `asignacionesCatalogo`), `Trabajador` (avatar circular con iniciales),
  `Turno` (badge Día/Mañana amarillo con `fa-sun`, Noche azul con `fa-moon`,
  Personalizado naranja con `fa-clock`), `Entrada prog.`, `Entrada real`,
  `Salida ref.` y `Regreso ref.` (dinámicos según refrigerio configurado o
  marcas existentes; `No aplica` discreto si no corresponde a la fila),
  `Salida prog.`, `Salida real`, `Cálculo` (chips compactos `Efectivas`,
  `Tardanza`, `Exceso`), `Estado` (paleta pastel: `Asistió`, `Tardanza`,
  `Incompleto`, `Falta`, `Confirmada` con `fa-lock`), `Acciones` (iconos
  `34px x 34px`, mínimo `32px x 32px`, hover carbón/dorado y tooltips).
- **Confirmar asistencias (bloqueo real en servidor):**
  - Nuevo modelo SQL `ConfirmacionAsistencia` (`confirmaciones_asistencia`).
  - Rutas nuevas en `horarios_module.py`: `GET /api/asistencia/confirmaciones`,
    `POST /api/asistencia/confirmar`, `POST /api/asistencia/desbloquear`.
  - Validación por modal propio `<dialog>` de Punto 29 (sin `window.confirm`).
  - `admin_sala` queda bloqueado (`403 attendance_confirmed_locked`) en
    `/api/asistencia/marcaciones`, `/api/rrhh/marcaciones` y
    `/api/rrhh/correcciones`, y tampoco puede desbloquear
    (`403 forbidden_unlock_role`).
  - RR. HH. / Admin General pueden desbloquear o editar exigiendo `motivo`
    obligatorio, incrementando `version` y dejando registro inmutable en
    `auditoria_rrhh`.

### Parte 2: Trabajadores + Importar/Exportar por DNI

- **Cabecera limpia:** `Agregar trabajador`, `Molde Excel`, `Importar Excel` y
  `Exportar Excel` comparten una sola barra uniforme sin doble borde
  amarillo/blanco.
- **Filtros en una fila:** `Buscar (Nombre, DNI...)` | `Sede` | `Turno` |
  `Área` | `Subárea / Puesto` (dinámico según el `Área` elegida) | `Estado`
  (`Activo`, `Vacaciones`, `Cesado`, `Inactivo`).
- **Tabla renovada:**
  - `Descanso` nunca muestra `undefined`: chip neutro con el día válido o
    `Sin asignar`.
  - Avatar circular en tonos suaves por área/sede, chips discretos de `Cargo` y
    `Área`, badges de `Turno` con sol/luna/reloj, semáforo de `Estado`
    (`Activo` verde, `Cesado`/`Inactivo` gris, `Vacaciones` lila) y acciones
    `34px x 34px`.
- **Upsert inteligente por DNI:**
  - Implementado en `personal_service.import_workers_upsert()`.
  - `DNI` es el identificador único: actualiza trabajadores existentes sin
    duplicar ni perder `id`/`usuarioId`/historial, y crea los nuevos.
  - Valida revisión antes de ejecutar `ensure_role_catalog()` para evitar
    falsos conflictos `409`.
  - Valida cada fila individualmente (DNI vacío, DNI duplicado en el archivo,
    área/subárea/sede/turno/cargo/descanso/estado inválidos) sin detener las
    filas válidas.
  - Al finalizar muestra un modal resumen propio (`abrirResumenImportacionHorarios`)
    con **Creados**, **Actualizados** y tabla de **Errores**.
  - Exportación y molde Excel actualizados con columna `Subarea / Puesto`.

### Verificación ejecutada

- `node tests/horarios_regression_test.cjs`: **20/20**.
- `node tests/horarios_ui_test.cjs`: **OK** (orden de columnas, fila única,
  badges sol/luna/reloj, botones limpios, cascada de subárea, `Descanso` sin
  `undefined`, modal resumen de importación y ausencia de `alert`/`prompt`/`confirm`).
- `python -m unittest tests.test_horarios_service tests.test_users tests.test_asistencia_service tests.test_rrhh_schema_service`: **63/63**.
  Incluye pruebas nuevas de bloqueo al confirmar asistencia y upsert por DNI.

### Cómo probar ambas vistas en local

1. Reiniciar la app local para que `db.create_all()` cree
   `confirmaciones_asistencia`, y recargar `/horarios` con `Ctrl+F5`
   (assets `?v=20261227-ui-v5`).
2. **Asistencia del día:**
   - Verificar que `Fecha`, `Sede`, `Turno`, `Exportar CSV` y
     `Confirmar asistencias` aparezcan en una sola fila y sin bordes amarillos
     superpuestos.
   - Comprobar el orden de columnas (`Puesto` → `Acciones`), los badges de
     turno (sol/luna/reloj), refrigerio dinámico y botones de acciones grandes.
   - Como `admin17`, pulsar `Confirmar asistencias` → confirmar en el modal
     propio → verificar badge `Confirmada` con candado y botones bloqueados
     (también rechazado con `403` en API).
   - Como `rrhh_demo` o `admin`, entrar a la misma fecha/sede/turno y probar
     `Desbloquear` con motivo obligatorio (o editar con motivo).
3. **Trabajadores:**
   - Verificar la barra uniforme (`Agregar trabajador`, `Molde Excel`,
     `Importar Excel`, `Exportar Excel`) sin doble borde.
   - Verificar los 6 filtros en una fila y que al cambiar `Área` se actualice
     `Subárea / Puesto`.
   - Confirmar que `Descanso` nunca muestre `undefined` (`Sin asignar` cuando
     falta dato).
   - Como `admin`, descargar `Molde Excel`, preparar una fila con DNI existente
     (modificada), una fila con DNI nuevo y una fila con error (ej. DNI vacío o
     área inválida), importar y revisar el modal resumen de creados, actualizados
     y errores.

## Agenda tabla real (paleta oficial), leyenda y datos demo — 27/12/2026

Trabajo local sin commit ni push. No se modificó `app.py` ni Pedidos, Checklist,
Arqueo, Inventario, Dashboard Inventario, Movimientos o Validador de cupones.

### 1. Estructura de tabla real con paleta oficial Punto 29
- Paleta aplicada en `templates/horarios/css/agenda-matriz.css`: crema `#f4eee1`,
  dorado `#e5c77f`, gris medio `#666666` y carbón `#333333`.
- `border-collapse: collapse` y bordes claros `1px solid #d9d0be` en todas las
  celdas, filas y columnas.
- Cabeceras con fondo `#333333`, texto `#f4eee1` y borde inferior `2px solid
  #e5c77f`; columna **Hoy (`27/12`)** resaltada en `#e5c77f` con texto `#333333`
  y etiqueta `Hoy`.
- Filas de `Cobertura por día` / subgrupos de puesto en `#f4eee1` con borde
  superior oscuro (`2px solid #333333`).
- Zebra sutil (`#ffffff` / `#fcfaf5`) en filas de trabajadores y columnas de
  resumen (`T. Mañanas`, `T. Tardes/Noches`, `Total horas / Pactadas`) con fondo
  `#f4eee1` y borde izquierdo `2px solid #e5c77f`.

### 2. Leyenda sincronizada (100% real)
- **D · Día / Mañana:** amarillo pastel + `fa-sun`.
- **N · Noche:** azul pastel + `fa-moon`.
- **Personalizado:** naranja pastel + `fa-clock`.
- **Trabajo:** verde menta suave / texto verde oscuro.
- **Descanso:** crema `#f4eee1` / texto `#666666`.
- **Permiso:** celeste suave / texto azul.
- **Vacaciones:** lila suave / texto morado.
- **Doblete:** melocotón/naranja suave / texto naranja oscuro.
- **Apoyo:** aqua/turquesa suave / texto verde azulado oscuro.
- **Falta (solo días pasados / Asistencia):** rojo rosado suave / texto rojo oscuro.

### 3. Días pasados (`< hoy`) con resumen real de Asistencia
- `horarios_service.py`: `attendance_outcomes()` ahora detecta `incompleto`
  cuando falta entrada **o** falta salida, y devuelve `minutosTrabajados`.
- `agenda-matriz.js`: diferencia visualmente los días `< 2026-12-27` con franja
  superior gris (`#666666`), icono `fa-lock` y resumen real (`Asistió · 5.5h`,
  `Tardanza 12m`, `Falta`, `Descanso`, `Sin marca completa`, `Sin marca`),
  manteniendo debajo la línea `Plan: ...`.

### 4. Datos de prueba cargados en local (`instance/mi_app.db`)
- **Descansos:** los **19/19** trabajadores tienen `diaDescanso` asignado
  (`REST_NONE_COUNT: 0`), sin `undefined`.
- **Asistencia pasada (`2026-12-21` a `2026-12-26`):** 71 marcaciones SQL en
  `marcaciones_asistencia`, 3 incidencias `Falta` en `incidencias_laborales` y
  72 registros en `agenda_persistencia.asistencias`.
- **Distribución verificada (`attendance_outcomes`):** `asistio`: 40,
  `descanso`: 12, `tardanza`: 11, `falta`: 5, `incompleto`: 4.
- **Cómo verificar en local:** recargar `/horarios` con `Ctrl+F5`
  (`?v=20261227-ui-v6`):
  - **Agenda:** revisar cabecera `#333333`/`#e5c77f`, `Hoy 27/12` dorado,
    zebra, columnas resumen separadas, leyenda corregida y celdas del `21/12` al
    `26/12` con candado y resumen real (por ejemplo en **Producción**,
    `Administrador General` tiene `Asistió · 5.5h` el `21/12`, `Tardanza 12m` el
    `22/12`, `Descanso` el `23/12`, `Sin marca completa` el `25/12`; `RR. HH.
    Demo` tiene `Descanso` el `22/12`, `Falta` el `24/12`, `Tardanza 12m` el
    `26/12`).
  - **Asistencia:** seleccionar fechas del `2026-12-21` al `2026-12-26` y sede
    **Producción**, **Sede 17** o **Sede 20** para ver marcas puntuales,
    tardanzas, faltas, descansos e incompletas.
  - **Trabajadores:** verificar que los 19 trabajadores muestren día de descanso
    real en chip neutro (cero `undefined`).

### Verificación ejecutada
- `node tests/horarios_regression_test.cjs`: **20/20**.
- `node tests/horarios_ui_test.cjs`: **OK**.
- `python -m unittest tests.test_horarios_service tests.test_users tests.test_asistencia_service tests.test_rrhh_schema_service`: **64/64**.

## Pulido visual y funcional de Agenda de horarios — 27/12/2026

Trabajo estrictamente local, sin commit ni push. No se modificó `app.py` ni
Pedidos, Checklist, Arqueo de caja, Inventario, Dashboard Inventario,
Movimientos ni Validador de cupones. Assets actualizados a `?v=20261227-ui-v7`
(se agregó `?v=` a `calendario.js`).

### Cambios realizados (`templates/horarios/`)
1. **Contraste de `thead` (`css/agenda-matriz.css`):**
   - Causa raíz: `static/css/style.css` aplica `table thead th, table th { color: #1f2937 !important; }`.
   - Se forzó `color: #f4eee1 !important` y `background: #333333 !important` en `.agenda-matrix thead th`, manteniendo **Hoy** con `background: #e5c77f !important` y `color: #333333 !important`. También se protegieron los `<th>` de `tbody` (`#333333` / `#666666`).
2. **Badge de turno vertical y condicional (`css/agenda-matriz.css`, `js/agenda-matriz.js`):**
   - `.plan-cell` usa `display: flex; flex-direction: column; align-items: center; justify-content: center; overflow: hidden;` para que el contenido nunca se salga del cuadro.
   - El badge de turno (`.cell-shift-line`) se muestra **debajo** del estado, más grande y legible (`10px`, `padding: 3px 8px`), con `fa-sun` (amarillo pastel), `fa-moon` (azul pastel) o `fa-clock` (naranja pastel).
   - Solo se renderiza cuando no hay turno filtrado (`Todos` / `turnoId === 0`); al filtrar solo **Día** o solo **Noche**, se oculta para mantener la tabla limpia.
   - En días pasados, el candado y estado se agrupan en `.past-state-line`, el badge condicional queda debajo y la nota `Plan: <estado>` sin duplicar el turno.
3. **Filtro `Turno` mejorado (`agenda.html`, `css/agenda-matriz.css`, `js/calendario.js`, `js/app.js`):**
   - Botón `Todos` + botones `Día` (`fa-sun` ámbar, fondo amarillo pastel `#fff9e3`, borde `#e5c77f`) y `Noche` (`fa-moon` azul oscuro, fondo azul pastel `#eef4fd`, borde azul `#8ab4e8`).
   - Hacer clic en el botón activo (`Día` o `Noche`) lo deselecciona y vuelve a `Todos` para comparar ambos turnos.
   - En modo `Todos`, la Agenda muestra puestos, trabajadores y cobertura sumada de la sede.
4. **Sin comentario superior (`js/agenda-matriz.js`):**
   - Se eliminó el `<caption>` informativo de rango/asistencia sobre la tabla.
5. **Título de periodo/mes al paginar (`js/agenda-matriz.js`, `js/calendario.js`, `agenda.html`):**
   - Se corrigió el selector erróneo `#calendarTitle` (no existía en el HTML) por `#calendarMonth`.
   - `renderizarAgendaMatriz()` actualiza `#calendarMonth` de forma inmediata antes y después de consultar el contexto, cubriendo semanas, quincenas y meses, incluidos cambios de año (`28 Diciembre 2026 – 3 Enero 2027`, `1 – 15 Enero 2027`, `Enero 2027`).

### Verificación ejecutada
- `node tests/horarios_regression_test.cjs`: **20/20**.
- `node tests/horarios_ui_test.cjs`: **OK** (incluye checks de los 5 ajustes).
- Verificación JSDOM de comportamiento (toggle de turnos, badges condicionales, cobertura sumada, sin caption, paginación y cambio de año): **OK**.
- `python -m unittest tests.test_horarios_service tests.test_users`: **54/54**.

### Qué probar en el navegador tras `Ctrl+Shift+R`
1. Abrir `/horarios` → **Agenda de horarios** y recargar con `Ctrl+Shift+R` (`?v=20261227-ui-v7`).
2. Confirmar que el encabezado oscuro (`Puesto`, `Trabajador`, fechas, `T. Mañanas`, `T. Tardes/Noches`, `Total horas / Pactadas`) tenga texto claro `#f4eee1` legible, y **Hoy (`27/12`)** destaque en dorado `#e5c77f` con texto carbón `#333333`.
3. Confirmar que ya no aparezca el texto `"2026-12-21 — 2026-12-27 · Horas planificadas..."` arriba de la tabla.
4. Probar el filtro **Turno**:
   - En **`Todos`** (activo por defecto): se ven ambos turnos y cada celda muestra el **badge de turno debajo** del estado (sol amarillo, luna azul o reloj naranja), sin salirse del cuadro.
   - Al elegir **`Día`** o **`Noche`**: la tabla filtra ese turno y oculta el badge repetitivo dentro de las celdas.
   - Al volver a hacer clic en **`Día`** o **`Noche`** activo (o en **`Todos`**): vuelve a mostrar ambos turnos con badges.
5. Probar **`<`**, **`>`** y **`Hoy`** en vistas **Semanal**, **Quincenal** y **Mensual**: verificar que el título central (`#calendarMonth`) cambie de inmediato (ej. `21 – 27 Diciembre 2026` → `28 Diciembre 2026 – 3 Enero 2027`, `Diciembre 2026` → `Enero 2027`).

## Unificación Roles (Usuarios) y Cargos (Personal y Horarios) — 27/12/2026

Trabajo estrictamente local, sin commit ni push. No se modificó `app.py` ni
Pedidos, Checklist, Arqueo de caja, Inventario, Dashboard Inventario,
Movimientos ni Validador de cupones.

### 1. Fuente única en base de datos y backend
- **`roles` (`Rol` en `database.py`):** única tabla maestra para Roles y Cargos.
  Se agregaron columnas aditivas (migración idempotente en
  `rrhh_schema_service.py`):
  - `nombre_normalizado VARCHAR(80)`
  - `descripcion VARCHAR(255)`
  - `activo BOOLEAN NOT NULL DEFAULT TRUE`
- **`catalog_sync_service.py`:**
  - `find_duplicate_role()`: bloquea duplicados ignorando mayúsculas, tildes,
    espacios extra y guiones bajos (`RoleCargoConflictError` → HTTP `409`).
  - `save_role_cargo()`: crea o actualiza atómicamente el registro, mantiene
    el slug interno `nombre_rol` para RBAC, **preserva `permisos_rol`** cuando
    no se envían cambios de permisos, propaga `subarea` a `Usuario` y actualiza
    `agenda_persistencia` (`cargos`, `trabajadores`).
  - `set_role_cargo_estado()`: activa/desactiva sin borrar usuarios ni
    auditorías y protege `admin_general`.
  - `sync_master_from_agenda()`: crea `Rol` si se agrega un cargo desde
    Horarios, valida `areaId`/`subareaId` directamente contra SQL y rechaza
    duplicados (`409` en `guardar_agenda`).
- **`horarios_module.py`:** nuevos endpoints unificados:
  - `GET/POST /api/roles-cargos`
  - `PUT /api/roles-cargos/<id>`
  - `POST /api/roles-cargos/<id>/estado`
- **`operational.py`:** `/admin/permisos` delega `role` y `role_update` en
  `save_role_cargo()` y renderiza `role_cargo_items` reales.

### 2. Modal reutilizable único (`?v=20261227-ui-v8`)
- `static/css/role-cargo-modal.css` y `static/js/role-cargo-modal.js`
  (`window.abrirModalRolCargo`): paleta oficial Punto 29 (`#f4eee1`, `#e5c77f`,
  `#666666`, `#333333`), `<dialog>` nativo, sin `alert`/`prompt`/`confirm`.
- Campos: **Nombre del Rol / Cargo \***, **Área asociada \***,
  **Puesto / Subárea predeterminada** (opcional), **Descripción breve**,
  **Estado** y **Permisos de sistema** (editable para `admin_general`, solo
  lectura para `rrhh`).
- Reutilizado tanto en **`templates/admin/permisos.html`** (Roles y permisos)
  como en **`templates/horarios/agenda.html`** (Cargos y áreas).
- **`templates/admin/permisos.html`** y **`templates/admin/usuarios.html`**
  muestran `nombre_mostrar or role_label(nombre_rol)` en lugar de etiquetas
  fijas (`ROLE_LABELS`), por lo que renombrar un cargo actualiza de inmediato
  Usuarios, Matriz de permisos y Roles por área.
- **`templates/horarios/js/app.js`**: la cascada `Sede → Área → Puesto/Subárea
  → Cargo principal` refleja los nombres actualizados desde la fuente única y
  mantiene visible un cargo inactivo si ya estaba asignado al trabajador editado.

### 3. Reconciliación local (`instance/mi_app.db`)
- Migración ejecutada con `ensure_rrhh_schema` + `ensure_role_catalog`:
  **8 Roles = 8 Cargos**, **0 duplicados**, **0 usuarios huérfanos**,
  **0 trabajadores huérfanos**.

### 4. Cómo probar en local paso a paso
1. Recargar con `Ctrl+Shift+R` tanto `/admin/permisos` como `/horarios`.
2. **Crear Rol en Usuarios → verlo en Horarios:**
   - En `/admin/permisos`, pulsar **`+ Nuevo Rol / Cargo`**, crear
     `Supervisor Demo` con área `Sala` y descripción, y guardar.
   - Abrir `/horarios` → **Cargos y áreas**: verificar que `Supervisor Demo`
     aparezca con la misma área, descripción y estado `Activo`.
3. **Renombrar Cargo en Horarios → verlo en Usuarios sin perder permisos:**
   - En `/admin/permisos`, asignar un permiso (ej. `Arqueo` Ver/Editar) a un rol
     de prueba o abrir su modal en Horarios.
   - En `/horarios` → **Cargos y áreas**, editar `Supervisor Demo` con el lápiz
     (se abre el **mismo modal**) y renombrarlo a `Jefe de Turno`.
   - Volver a `/admin/permisos` y `/admin/usuarios`: verificar que muestre
     `Jefe de Turno` en la tabla, Matriz de permisos, Roles por área y columna
     `Rol`, conservando sus permisos y usuarios.
4. **Probar duplicados:**
   - Intentar crear o renombrar otro registro como `"  jefe   de turno "` o
     `"Cócínero"`: el modal debe mostrar el error inline `Ya existe un Rol /
     Cargo equivalente...` (`409`).
5. **Desactivar sin borrar historial:**
   - Desactivar `Jefe de Turno` en cualquiera de los dos módulos y confirmar que
     en el otro aparezca como `Inactivo` sin perder usuarios ni historiales.
6. **Cascada en Trabajadores:**
   - En `/horarios` → **Trabajadores** → Nuevo/Editar trabajador: verificar que
     `Sede → Área → Puesto/Subárea → Cargo principal` muestre los nombres
     renombrados correctamente.

## Fix `/api/roles-cargos`, `CustomSelect` y modal "Configurar día" — 27/12/2026

Trabajo estrictamente local, sin commit ni push. No se modificó `app.py` ni
Pedidos, Checklist, Arqueo de caja, Inventario, Dashboard Inventario,
Movimientos ni Validador de cupones.

### 1. Correcciones previas consolidadas
- **`GET /api/roles-cargos` (`500 → 200`):** faltaba importar `Rol` en
  `horarios_module.py`. Se eliminó el doble `?v=` de `url_for('static', ...)`
  en `agenda.html` y `permisos.html`.
- **`CustomSelect` Punto 29 (`?v=20261227-ui-v10`):**
  `templates/horarios/css/custom-select.css` y `js/custom-select.js` reemplazan
  todos los `<select>` nativos dentro de vistas y modales de Personal y
  Horarios (portal `position: fixed`, hover `#f4eee1`, seleccionado dorado con
  `✓`, sincronización por `MutationObserver` y descriptor de propiedad).
- **Chips de `Otros cargos`:** pastilla completa seleccionable con checkbox
  oculto y checkmark `✓` integrado.

### 2. Modal compacto "Configurar día" (`?v=20261227-ui-v11`)
- **Backend (`horarios_service.py`):**
  - `_is_night_shift()` y `_opposite_shift()`: detectan automáticamente el
    turno opuesto (`Día ↔ Noche`) al elegir **Dobleteo** y guardan ambos
    (`turnoId` + `segundoTurnoId`).
  - **Vacaciones:** admite rango `fechaInicio` / `fechaFin` (hasta 60 días) y
    guarda un registro por cada fecha del rango con
    `estadoAprobacion = 'en_proceso'`.
  - **Permiso** y **Apoyo:** exigen `motivo` obligatorio y guardan
    `estadoAprobacion = 'en_proceso'`. **Apoyo** exige además `sedeDestinoId`.
- **Frontend (`js/dialogos.js`, `js/agenda-matriz.js`, `css/agenda-matriz.css`, `agenda.html`):**
  - Resumen compacto arriba: **Trabajador**, **Puesto**, **Fecha** y **Turno habitual**.
  - **6 botones compactos con icono y color pastel:**
    1. **Trabajo** (`fa-briefcase`) — sin campos extra.
    2. **Descanso** (`fa-mug-hot`) — sin campos extra.
    3. **Permiso** (`fa-file-signature`) — solo `Motivo del permiso *` + stepper `1 → 2 → 3`.
    4. **Vacaciones** (`fa-umbrella-beach`) — solo `Fecha inicio *`, `Fecha fin *`, `Motivo / Observación (opcional)` + stepper `1 → 2 → 3`.
    5. **Dobleteo** (`fa-layer-group`) — solo aviso automático *"Se asignará automáticamente en Día y Noche para este día"*.
    6. **Apoyo** (`fa-people-carry-box`) — solo `Día / Fecha *`, `Turno *`, `Sede destino *`, `Motivo *` + stepper `1 → 2 → 3`.
  - **Stepper horizontal RR. HH.:** `1. En proceso` → `2. Visto` → `3. Aprobado / Rechazado` (paleta `#e5c77f`/`#333333` activo, verde aprobado, rojo rechazado, gris pendiente).
  - **Reflejo de Dobleteo en la Agenda:** aparece en filtro **Día**, aparece en filtro **Noche**, y en **Todos** se muestra como **Dobleteo** con ambos badges (`Día` sol + `Noche` luna) dentro de la celda.
  - Los `<select>` del modal (`Turno *`, `Sede destino *`) usan automáticamente `CustomSelect`.

### 3. Verificación ejecutada
- `node tests/horarios_regression_test.cjs`: **20/20**.
- `node tests/horarios_ui_test.cjs`: **OK**.
- `verify_configurar_dia.cjs` (JSDOM): **OK** (6 iconos, visibilidad dinámica de los 6 estados, stepper `1 → 2 → 3`, `CustomSelect` en modal, y Dobleteo en **Día**, **Noche** y **Todos**).
- `python -m unittest tests.test_horarios_service tests.test_users`: **56/56** (incluye test unitario de Dobleteo automático, Permiso, Vacaciones rango y Apoyo).

### 4. Cómo probar cada uno de los 6 botones tras `Ctrl+Shift+R`
1. Abrir `/horarios` → **Agenda de horarios** y recargar con **`Ctrl+Shift+R`**.
2. Hacer clic en una celda futura para abrir **Configurar día**:
   - **Trabajo** (`fa-briefcase`): el modal queda corto, solo con el resumen, los 6 botones y **Cancelar / Guardar**.
   - **Descanso** (`fa-mug-hot`): igual de corto, sin campos extra; al guardar queda como `Descanso`.
   - **Permiso** (`fa-file-signature`): muestra solo **`Motivo del permiso *`** y la línea de tiempo `1. En proceso → 2. Visto → 3. Aprobado / Rechazado`.
   - **Vacaciones** (`fa-umbrella-beach`): muestra **`Fecha inicio *`**, **`Fecha fin *`**, **`Motivo / Observación (opcional)`** y la línea de tiempo `1 → 2 → 3`. Al guardar varios días, se marcan todos en la Agenda.
   - **Dobleteo** (`fa-layer-group`): muestra solo el aviso naranja *"Se asignará automáticamente en Día y Noche para este día"*. Tras guardar:
     - En **`Todos`**: celda **Dobleteo** con badges de **Día** (sol) y **Noche** (luna).
     - En **`Día`**: el trabajador aparece listado ese día.
     - En **`Noche`**: ese mismo trabajador también aparece listado ese día.
   - **Apoyo** (`fa-people-carry-box`): muestra solo **`Día / Fecha *`**, **`Turno *`** (`CustomSelect`), **`Sede destino *`** (`CustomSelect`), **`Motivo *`** y la línea de tiempo `1 → 2 → 3`.

## Reglas de validación en "Sede destino" para Apoyo — 27/12/2026

Trabajo estrictamente local, sin commit ni push. No se modificó `app.py` ni el
diseño aprobado del modal **Configurar día**. Assets actualizados a
`?v=20261227-ui-v12`.

### Cambios aplicados
1. **Exclusión de la sede actual del trabajador:**
   - En `templates/horarios/js/agenda-matriz.js`: el selector **`Sede destino *`**
     filtra `Number(s.id) !== sedeOrigenId`, mostrando únicamente las demás
     sedes activas disponibles. También valida en cliente antes de enviar.
   - En `horarios_service.py`: `save_planning_day()` responde `400`
     (`same_site_support`) con *"La sede destino del apoyo debe ser distinta a
     la sede actual del trabajador."* y `validate_planning_configuration()`
     aplica la misma regla para cualquier `PUT /api/horarios/datos` directo.
2. **Placeholder oculto al abrir el dropdown:**
   - En `templates/horarios/js/agenda-matriz.js`: la opción vacía
     `"Seleccionar sede de destino"` se marca con `hidden = true` y
     `disabled = true` para que se muestre únicamente cuando el campo está
     cerrado y vacío.
   - En `templates/horarios/js/custom-select.js`: `buildOptions()` omite toda
     opción con `opt.hidden` o `(opt.value === '' && opt.disabled)`, dejando
     solo las sedes reales elegibles dentro del menú desplegable.

### Verificación ejecutada
- `node tests/horarios_regression_test.cjs`: **20/20**.
- `verify_configurar_dia.cjs` (JSDOM): **OK** (sede actual excluida y
  placeholder oculto en el dropdown abierto; solo `['Sede 20']`).
- `python -m unittest tests.test_horarios_service tests.test_users`: **56/56**
  (incluye rechazo `400 same_site_support` en `save_planning_day` y en `PUT`
  directo).

## Calendario interactivo "Fechas especiales / Rush" (2026–2027) — 27/12/2026

Trabajo estrictamente local, sin commit ni push. No se modificó `app.py` ni
Pedidos, Checklist, Arqueo de caja, Inventario, Dashboard Inventario,
Movimientos ni Validador de cupones. Assets en `?v=20261227-ui-v13`.

### 1. Backend (`horarios_service.py`, `horarios_module.py`)
- **`PERU_SPECIAL_DATES_2026_2027`** precargado de forma idempotente mediante
  `seed_peru_special_dates()` (respetando ediciones o eliminaciones previas
  gracias al flag `configuracion.fechasEspecialesPeruSeeded`):
  - **16** feriados oficiales de Perú **2026** y **16** de **2027**.
  - **10** fechas comerciales de alto consumo (restaurantes Perú) **2026** y
    **10** de **2027**.
  - Total: **52 registros globales** (`sedeId: null`).
- **Endpoints:**
  - `GET /api/horarios/fechas-especiales`
  - `PUT /api/horarios/fechas-especiales` (guardado en lote para
    `admin_general` y `rrhh`, `sedeId: null` = todas las sedes o `int` = sede
    específica, auditoría `fechas_especiales_lote` en `agenda_auditoria`,
    control de revisión optimista `409`).
- `validate_planning_configuration()` acepta `sedeId: null` para fechas
  globales.

### 2. Frontend (`templates/horarios/`)
- **`agenda.html`:** botón **`Fechas especiales`** con icono **`fa-star`**
  dorado (reemplaza `fa-sparkles`).
- **`css/fechas-especiales.css` y `js/fechas-especiales.js`:**
  - Selector de alcance **`Todas las sedes`** o una sede específica usando
    `CustomSelect` (editable por `admin_general` / `rrhh`).
  - Alternador de vista **`Mensual`** (`Lun–Dom`, `< >`, `Hoy`) y **`Anual`**
    (12 meses en cuadrícula compacta con salto directo `Ver mes`).
  - **Selección múltiple por clic:** resalta los días marcados con borde
    dorado `#e5c77f` y check `✓`.
  - **Barra de acción en lote:** **`Feriado nacional`**, **`Alta demanda /
    Rush`**, **`Domingo especial`**, **`Quitar fecha`**, **`Nombre / Evento`**
    opcional y botón único **`Guardar cambios`**.
  - Leyenda inferior compacta con los 4 estados visuales.
- **`js/agenda-matriz.js`:** `fechaDemanda()` aplica fechas globales (`sedeId
  == null`) y específicas a las alertas y dotaciones Rush de la Agenda, y
  habilita el botón para `admin_general` y `rrhh`.

### 3. Precarga y verificación ejecutada
- Precarga en `instance/mi_app.db`: **52 fechas** (`16` feriados 2026, `16`
  feriados 2027, `10` Rush 2026, `10` Rush 2027).
- `node tests/horarios_regression_test.cjs`: **20/20**.
- `node tests/horarios_ui_test.cjs`: **OK**.
- `verify_fechas_especiales.cjs` (JSDOM): **OK** (`Mensual`/`Anual`, 12 meses,
  `CustomSelect`, selección múltiple, `PUT` en lote y reflejo en
  `fechaDemanda()`).
- `python -m unittest tests.test_horarios_service tests.test_users`: **57/57**
  (incluye test de precarga Perú 2026–2027, guardado en lote global y por
  sede, eliminación idempotente y bloqueo `403` para `admin_sala`).

### 4. Cómo probar en local tras `Ctrl+Shift+R`
1. Abrir `/horarios` → **Agenda de horarios** y recargar con **`Ctrl+Shift+R`**
   (`?v=20261227-ui-v13`).
2. Confirmar que el botón **`Fechas especiales`** muestre el **icono de estrella
   dorada**.
3. Abrirlo y verificar:
   - En **`Mensual` (`Diciembre 2026`)**: `08/12`, `09/12` y `25/12` como
     **Feriado**, `24/12` y `31/12` como **Alta demanda / Rush**.
   - En **`Anual`**: los 12 meses con todos los feriados y fechas comerciales de
     **2026** y **2027**.
   - Cambiar alcance de sede con `CustomSelect` (**`Todas las sedes`** o una
     sede puntual).
   - Seleccionar **2 o más días** haciendo clic (borde dorado), elegir tipo
     (*Feriado nacional*, *Alta demanda / Rush*, *Domingo especial* o *Quitar
     fecha*), escribir un nombre opcional y pulsar **`Guardar cambios`**.
   - Cerrar el modal y confirmar que la **Agenda** actualice inmediatamente los
     encabezados `✦` y la dotación mínima Rush en esas fechas.

## Asistencia, Solicitudes RR. HH., Excel por DNI y Perfil 2 columnas - 27/12/2026

Trabajo estrictamente local, sin commit ni push. No se modifico `app.py` ni
Pedidos, Checklist, Arqueo de caja, Inventario, Dashboard Inventario,
Movimientos ni Validador de cupones. Assets en `?v=20261227-personal-v2`.

### 1. Modulo de Asistencia
- **Bug de registro (`Acciones -> Registrar asistencia`)**: la interfaz enviaba
  el ID de la Agenda (`trabajadorId`) como si fuera `id_ficha` SQL. En
  `asistencia_service.post_manual()` ahora `trabajadorId` se busca en la
  plantilla, se resuelve/crea la ficha con `personal_service.worker_ficha()` y
  se valida sede/apoyo aprobado. Duplicados responden `409 duplicate_mark`,
  periodos cerrados `409 closed_period`, alcance `403 forbidden_scope`; todo
  con JSON y mensaje legible. El frontend (`app.js`, `dialogos.js`) envia
  `trabajadorId` + `X-CSRFToken`, muestra toast de exito y el error real del
  servidor; las correcciones localizan la ficha SQL por `data.plantilla`/DNI.
- **Apoyos aprobados entre sedes**: `attendance_roster()` solo proyecta un
  trabajador en la sede destino cuando existe plan de Apoyo `aprobado` para
  esa fecha exacta o una `SolicitudLaboral` tipo `apoyo` en estado `Aprobada`
  con fecha inclusiva. La etiqueta compacta turquesa
  `Apoyo · Desde [Sede origen]` (`#ccfbf1` / borde `#0d9488` / texto
  `#134e4a`) se muestra bajo el nombre y conserva puesto y turno normal.

### 2. Solicitudes - Vista unificada RR. HH.
- `horarios_service.unified_requests()` centraliza descanso, vacaciones,
  apoyos e intercambios (SQL + planificacion) para RR. HH. / `admin_general`
  (Admin de sede solo ve sus sedes, sin resolver).
- La UI (`app.js`) muestra primero `Pendientes de aprobacion` con botones
  `Aprobar` / `Rechazar` de 1 clic (sin modal extra) y luego
  `Historial de aprobaciones / resueltas` con fecha, quien aprobo
  (`revisado_por`) y estado final. Nadie puede aprobar su propia solicitud
  (`403 self_approval_forbidden`); resolver dos veces devuelve `409`.

### 3. Trabajadores - Importar / Exportar Excel
- `personal_service.format_worker_workbook()` ajusta ancho de columna con
  margen (minimo 14, maximo 65, wrap_text) y alto de encabezado/filas para que
  ningun titulo salga cortado; encabezado carbón `#333333` con texto crema.
- `import_workers_upsert()` hace upsert por **DNI** (unico): crea si no existe,
  actualiza preservando `id`/`usuarioId` si existe. Valida coincidencia exacta
  contra catalogos existentes (sedes SQL, turnos canonicos/agenda, areas,
  subareas/puestos, cargos, dias de descanso y estados); una fila con valor
  inexistente se rechaza y se reporta sin abortar el resto.
- Modal `Resumen de importacion` (`dialogos.js`): creados, actualizados,
  errores y tabla con fila, DNI, trabajador y motivo exacto.
- **Datos confidenciales**: el Excel estandar no incluye ni sobrescribe
  `banco`, `numeroCuenta`, `cci`, `pension` ni `sueldo` (se eliminan tambien
  del alcance publico en `scoped()`/`worker_profile()`). Boton separado
  `Datos confidenciales` en la barra de Trabajadores (clase `admin-general-only`,
  visible solo para `admin_general`) con:
  - `GET /api/horarios/exportar-confidenciales`
  - `POST /api/horarios/importar-confidenciales`
  Ambos validan rol en servidor: `admin_general` accede; `admin_sala` recibe
  `403` con mensaje explicito. La importacion confidencial solo actualiza
  campos confidenciales por DNI de fichas existentes (no crea trabajadores ni
  modifica datos generales) y audita solo nombres de campos.

### 4. Perfil de trabajador en 2 columnas
- Al hacer clic en el nombre de un trabajador se abre primero
  `#workerProfileModal` (`personal-perfil.js` + `personal-perfil.css`):
  - Izquierda: tarjeta de identidad (avatar, nombre, puesto/cargo, sede,
    `Editar / Actualizar`) e `Informacion general` (DNI, ingreso, telefono,
    correo, direccion, jornada).
  - Derecha: 3 KPIs compactos (estado laboral, sede base, resumen del mes),
    `Asignacion laboral` editable por RR. HH./`admin_general`
    (`PUT /api/horarios/trabajadores/<id>/asignacion`: sede, turno, dia de
    descanso y fecha de vigencia con historial y auditoria), bloque protegido
    `Ver / Editar datos confidenciales` (`admin_general` validado en servidor)
    y boton grande `Mi horario`.
- `horarios.js` respeta la fecha de vigencia de la asignacion tambien para el
  dia de descanso.

### 5. Calendario "Mi horario"
- El boton `Mi horario` despliega un calendario limpio con vistas **Mensual**,
  **Semanal** y **Quincenal**, navegacion `<` `>` y `Hoy`
  (`GET /api/horarios/trabajadores/<id>/calendario?desde=&hasta=`).
- Pasados: resultado real (`Temprano`, `Tolerancia`, `Tarde`, `Falto`,
  `Descanso`, `Vacaciones`, `Doblete`, `Apoyo`) y horas reales `12:00–17:30`.
  Hoy: borde dorado `#E5C77F` y estado en vivo; refresco cada 30 s. Futuros:
  programacion planificada (`Trabajo`, `Descanso`, `Vacaciones`, `Apoyo`) sin
  marcar faltas. Leyenda compacta separada en Pasado / Hoy / Futuro.

### Verificacion ejecutada
- `node tests/horarios_regression_test.cjs`: **20/20**.
- `node tests/horarios_ui_test.cjs`: **OK**.
- `node tests/personal_workflows_ui_test.cjs`: **OK** (accion de asistencia
  con `trabajadorId` + CSRF, bandeja de 1 clic, perfil 2 columnas y 3 vistas
  del calendario; usa DOM simulado, no sustituye la revision visual).
- `python -m unittest tests.test_horarios_service tests.test_asistencia_service
  tests.test_personal_workflows tests.test_users`: **75/75**.

### Como probar cada punto en local
1. **Asistencia**: `python app.py`, iniciar sesion, abrir `/horarios` >
   Asistencia, elegir fecha/sede/turno y pulsar un boton de `Acciones`
   (entrada, refrigerio o salida); guardar la hora y ver el toast
   "Marcacion manual registrada". Repetir la misma marca muestra
   "Marcacion duplicada".
2. **Apoyo aprobado**: en Agenda asignar Apoyo a un trabajador de otra sede y
   aprobarlo (RR. HH./Admin General); en Asistencia de la sede destino solo en
   esa fecha aparece con `Apoyo · Desde [Sede]`. Cambiar a otra fecha y
   confirmar que ya no figura.
3. **Solicitudes**: como RR. HH. o `admin_general` abrir Solicitudes; en
   `Pendientes de aprobacion` pulsar `Aprobar` o `Rechazar` (1 clic) y ver la
   tarjeta pasar a `Historial de aprobaciones / resueltas` con fecha,
   aprobador y estado final.
4. **Excel**: en Trabajadores descargar `Exportar Excel` (encabezados a la
   vista), importar un archivo con un DNI nuevo y otro existente y revisar el
   modal de resumen; usar una sede/puesto inexistente para confirmar el rechazo
   de esa fila con motivo. Verificar que `Datos confidenciales` solo aparece
   para `admin_general`; exportar/importar ese Excel actualiza unicamente
   banco/cuenta/CCI/pension/sueldo por DNI. Con `admin17`/`admin20` el endpoint
   confidencial responde 403.
5. **Perfil y Mi horario**: hacer clic en el nombre de un trabajador para abrir
   el perfil de 2 columnas, editar la asignacion laboral con fecha de vigencia
   y pulsar `Mi horario` para alternar Mensual / Semanal / Quincenal con
   `<`, `>` y `Hoy`.

## Rediseno visual del perfil y "Mi horario" - 28/12/2026

Trabajo estrictamente local, sin commit ni push. Assets en
`?v=20261228-personal-v3`.

- **Perfil de trabajador**: tarjetas blancas sobre crema, avatar con anillo
  dorado, chip `Sede · Turno`, estado con punto pulsante, boton dorado
  `Editar / Actualizar`, filas de informacion general con icono (DNI,
  ingreso, telefono, correo, direccion, jornada, estado), 3 KPIs con icono
  propio, `Asignacion laboral` como formulario inline (descanso, sede, turno,
  fecha de vigencia y motivo obligatorio con estado de exito/error),
  `Datos confidenciales` con icono de candado y boton grande `Mi horario`
  con icono, subtitulo y flecha animada.
- **Calendario "Mi horario"**: vista dedicada con `Volver al perfil`, titulo
  `Mi horario — Nombre`, selector segmentado Mensual / Semanal / Quincenal,
  navegacion `<` `>` y `Hoy`, chips de resumen del periodo (Asistencias,
  Tardanzas, Descansos, Horas trabajadas) y celdas con iconos y estado por
  tono usando la paleta pastel oficial de `agenda-matriz.css`:
  trabajo/Temprano, tardanza/tolerancia, falta, descanso, vacaciones,
  permiso, doblete, apoyo, incompleto, sin marca, en curso y futuro
  (`Programado`). El dia actual lleva insignia `HOY`, borde dorado y
  resplandor suave; la leyenda esta separada en Pasado / Hoy / Futuro.
- **Animaciones**: entrada del modal y backdrop, aparicion escalonada de
  tarjetas/celdas/chips, elevacion al hover, pulso del estado en vivo,
  shimmer dorado durante la carga (`aria-busy`) y soporte de
  `prefers-reduced-motion`.
- **Backend**: `worker_calendar` agrega `marcado`, `efectivas` y `turno` por
  dia (sin romper el contrato anterior).

### Verificacion ejecutada
- `node tests/personal_workflows_ui_test.cjs`: **OK**.
- `node tests/horarios_regression_test.cjs`: **20/20**.
- `node tests/horarios_ui_test.cjs`: **OK**.
- `python -m unittest tests.test_personal_workflows tests.test_horarios_service
  tests.test_asistencia_service tests.test_users`: **75/75**.


## Rediseno visual de Solicitudes - 28/12/2026

- **Bandeja de Solicitudes**: `css/solicitudes.css` + `app.js`
  (`cargarSolicitudes`). Las tarjetas usan la paleta oficial Punto 29 y la
  paleta pastel de `agenda-matriz.css`: barra superior por tipo (vacaciones
  morado, permiso azul, descanso crema, apoyo turquesa, intercambio naranja),
  chip de tipo con icono (`umbrella-beach`, `file-lines`, `bed`,
  `right-left`, `arrows-rotate`) y chip de estado con icono y color
  (`Enviada` dorado con pulso, `Observada` ambar, `Aprobada` verde,
  `Rechazada` rojo, `Anulada` gris). Cada tarjeta muestra avatar con
  iniciales, nombre, `Cargo - Sede` (con `-> Sede destino` en apoyos),
  filas `Fecha` (formato `03 Ene 2027 (1 dia)`) y `Motivo`, y botones
  `Rechazar` / `Aprobar` con icono (dorado y oscuro al hover) que se
  deshabilitan y muestran spinner al resolver en un clic.
- **Historial**: cada tarjeta resuelta muestra el resultado en pildora
  (`Aprobado por Admin General`, `Rechazado por RR. HH.`, etc.) y la fecha
  `dd/mm/aaaa hh:mm`. El bloque vacio usa un icono circular.
- **Filtros**: botones con iconos de la leyenda de agenda y estado activo
  dorado; en movil ocupan dos columnas y las tarjetas pasan a una columna.
- **Backend** (`unified_requests`): expone `cargo`, `sede_destino` y
  `revisado_rol` (Admin General / RR. HH. / Admin Sala) para ambos origenes
  (SQL y plan), y usa `fechaInicio`/`fechaFin` del plan de vacaciones.
- **Pruebas**: `personal_workflows_ui_test.cjs` valida iconos, iniciales,
  cargo `Cajera - Sede 20 -> Sede 17`, fecha/motivo, botones con icono,
  resultado `Aprobado por Admin General` y estado vacio;
  `test_personal_workflows.py` valida `cargo`, `sede_destino` y
  `revisado_rol` en la bandeja.

### Verificacion ejecutada
- `node tests/personal_workflows_ui_test.cjs`: **OK**.
- `node tests/horarios_regression_test.cjs`: **20/20**.
- `node tests/horarios_ui_test.cjs`: **OK**.
- `python -m unittest tests.test_personal_workflows tests.test_horarios_service
  tests.test_asistencia_service tests.test_users tests.test_solicitudes_service`:
  **80/80**.

### Ajuste de aprobacion - 28/12/2026
Se elimino la restriccion de autoaprobacion en la bandeja de Solicitudes para
que **Admin General y RR. HH.** puedan aprobar o rechazar cualquier solicitud
(incluso las registradas por el propio usuario conectado).

- `horarios_service.py` (`unified_requests`): `puede_resolver` ahora depende
  solo del rol (`HR_ROLES`) en ambos origenes (SQL y plan); se quito la
  comparacion `solicitadoPor != user.id_usuario`.
- `horarios_service.py` (`resolve_unified_request`): se elimino el bloqueo
  `403 self_approval_forbidden` del plan (`solicitadoPor == user.id_usuario`).
- `solicitudes_service.py` (`resolve_request`): se elimino el bloqueo
  `403 self_approval_forbidden` de solicitudes SQL; `admin_sala` sigue sin
  poder resolver (403 por rol).
- `templates/horarios/js/app.js`: el aviso para usuarios sin permiso de
  resolucion ahora dice `Pendiente de aprobacion por RR. HH. o Admin General`.
- Otros flujos de aprobacion (correcciones de marcacion, excepciones de
  horario e intercambios por cobertura) conservan su propia regla.
- Pruebas: `test_bandeja_admin_resolves_own_plan_request` y
  `test_admin_general_can_resolve_own_request` validan la autoaprobacion de
  Admin General; `test_admin_sala_cannot_resolve_requests` mantiene el 403
  por rol. Resultado: Python **82/82**, Node OK.


## Pestana "Datos confidenciales" y Excel separado por permisos - 28/12/2026

Trabajo local (sin commit ni push). Solo `personal_service.py`,
`horarios_service.py`, `horarios_module.py`, `templates/horarios/` y pruebas;
no se modifica `app.py` ni otros modulos. Assets en
`?v=20261228-confidenciales-v1` (`app.js`, `personal-perfil.js`).

- **Modal Nuevo / Editar trabajador**: `configurarTabsTrabajador()` muestra la
  2da pestana `Datos confidenciales` (sueldo, banco, cuenta/CCI, pension, CTS,
  contacto de emergencia, etc.) solo si `AGENDA_SCOPE.role` es `admin_general`
  o `rrhh` (con alias `personal_rrhh` / `recursos_humanos`). Para
  `admin_sala` / `admin_almacen` la pestana y el panel reciben `is-hidden` y
  la grilla de pestanas pasa a una columna (`agenda.html`).
- **Backend de confidenciales**: `CONFIDENTIAL_FIELDS` incluye `cts`;
  `SENSITIVE_ROLES = HR_ROLES`. `GET/PUT
  /api/horarios/trabajadores/<id>/confidenciales` permite solo a Admin General
  y RR. HH.; el resto (incluido admin de sede) recibe `403`. `/perfil` y
  `/api/horarios/datos` retiran campos sensibles segun rol (`scoped`).
- **Admin de sede**: edita y guarda solo datos esenciales de trabajadores de
  su sede desde el modal; los campos sensibles se preservan del registro
  existente y el backend rechaza cambios de otra sede con `403`. El selector
  de turno mantiene el turno actual del trabajador.
- **Excel Datos esenciales** (`molde-trabajadores`, `exportar-trabajadores`,
  `importar-trabajadores`): permitido a Admin General, RR. HH. y Admin de
  sede/almacen. Columnas exactas: `Nombre`, `Apellido`, `DNI`, `Celular`,
  `Cumpleanos`, `Fecha ingreso`, `Sede actual`, `Turno habitual`,
  `Dia descanso`, `Area`, `Puesto/Subarea`, `Cargo principal`, `Estado`,
  `Jornada semanal`, `Otros cargos`. Upsert por `DNI`, sin crear
  sedes/turnos/puestos/cargos, con auto-fit y neutralizacion de formulas.
  Admin de sede solo ve/exporta/importa trabajadores de su sede y el molde
  solo lista su sede en `Catalogos`.
- **Excel Datos confidenciales** (`exportar-confidenciales`,
  `importar-confidenciales`): boton independiente `#btnConfidentialData`
  visible solo para Admin General / RR. HH.; incluye columna `CTS`, vincula
  por `DNI` y devuelve `403` a cualquier otro rol.
- **Pruebas agregadas**: `test_confidential_access_for_rrhh_and_blocked_for_site_admin`,
  `test_site_admin_edits_only_essential_fields_of_own_workers`,
  `test_essential_excel_exact_columns_and_site_scope`,
  `test_site_admin_imports_only_own_site_essential_upsert`,
  `test_rrhh_can_export_and_import_confidential_excel` y validaciones de
  pestana/botones por rol en `personal_workflows_ui_test.cjs`.

### Verificacion ejecutada
- `node tests/personal_workflows_ui_test.cjs`: **OK**.
- `node tests/horarios_regression_test.cjs`: **20/20**.
- `node tests/horarios_ui_test.cjs`: **OK**.
- `python -m unittest tests.test_horarios_service tests.test_users`: **57/57**.
- `python -m unittest tests.test_personal_workflows`: **15/15**.

## Molde Excel con selector y Excel confidencial completo - 28/12/2026
- **Columnas completas**: `CONFIDENTIAL_EXCEL_COLUMNS` en `personal_service.py`
  define 21 columnas: `DNI`, `Nombre`, `Apellido` + los 18 campos de la pestana
  `Datos confidenciales` (`Banco`, `N.° de cuenta`, `CCI`, `Tipo de contrato`,
  `Régimen / Pensión`, `Sueldo / Tarifa`, `CTS`, `Dirección`, `Correo personal`,
  `Nombre contacto de emergencia`, `Parentesco`, `Celular de emergencia`,
  `Estado civil`, `Carga familiar / Hijos`, `Talla de uniforme`,
  `Grado profesional`, `Profesión`, `Institución de estudios`).
- **Exportar/importar confidencial**: usa las 21 columnas; la importacion solo
  actualiza campos sensibles, vincula por `DNI`, no crea trabajadores y
  normaliza `Carga familiar / Hijos` a `si`/`no`.
- **Molde confidencial**: `GET /api/horarios/molde-confidenciales`
  (`can_write('horarios','update')` + `SENSITIVE_ROLES`; `403` para admin de
  sede) genera hoja `Confidenciales` con las 21 columnas y hoja `Catalogos`.
- **Selector de molde**: el boton `Molde Excel` abre el dialogo propio
  `elegirMoldeTrabajadores`; Admin General y RR. HH. eligen `Datos esenciales`
  o `Datos confidenciales`; admin de sede solo ve `Datos esenciales`.
- **Pruebas**: `test_confidential_excel_full_columns_and_template_role_gate` y
  validacion del selector de molde por rol en `personal_workflows_ui_test.cjs`.

### Verificacion ejecutada (28/12/2026)
- `python -m unittest tests.test_personal_workflows`: **16/16**.
- `node tests/personal_workflows_ui_test.cjs`: **OK**.
- `node tests/horarios_regression_test.cjs`: **20/20**.
- `node tests/horarios_ui_test.cjs`: **OK**.
- `python -m unittest tests.test_horarios_service tests.test_users`: **57/57**.

Modal flotante de áreas y puestos — 28/12/2026
--------------------------------------------
Trabajo estrictamente local, sin commit ni push. No se modificó app.py ni el
backend: se reutiliza GET/PUT /api/horarios/datos, con revisión optimista y
validaciones en horarios_module.py y horarios_service.py.

- templates/horarios/js/app.js: sustituye el editor inline de Admin General por
  el botón Configurar áreas y puestos en la cabecera de Cargos y áreas.
- templates/horarios/agenda.html: carga los nuevos assets con versión
  20261228-asignaciones-v1.
- static/js/horarios-asignaciones.js: dialog nativo con CustomSelect, consultas
  fetch al abrir/cambiar sede o turno, aislamiento del borrador, descarte de
  respuestas antiguas y bloqueo de guardado durante carga/envío. Cancelar,
  cerrar y Escape no guardan; se restaura el foco y el scroll de la página.
- static/css/horarios-asignaciones.css: modal-dialog-floating de 90vw/960px,
  scroll interno, dos columnas 1/3 y 2/3 (apiladas en móvil), paleta Punto 29,
  áreas resaltadas, tarjetas y controles compactos, footer fuera del scroll.
- Normal actualiza Rush a N + 1 en el evento input, incluidos botones +/-.
  Editar Rush manualmente conserva ese valor ante cambios posteriores de Normal.
  Al reabrir, una dotación guardada distinta de Normal + 1 se respeta; una igual
  a Normal + 1 continúa automática. Se mantiene la validación Rush >= Normal y
  el límite de servidor de 9999: un sugerido fuera del límite impide guardar.
- Pulsar el nombre de un área permite navegar sin desmarcar sus puestos;
  desmarcar su checkbox deshabilita y desmarca sus puestos. Cambiar sede/turno
  carga su asignación guardada y descarta las ediciones sin guardar del filtro
  anterior. Un error de carga bloquea Guardar; un conflicto 409 conserva el
  formulario y solicita reabrir para revisar datos actuales.

Verificación local (DOM simulado, sin escrituras en la base real):
- node tests/horarios_regression_test.cjs: 20/20.
- node tests/horarios_ui_test.cjs: OK (adaptada a apertura del modal).
- node tests/horarios_asignaciones_test.cjs: OK; CustomSelect, +1 inmediato,
  override manual, navegación, payload/revisión, doble envío, conflicto,
  cancelación, foco, fallo de carga y respuestas fetch fuera de orden.
- node --check en ambos archivos JavaScript modificados: OK.
No se realizó inspección visual en navegador real en esta tarea.

Prueba manual: Cargos y áreas > Configurar áreas y puestos; elegir sede/turno,
habilitar área y puesto; escribir Normal=2 y comprobar Rush=3; escribir Rush=8,
cambiar Normal=4 y comprobar que Rush sigue en 8. Cancelar no persiste; Guardar
muestra confirmación y refresca la planificación con la asignación guardada.

Corrección de apertura del modal (28/12/2026)
-------------------------------------------
El botón ahora carga explícitamente el CSS y, si falta la función del modal,
el JavaScript desde /static. Esto admite una plantilla HTML anterior en caché
con app.js actualizado. La carga bloquea doble clic, tiene timeout y muestra
un toast ante error; assets versionados como 20261228-asignaciones-v2.
Se comprobó HTTP 200 del JS en el servidor local. No se pudo inspeccionar la
sesión del navegador (conector no disponible); no se atribuye el fallo observado
a una causa confirmada en consola. Recargar con Ctrl+F5 para recibir el arreglo.
No se cambió app.py ni se hizo commit/push.
Pruebas: horarios_asignaciones_loader_test.cjs, horarios_asignaciones_test.cjs,
horarios_ui_test.cjs OK; horarios_regression_test.cjs 20/20.

## Asignación laboral por rol y Estado de hoy (28/12/2026)

Trabajo local, sin commit/push; `app.py` no se modificó.

### Admin de sede en Asignación laboral
- **Turno y días de descanso (sin aprobación):** `PUT
  /api/horarios/trabajadores/<id>/asignacion` acepta a `admin_sala` /
  `admin_almacen` para trabajadores de su sede. Guarda al instante
  (`fecha` = hoy) actualizando la ficha base y el historial
  `cambio_permanente`; no exige motivo. Fuera de su sede responde `403`.
- **Cambio de sede (con aprobación):** si el admin de sede envía otro `sedeId`,
  `save_worker_assignment` delega a `request_worker_transfer`: crea
  `SolicitudLaboral(tipo='traslado', estado='Enviada')` y NO mueve al
  trabajador. También existe `POST /api/horarios/trabajadores/<id>/traslado`.
  Un segundo traslado pendiente del mismo trabajador responde `409
  pending_transfer`.
- **Línea de tiempo / stepper:** `transfer_steps_for_state` devuelve tres
  pasos `En proceso → Visto → Aprobado / Rechazado` (`current`, `pending`,
  `done`/`rejected`). Se muestra en el bloque del perfil
  (`.personal-transfer-timeline`) y en la bandeja unificada de Solicitudes
  (`.request-steps`, tarjeta `tone-traslado`, filtro `Traslados`).
- **Aprobación RR. HH. / Admin General:** `resolve_transfer_request` (vía
  `/api/horarios/bandeja/sql/<id>/resolver` o
  `/api/horarios/solicitudes/<id>/resolver`) actualiza `worker.sedeId` a la
  sede destino, añade `cambio_permanente` con `origen: 'traslado'` y sincroniza
  `FichaTrabajador.id_sede` y `Usuario.id_sede` (evitando el listener ORM).
  La solicitud queda `Aprobada` o `Rechazada`; el admin de la sede anterior deja
  de ver al trabajador (`403` en su perfil y ausencia en `/api/horarios/datos`)
  y la sede nueva lo ve. El rechazo conserva la sede y permite reintentar.

### KPI separado: Estado laboral + Estado de hoy
- **Estado laboral:** sin cambios (`Activo` / `Inactivo` / `De baja`).
- **Estado de hoy (`worker_today_status`):** se calcula con la programación de
  hoy y las marcaciones reales del día:
  - Descanso → `En descanso` (`#e5ebf1`).
  - Vacaciones aprobadas → `Vacaciones` (`#ede9fe`); permiso aprobado →
    `Permiso` (`#dbeafe`).
  - Trabaja y aún sin asistencia registrada → `Aún no llega` (`#fef3c7`).
  - Trabaja con asistencia registrada → `Trabajando` (`#d8f5e3`).
- Se muestra en la cabecera de identidad y en la tarjeta KPI `.kpi-hoy`; el
  perfil refresca `estado_hoy` y el estado del traslado cada 15 s (además de
  tras cada guardado directo). Colores definidos en `personal-perfil.css`.

### Verificación ejecutada (28/12/2026)
- `python -m unittest tests.test_personal_workflows`: **18/18** (incluye
  `test_site_admin_direct_assignment_and_transfer_approval_moves_worker` y
  `test_worker_today_status_realtime_states`).
- `node tests/personal_workflows_ui_test.cjs`: **OK** (KPI de hoy, formulario
  directo de admin de sede, traslado con stepper en perfil y bandeja).
- `node tests/horarios_regression_test.cjs`: **20/20**.
- `node tests/horarios_ui_test.cjs`: **OK**.
- `python -m unittest tests.test_horarios_service tests.test_users`: **58/58**.

Prueba manual sugerida: entrar como admin de sede, abrir un trabajador de su
sede, cambiar turno/descanso y guardar (el KPI de hoy se actualiza); intentar
cambiar de sede (aparece el stepper 1 → 2 → 3); entrar como Admin General o
RR. HH., abrir Solicitudes y aprobar el traslado; verificar que el trabajador
desaparece de la sede origen y aparece en la nueva.

Áreas múltiples y diagnóstico de guardado (28/12/2026)
----------------------------------------------------
- static/js/horarios-asignaciones.js muestra simultáneamente todos los puestos
  de las áreas marcadas, agrupados por área; desmarcar una solo afecta a sus
  puestos. Todas las áreas habilitadas se resaltan. El CSS agrega separadores.
- Guardado: validación explícita con mensaje visible en el footer, fallback de
  CSRF_TOKEN, diagnóstico de sesión vencida/respuesta no JSON/error HTTP y
  confirmación estricta ok=true + revisión antes de anunciar éxito.
  Los errores conservan el borrador. Se elimina el icono de cierre duplicado.
- app.js y agenda.html usan assets v3; el cargador comprueba también la versión
  de la función para no reutilizar JS v2 desde una plantilla antigua.
- Pruebas: horarios_asignaciones_test.cjs cubre dos grupos simultáneos, envío de
  ambos puestos y reapertura con valores guardados; loader y horarios_ui OK;
  horarios_regression_test.cjs 20/20; tests.test_horarios_service 38/38,
  incluida persistencia PUT -> SQL -> GET de asignación con dos áreas.
- La agenda local pasó validate() en lectura SQLite mode=ro. No se modificó la
  base real. La causa exacta del fallo reportado por el usuario no se reprodujo
  en su navegador; los errores ahora quedan visibles junto a Guardar.
Trabajo local, sin commit/push y sin modificaciones a app.py. Ambas guías
actualizadas. Recargar con Ctrl+F5 antes de probar esta versión.

Asistencia del día rediseñada y exportación Excel .xlsx (28/12/2026)
-------------------------------------------------------------------
- templates/horarios/agenda.html: botón `Exportar Excel` con icono verde
  `fa-file-excel`; cabecera de la tabla con columna única `Prog.` y columnas
  `Puesto, Trabajador, Turno, Prog., Entrada real, Salida ref., Regreso ref.,
  Salida real, Cálculo, Estado, Acciones`; assets versionados
  `20261228-asistencia-v1` (style.css, responsive.css, dialogos.css,
  reportes.js, app.js).
- templates/horarios/js/app.js (`pintarTablaAsistencia`): 6 tarjetas KPI con
  icono y acento (Total carbón, Presentes #16a34a, Tardanzas #d97706, Leves
  #ea580c, Graves #dc2626, Horas extra #2563eb); columna `Prog.` con rango
  `HH:MM – HH:MM`; badges legibles (`Pendiente` ámbar, `Presente / Temprano`
  verde, `Tardanza` naranja/rojo, `Apoyo` turquesa con subtítulo
  `Desde [Sede origen]`); acciones con etiqueta e icono `Entrada`,
  `Refrigerio`, `Salida`, `Editar` (tooltips y aria-label conservados).
- templates/horarios/js/reportes.js: `exportarAsistenciaExcel` descarga el
  `.xlsx` real desde `GET /api/asistencia/exportar?fecha=&id_sede=&id_turno=`
  mediante fetch + blob; se conserva `escaparCSV`/`exportarCSV` y alias
  `exportarAsistenciaCSV`.
- templates/horarios/css/style.css, dialogos.css, responsive.css: paleta Punto
  29; cabecera de tabla carbón #333333 con texto blanco/crema en negrita,
  borde inferior `2px solid #E5C77F` y esquinas superiores redondeadas 10px;
  filas zebra #FFFFFF / #FAF7F0, divisores #ECE5D8, padding vertical 13px;
  estilos KPI, badges (#ccfbf1 para Apoyo), píldora `Prog.` y botones de
  acción etiquetados; móvil con scroll horizontal de 6 KPIs.
- Backend: `GET /api/asistencia/exportar` en horarios_module.py (permiso
  `horarios`) delega en `horarios_service.export_attendance_workbook`, que
  arma el libro con openpyxl desde `attendance_roster` + `MarcacionAsistencia`
  y `calculate_hours`. `format_attendance_workbook` aplica encabezado oscuro
  #333333, texto blanco en negrita, borde dorado #E5C77F, centrado, altura 29pt,
  `freeze_panes='A2'` y autofiltro; filas zebra con bordes #E5E0D5, altura
  mínima 22pt; autoajuste de columnas `max_len + 4` (10–80) con `wrap_text`
  solo si aplica y neutralización de fórmulas (`= + - @`). app.py sin cambios.
- Pruebas: `node tests/horarios_regression_test.cjs` 20/20;
  `python -m unittest tests.test_horarios_service tests.test_users` 59/59
  (incluye `test_attendance_excel_has_dark_header_zebra_and_autofit`);
  `node tests/horarios_ui_test.cjs` OK; `node tests/personal_workflows_ui_test.cjs`
  OK; `python -m unittest tests.test_personal_workflows` 18/18.
- Prueba local: reiniciar Flask local, entrar con admin_general/admin_sala/rrhh,
  abrir Horarios > Asistencia, recargar con Ctrl+Shift+R, validar KPIs,
  cabecera oscura, columna Prog., badges y botones etiquetados; pulsar
  `Exportar Excel` y abrir `asistencia_YYYY-MM-DD.xlsx` verificando primera fila
  oscura, filas limpias y columnas autoajustadas. Sin commit/push.

## Cubrir falta y separacion Perfil real / Mi cuenta - 28/12/2026

Trabajo estrictamente local, sin commit ni push. `app.py` sin cambios; no se
tocaron Pedidos, Checklist, Arqueo, Inventario, Dashboard Inventario,
Movimientos ni Validador de cupones. Paleta oficial Punto 29 (`#F4EEE1`
crema, `#E5C77F` dorado, `#666666` gris, `#333333` carbon) en los estilos
nuevos.

### Backend
- `horarios_module.py`: rutas
  `POST /api/horarios/trabajadores/<id>/foto-real`,
  `GET /api/horarios/cubrir-falta`, `POST /api/horarios/cubrir-falta/solicitar`,
  `GET /api/horarios/mi-cuenta`, `GET /api/horarios/mi-cuenta/calendario`,
  `POST /api/horarios/mi-cuenta/avatar`, `POST /api/horarios/mi-cuenta/password`,
  `GET /mi-cuenta`, `GET /mi-cuenta/assets/<path>` (allowlist solo
  `css/mi-cuenta.css` y `js/mi-cuenta.js`) y
  `GET /horarios-media/trabajador/<hex>.(jpg|jpeg|png|webp)` (requiere sesion,
  `Cache-Control: private, max-age=86400`, `X-Content-Type-Options: nosniff`).
- `personal_service.py`:
  - `REAL_PHOTO_ROLES = {'admin_general', 'rrhh'}` y
    `save_worker_real_photo`: 403 a cualquier otro rol (incluido `admin_sala` y
    el propio trabajador), 404 si no existe, 409 por revision vencida, 400
    `invalid_file` por archivo invalido; guarda en `instance/worker-photos`,
    actualiza `trabajador.fotoOficial`, audita `editar_foto_real` y elimina la
    foto anterior. `worker_profile` expone `puede_editar_foto_real`.
  - `cubrir_falta_candidates` / `request_support_from_candidate`: personal
    activo de OTRAS sedes con cargo principal, `otrosCargos` o subarea
    coincidente; muestran `En descanso hoy` y `Otro turno`; ocultan quien ya
    trabaja ese dia en el mismo turno y quien tiene `Vacaciones` o `Permiso`
    aprobados. Crean `SolicitudLaboral` tipo `apoyo` estado `Enviada` con
    `payload_json.origen = 'cubrir_falta'`; duplicado pendiente responde 409
    `pending_support`.
  - `mi_cuenta` devuelve `cuenta`, `perfil_real`, `kpis` (asistencias,
    tardanzas, descansos del mes), `solo_lectura=True`; `mi_cuenta_calendar`
    valida rango de hasta 63 dias (400 `invalid_range`); `update_user_avatar`
    solo actualiza `Usuario.foto_perfil_url` (directorio
    `instance/profile-uploads`) sin tocar `trabajador.fotoOficial`;
    `change_user_password` valida contrasena actual, confirmacion y minimo 8
    caracteres con letras y numeros.
- `horarios_service.py`: `guardar_agenda` preserva `fotoOficial` en guardados
  genericos (formularios/Excel) para que no se borre ni sobrescriba.
- `mermas_module.py`: correccion minima de importacion faltante de `url_for`
  (NameError preexistente en el arbol local que hacia fallar 2 pruebas de
  `tests.test_users`); no se cambio logica ni vistas.
- `tests/test_personal_workflows.py`: 3 pruebas nuevas (21 en total):
  `test_real_photo_only_admin_general_and_rrhh_with_media_and_preservation`,
  `test_cubrir_falta_filters_other_sites_available_compatible_staff` y
  `test_mi_cuenta_avatar_password_and_readonly_calendar`.

### Templates y assets
- Nuevos: `templates/horarios/_mi_cuenta_panel.html`,
  `templates/horarios/mi_cuenta.html`, `templates/horarios/css/cubrir-falta.css`,
  `templates/horarios/js/cubrir-falta.js`,
  `templates/horarios/css/mi-cuenta.css`, `templates/horarios/js/mi-cuenta.js`.
- Modificados: `templates/base.html` (bloque `head` y enlace lateral
  `Mi cuenta`), `templates/horarios/agenda.html` (assets versionados
  `20261228-cobertura-v1`, `20261228-personal-foto-v1`,
  `20261228-micuenta-v1`; seccion `#section-mi-cuenta` y grupo de menu
  `CUENTA > Mi cuenta`), `templates/horarios/js/agenda-matriz.js` (badge rojo
  `Faltan X` como boton con `data-cubrir-*` que abre
  `window.abrirCubrirFalta`; tarjeta de trabajador con avatar oficial),
  `templates/horarios/js/app.js` (`renderizarAvatarTrabajador` con
  `fotoOficial` o iniciales, usado en Trabajadores y Asistencia; titulo y hook
  de `mi-cuenta`), `templates/horarios/js/personal-perfil.js` (foto oficial
  circular y control `Subir / editar foto real` solo cuando
  `puede_editar_foto_real === true`, POST multipart con `archivo` y
  `revision`), `templates/horarios/css/agenda-matriz.css`,
  `templates/horarios/css/dialogos.css` y
  `templates/horarios/css/personal-perfil.css`.

### Comportamiento
1. **Cubrir falta**: clic en cualquier badge rojo `Faltan X` de la tabla de
   Agenda abre el modal flotante `Cubrir falta · [Puesto]` con subtitulo
   `[Sede] · [Fecha] · Falta X persona(s)`. Tarjetas con foto real oficial (o
   iniciales), nombre, sede origen, cargo principal + otros cargos
   compatibles, badge `En descanso hoy` / `Otro turno` y boton dorado
   `Solicitar apoyo`; al pulsarlo la solicitud queda pendiente de aprobacion
   de RR. HH. / Admin General.
2. **Perfil real**: unicamente `admin_general` y `rrhh` ven y pueden usar el
   control de foto oficial; el backend responde 403 al resto. La foto real se
   usa en Trabajadores, Perfil real, Asistencia, Agenda y Cubrir falta.
3. **Mi cuenta / Perfil de usuario**: columna izquierda editable por el propio
   usuario (`Foto de perfil de usuario` y `Cambiar contrasena`); columna
   derecha estrictamente solo lectura (`Perfil real` con foto oficial,
   nombre, DNI, sede, area, puesto/cargo, turno, dia de descanso, fecha de
   ingreso; 3 KPIs del mes; boton `Ver mi horario` que abre el calendario
   personal Mensual / Semanal / Quincenal sin controles de edicion).

### Verificacion ejecutada
- `node tests/horarios_regression_test.cjs`: **20/20**.
- `node tests/horarios_ui_test.cjs`: **OK**.
- `node tests/personal_workflows_ui_test.cjs`: **OK**.
- `node tests/camera_layout_check.cjs`: **OK**.
- `python -m unittest tests.test_horarios_service tests.test_users`: **59/59**.
- `python -m unittest tests.test_personal_workflows`: **21/21**.
- `node --check` en JS modificados y `python -m py_compile` en backend: **OK**.

### Como probar cada punto en local (tras recargar con Ctrl+Shift+R)
1. **Cubrir falta**: iniciar sesion (`admin_general` o `admin_sala` de la sede
   con deficit), abrir Horarios > Agenda; en la fila de cobertura de un puesto
   con badge rojo `Faltan X` hacer clic en el badge (no en el numero). Se abre
   el modal flotante con el titulo y subtitulo indicados. Verificar que solo
   aparecen trabajadores de otras sedes con cargo compatible, con foto real o
   iniciales, y badge `En descanso hoy` u `Otro turno`; no deben aparecer
   quienes ya trabajan ese dia en el mismo turno ni quienes estan de
   Vacaciones o Permiso. Pulsar `Solicitar apoyo`: el boton cambia a enviado y
   el aviso indica que queda pendiente; repetir en otra tarjeta muestra
   `Solicitud pendiente`. Entrar como `admin_general` o `rrhh` > Solicitudes y
   aprobar la solicitud tipo Apoyo.
2. **Foto real**: como `admin_general` o `rrhh`, abrir Trabajadores, hacer clic
   en el nombre de un trabajador y en `Perfil real` pulsar `Subir / editar foto
   real` (JPG/PNG/WEBP hasta 8 MB). La nueva foto debe verse en Trabajadores,
   Perfil, Asistencia, la tarjeta del trabajador en la Agenda y el modal
   Cubrir falta; guardar el trabajador desde el formulario no debe borrarla.
   Repetir con `admin_sala` o con la cuenta del propio trabajador: el control
   no aparece y un POST directo al endpoint `foto-real` responde 403.
3. **Mi cuenta**: pulsar `Mi cuenta` en el pie del menu lateral o abrir
   `/mi-cuenta` (tambien disponible en Horarios > menu `CUENTA > Mi cuenta`).
   En la columna izquierda subir una `Foto de perfil de usuario` y confirmar
   que cambia el avatar de la sesion/sidebar mientras la foto oficial del
   `Perfil real` de la derecha sigue igual; cambiar la contrasena (actual,
   nueva y confirmacion; minimo 8 caracteres con letras y numeros) y volver a
   iniciar sesion con la nueva. En la columna derecha revisar foto oficial,
   nombre, DNI, sede, area, puesto/cargo, turno, dia de descanso, fecha de
   ingreso, los 3 KPIs (Asistencias, Tardanzas, Descansos) y pulsar
   `Ver mi horario`: alternar Mensual / Semanal / Quincenal con `<`, `>` y
   `Hoy`; no debe existir ningun control de edicion en esa columna.
4. **Cache**: tras recargar con Ctrl+Shift+R, confirmar en la pestana Red que
   se cargan los assets con `v=20261228-*`.

### Ajuste Perfil de Trabajador - 28/12/2026
- Se retiro la tarjeta KPI grande `Estado laboral` (Activo / En funciones) de
  `templates/horarios/js/personal-perfil.js`; se conserva solo el chip pequeno
  `.personal-status` en la tarjeta de identidad.
- `.personal-kpis` queda con 3 tarjetas (Estado de hoy, Sede base, Resumen del
  mes) usando `repeat(auto-fit, minmax(150px, 1fr))`; se eliminaron los estilos
  `.kpi-estado` de `personal-perfil.css`.
- `personal_workflows_ui_test.cjs` valida 3 KPIs, ausencia de `.kpi-estado` y
  presencia del chip `.personal-status` con `Activo`.
- Assets `personal-perfil.css` y `personal-perfil.js` actualizados a
  `?v=20261228-personal-foto-v2` en `agenda.html`.
- Verificacion: `node tests/personal_workflows_ui_test.cjs` OK;
  `node tests/horarios_ui_test.cjs` OK; `node --check` OK.

### Rediseno Control de Mermas vinculado a Personal - 28/12/2026
- Backend (sin inflar `app.py`): `database.py` agrega `MermaDetalle`
  (`merma_detalles`, un registro por merma con `hora`, `id_area`, `id_subarea`,
  `responsables_json`, `descuento`, `monto`, `foto`, `clave_envio` unica);
  `mermas_module.py` expone `/mermas` GET/POST, `/mermas/productos`,
  `/mermas/personal`, `/mermas/catalogos`, `/mermas/<id>/evidencia` y
  `/mermas/controles/<asset>`; `mermas_service.py` centraliza la logica
  transaccional (idempotente por `clave_envio`).
- Validacion servidor: sede fijada a la sesion (editable solo `admin_general`),
  fecha/hora/turno validos, area/subarea del catalogo real, responsables
  tomados del padron real activo (`AgendaPersistencia` + `FichaTrabajador`),
  reparto del descuento en centavos sin perder el total, observaciones hasta
  5000 caracteres, foto validada y recomprimida a JPEG. Registro, detalle y
  movimiento de salida se confirman en un solo commit; si el stock no alcanza
  se rechaza con 400 sin tocar inventario.
- UI: `templates/dashboard/mermas.html` (pestanas Registrar/Historial/Resumen,
  assets `?v=20261228-mermas-v2`, `csrf_token` en formulario admin) renderiza
  `templates/mermas/registro.html` en 4 bloques sobre `#F4EEE1`; chip
  `Fijada` en Sede, boton `Ahora`, responsables como chips `Nombre · Cargo`
  con `×` y boton `+ Agregar persona`, nota de reparto en tiempo real, toggle
  `Sí`/`No`, tarjeta `Costo de la merma:` con badge de descuento, zona de foto
  con arrastre/`Ctrl+V`/archivo y chips de observaciones rapidas; acciones
  `Limpiar formulario`, `Guardar merma` y `+ Guardar y registrar otra`.
- `static/js/mermas.js`: trabajadores reales desde `/mermas/personal`
  priorizando sede/turno, reparto `S/ X por persona (dividido entre N)` en
  vivo, encabezados `X-CSRFToken` y `X-Requested-With`, guardado con
  `guardada=<id>` en redireccion y limpieza conservando fecha/sede/turno al
  usar "Guardar y registrar otra". `static/css/mermas.css` acota las reglas
  globales `form button` de `style.css` y estiliza `CustomSelect`
  (`#mermasPage select` agregado en `templates/horarios/js/custom-select.js`).
- Pruebas: `python -m unittest tests.test_mermas` 9 OK (incluye producto nuevo,
  multi-sede admin, validaciones sin tocar stock, permisos y assets privados);
  `node tests/mermas_ui_test.cjs` OK; `node tests/horarios_regression_test.cjs`
  20 OK; `node --check static/js/mermas.js` OK.
- Prueba local tras `Ctrl+Shift+R` en `/mermas`: fila `Responsable(s)` solo
  muestra trabajadores reales; con 2+ responsables y descuento `Sí` la nota y
  el badge muestran `S/ X c/u`; `+ Guardar y registrar otra` guarda, baja
  stock, muestra aviso y deja el formulario listo con fecha/sede/encargado.

### Modulo de Incidencias con linea de tiempo y vinculacion en Solicitudes - 28/12/2026
- Backend (sin inflar `app.py`): `database.py` agrega `IncidenciaDetalle`
  (`incidencia_detalles`: clave_envio unica, hora, turno, id_area/id_subarea,
  responsables_json, gravedad, foto, foto_tipo) y `RevisionAprobacion`
  (`revisiones_aprobacion`: tipo `incidencia|merma`, id_referencia, estado
  `registrada|vista|aprobada|rechazada`, visto_por/visto_en,
  resuelto_por/resuelto_en, motivo, unique por tipo+referencia);
  `db.create_all()` crea ambas tablas sin alterar tablas historicas.
- `incidencias_service.py`: valida y registra incidencias con la misma logica
  transaccional de Mermas (idempotencia por `clave_envio`, sede fijada a la
  sesion salvo `admin_general`, fecha/hora/turno, tipo de incidencia
  Tardanza/Falta injustificada/Actitud/Incumplimiento/Error operativo/Dano a
  equipos/Otro, gravedad Leve/Media/Grave, area/subarea activas, involucrados
  reales activos del padron con cargo, reparto equitativo en centavos,
  descripcion hasta 5000 caracteres, foto validada y recomprimida a JPEG).
  `actualizar_incidencia` (solo admin general) sincroniza `RevisionAprobacion`
  y los montos por persona. `incidencias_module.py` registra `/incidencias`
  GET/POST, `/incidencias/personal`, `/incidencias/catalogos`,
  `/incidencias/<id>/evidencia` (privada, `no-store`), `/incidencias/<id>/editar`
  y `/incidencias/controles/<asset>`.
- `documentos_service.py`: documento comun Incidencia/Merma con linea de
  tiempo de 3 pasos (`Registrada / En proceso` `fa-file-lines` -> `Vista por
  RR. HH. / Admin` `fa-eye` -> `Resuelta: Aprobada / Rechazada`
  `fa-circle-check`/`fa-circle-xmark`), codigos `INC-00001`/`MER-00001`,
  cabecera (fecha/hora, sede, turno, encargado), involucrados con cargo y
  `S/ X c/u`, producto/costo total en Merma, clasificacion, descripcion,
  evidencias y `puede_resolver` (solo `admin_general`/RR. HH. y no resuelto).
  Funciones: `documentos_incidencia`, `documentos_merma`,
  `listar_documentos_bandeja`, `marcar_vista` (409 `not_viewed` si se intenta
  resolver sin Vista) y `resolver_documento` (400 `reason_required` al
  rechazar sin motivo, auditoria en `AgendaAuditoria`, actualiza
  `Incidencia.proceso`). `horarios_service.unified_requests` anexa los
  documentos a la bandeja unificada (despues de plan/SQL) y
  `resolve_unified_request` despacha `incidencia|merma`; `horarios_module.py`
  expone `POST /api/horarios/bandeja/<source>/<id>/ver` y `/resolver`.
  `mermas_service.registrar_merma` crea `RevisionAprobacion` y
  `mermas_module.py` entrega `documentos` a la plantilla de Mermas.
- UI Incidencias: `templates/dashboard/incidencias.html` (pestanas
  Registrar/Historial/Reporte, historial con `.inc-steps`, KPIs y edicion
  admin), `templates/incidencias/registro.html` (4 bloques al estilo Mermas y
  vista previa de la linea de tiempo), `static/css/incidencias.css` y
  `static/js/incidencias.js` (personal real, chips `Nombre · Cargo ×`, subareas
  por area, reparto `S/ X c/u`, evidencia drag&drop/`Ctrl+V`/archivo con vista
  previa, chips de texto rapido, guardar / guardar y registrar otra).
  `templates/horarios/js/custom-select.js` incluye `#incidenciasPage select`.
  `templates/dashboard/mermas.html` muestra el `Estado` del documento
  (`Registrada/Vista/Aprobada/Rechazada`), codigo y fecha UTC; assets
  `?v=20261228-mermas-v3`.
- UI Solicitudes: `templates/horarios/agenda.html` agrega filtros Incidencias
  y Mermas y actualiza assets a `?v=20261228-solicitudes-v3`;
  `templates/horarios/js/app.js` agrega `docCardHTML` (tarjetas `request-doc`
  con badge de tipo/estado, mini timeline con iconos y `✓`, sin botones
  Aprobar/Rechazar), `mostrarDocumentoSolicitud` (modal documento
  `#documentoModal` con cabecera, timeline de 3 pasos, datos generales,
  involucrados, descuento equitativo `S/ X c/u`, producto en Merma,
  clasificacion, descripcion, galeria con zoom `#docZoomOverlay`, pie con
  motivo y Aprobar/Rechazar o solo lectura) y `abrirDocumentoSolicitud`
  (`POST /ver` automatico antes de abrir; tras `/resolver` refresca la
  bandeja y la tarjeta pasa a Historial de aprobaciones/resueltas con fecha y
  responsable). `templates/horarios/css/solicitudes.css` estiliza tarjetas y
  documento modal con paleta Punto 29 y responsive.
- Pruebas: `tests/test_incidencias.py` 8 OK; `tests/test_mermas.py`,
  `tests/test_horarios_service.py`, `tests/test_solicitudes_service.py`,
  `tests/test_personal_workflows.py`, `tests/test_users.py` OK;
  `node tests/documentos_ui_test.cjs` OK, `node tests/incidencias_ui_test.cjs`
  OK, `node tests/mermas_ui_test.cjs` OK,
  `node tests/personal_workflows_ui_test.cjs` OK,
  `node tests/horarios_ui_test.cjs` OK y
  `node tests/horarios_regression_test.cjs` 20 OK.
- Prueba local tras `Ctrl+Shift+R`: entrar como `admin_general`/`admin_sala`
  a `/incidencias`, registrar con 2 involucrados, tipo/gravedad, descuento
  `Sí`, evidencia y descripcion; en Historial verificar la linea de tiempo de
  3 pasos con iconos y `✓`. En `Gestión de Personal y Horarios -> Solicitudes`
  las tarjetas Incidencia/Merma no tienen Aprobar/Rechazar; al hacer clic se
  marca `Vista` (paso 2 con `✓`, fecha/usuario) y se abre el documento con
  imagenes ampliables; `Rechazar` exige motivo y `Aprobar`/`Rechazar`
  completan el paso 3 y mueven la tarjeta al Historial con fecha y
  responsable; en `/mermas` y `/incidencias` el estado refleja lo resuelto.
  Entrar como `rrhh` permite abrir/resolver desde Solicitudes aunque su menu
  no muestre Incidencias/Mermas (permisos de vista por rol se conservan).

### Unificacion de /mi-cuenta en /perfil - 28/12/2026

Trabajo estrictamente local, sin commit ni push. `app.py` sin cambios; no se
tocaron otros modulos. Paleta oficial Punto 29 conservada.

- `templates/base.html`: se elimino el enlace `Mi cuenta` del pie del sidebar
  (junto a `Política de privacidad`); el unico acceso es la tarjeta de usuario
  superior (`Ver mi perfil` -> `/perfil`).
- `templates/perfil.html`: vista unica `Mi perfil`; incluye
  `horarios/_mi_cuenta_panel.html` y carga `mi-cuenta.css` / `mi-cuenta.js`
  (`?v=20261228-perfil-v2`) con diseno de 2 columnas.
- `templates/horarios/_mi_cuenta_panel.html`: columna izquierda editable (foto
  de perfil de usuario propia que no sobrescribe la foto oficial de RR. HH. y
  cambio de contrasena); columna derecha solo lectura (`Perfil real` con foto
  oficial, nombre, DNI, sede, area, cargo, turno, descanso e ingreso, 3 KPIs
  del mes y boton `Ver mi horario`).
- `templates/horarios/mi_cuenta.html`: eliminada por ser plantilla duplicada.
- `horarios_module.py`: `GET /mi-cuenta` redirige 302 a `/perfil`; se mantienen
  las APIs `/api/horarios/mi-cuenta`, `/calendario`, `/avatar`, `/password` y
  `GET /mi-cuenta/assets/<path>` (allowlist CSS/JS).
- `templates/horarios/agenda.html` y `templates/horarios/js/app.js`: se quito
  la seccion `#section-mi-cuenta`, el menu `CUENTA > Mi cuenta`, sus assets y
  el hook `inicializarMiCuenta` para dejar un solo lugar (`/perfil`).
- `templates/horarios/js/mi-cuenta.js`: autoinit directo sobre
  `[data-mi-cuenta]`; sin cambios funcionales en avatar, contrasena, Perfil
  real ni calendario solo lectura.
- `templates/horarios/css/mi-cuenta.css`: ajuste minimo de margen/ancho del
  formulario de contrasena.
- Pruebas: `tests/test_ajustes.py` adaptado a la nueva vista;
  `tests/test_personal_workflows.py` verifica la redireccion de `/mi-cuenta`;
  nuevo `tests/perfil_ui_test.cjs` (2 columnas, Perfil real, KPIs, horario,
  avatar y contrasena).

Verificacion local tras `Ctrl+Shift+R`:
1. El pie del sidebar ya no muestra `Mi cuenta` junto a `Política de
   privacidad`.
2. Al hacer clic en la foto/avatar superior (`Ver mi perfil`) se abre `/perfil`
   con `Mi perfil`, las 2 columnas, `Perfil real`, KPIs y `Ver mi horario`.
3. Cambiar la foto de perfil de usuario actualiza sesion/sidebar sin tocar la
   foto oficial de RR. HH.; el cambio de contrasena valida actual, confirmacion
   y minimo 8 caracteres con letras y numeros.
4. `/mi-cuenta` redirige a `/perfil`; Horarios ya no muestra `CUENTA > Mi
   cuenta`.

### Configuracion "Turnos y horarios" vinculada a Agenda - 28/12/2026

Trabajo estrictamente local, sin commit ni push. `app.py` sin cambios; la
logica se concentra en `horarios_module.py`, `horarios_service.py` y
`templates/horarios/`. Se conserva la paleta oficial Punto 29 y los
`CustomSelect`.

- `horarios_module.py`: rutas `GET/POST /api/horarios/turnos`,
  `PUT /api/horarios/turnos/<int:turno_id>` y
  `POST /api/horarios/turnos/<int:turno_id>/estado` con `login_required` y
  `can_view('horarios')`; `/api/horarios/catalogos` devuelve los turnos
  armados con `construir_turnos_catalogo` (canonicos `MANANA`/`NOCHE` +
  personalizados persistidos).
- `horarios_service.py`: `TURNO_MANAGER_ROLES = {'admin_general', 'rrhh'}`;
  `construir_turnos_catalogo`, `listar_turnos`, `_validar_payload_turno`
  (nombre obligatorio, horas `HH:MM`, entrada distinta a salida, bloque
  obligatorio `Dia`/`Noche`, tolerancia y estado), `guardar_turno_horario`
  (crear con id entero nuevo / editar canonico o personalizado; `403` para
  otros roles; conflicto `409` por `_revision`) y `cambiar_estado_turno`.
  Persiste en `AgendaPersistencia.datos_json['turnos']` y audita con
  `entidad='turno'`. `sync_agenda_from_master` no sobrescribe `turnos`, por lo
  que los turnos personalizados permanecen tras sincronizar catalogos.
- `templates/horarios/agenda.html`: nuevo item lateral `Turnos y horarios`
  (`fa-clock`) debajo de `Cargos y areas`, seccion `#section-turnos` con
  encabezado, boton `+ Nuevo turno`, aviso de solo lectura y contenedor de
  tarjetas; estilos Punto 29 para tarjetas y modal `.shift-modal`; assets con
  `?v=20261228-turnos-v1`.
- `templates/horarios/js/app.js`: `agendaPuedeGestionarTurnos()`,
  `renderizarTurnos()` (tarjetas con nombre, bloque `Dia`/`Noche`, etiqueta
  Principal/Personalizado, horario `entrada - salida`, duracion automatica,
  estado y acciones `Editar`/`Desactivar` o `Activar`),
  `abrirModalTurnoHorario()` (crear/editar con campos Nombre, Hora de
  entrada, Hora de salida, `Pertenece al filtro: Dia/Noche`, Personalizado y
  vista previa de duracion), `cambiarEstadoTurnoHorario()`,
  `recargarTurnosHorarios()` (recarga catalogos/datos, opciones de trabajador,
  render y refresco de `CustomSelect`), selector de turno del formulario de
  trabajador con turnos activos y delegacion de `abrirFormularioGestion('turno')`.
- `templates/horarios/js/storage.js`: normalizacion `normalizarTurnosHorario`
  con `bloque`/`personalizado`; helpers `normalizarBloqueTurno`,
  `obtenerBloqueTurno`, `duracionTurnoMinutos`, `formatearDuracionTurno`,
  `normalizarFiltroTurnoAgenda`, `turnoPerteneceFiltroAgenda`,
  `obtenerBloqueHorario`, `horarioPerteneceFiltroAgenda`; al sincronizar,
  `datosRemotos.turnos` toma los turnos del catalogo remoto.
- `templates/horarios/js/calendario.js`: `obtenerFiltroAgenda` resuelve el
  bloque `Dia`/`Noche` (eligiendo canonico activo del bloque) y
  `obtenerTrabajadoresAgendaDelDia` usa `horarioPerteneceFiltroAgenda`;
  `crearCeldaSemanal` muestra `turno · horaInicio - horaFin`.
- `templates/horarios/js/horarios.js`: `obtenerHorarioReal` toma horas reales
  del turno del plan o del trabajador (incluidos personalizados) y
  `contarTrabajadoresDelDia` usa `obtenerBloqueHorario`.
- `templates/horarios/js/agenda-matriz.js`: `horarioDesdePlan` obtiene horas
  reales del turno; `cubreTurno` y la visibilidad de la matriz filtran por
  bloque incluyendo el turno extra del doblete; la celda muestra el rango real
  del turno (y ambos rangos en doblete); `Configurar dia` lista los turnos
  activos con sus horas y envia el `turnoId` seleccionado.
- `templates/horarios/css/agenda-matriz.css`: `.plan-single-field` para el
  modal de dia cuando solo se muestra un turno.
- `templates/horarios/js/personal-perfil.js`: sin cambios; ya construye las
  opciones de `Asignacion laboral` desde `obtenerTurnos()` (solo activos), por
  lo que los turnos nuevos aparecen automaticamente.
- `tests/test_horarios_service.py`: agregada
  `test_turnos_configuracion_api_blocks_and_role_gate` (alta de
  `Cocina Previa 10:00-16:00` bloque `Dia`, edicion de horas, validacion de
  bloque obligatorio, cambio de estado, `403` para `admin_sala` y alta
  permitida para `rrhh`).

Reglas funcionales verificadas:
- Solo `admin_general` y `rrhh` pueden crear/editar/desactivar turnos; el resto
  tiene lectura y recibe `403` en la API de escritura.
- Duracion automatica: `10:00-16:00` => `6.0 h`, `12:00-17:30` => `5.5 h` y
  `18:30-00:30` => `6.0 h` (cruce de medianoche).
- Filtro Agenda: `Dia` incluye turno habitual de bloque `Dia` y planes con
  turno personalizado de bloque `Dia`; `Noche` hace lo equivalente con
  `Noche` (incluido el segundo turno del doblete); `Todos` muestra todo.
- Los selectores de `Nuevo/Editar trabajador`, `Asignacion laboral (Perfil)` y
  `Configurar dia` se alimentan de `obtenerTurnos()`/catalogos, por lo que un
  turno nuevo aparece sin recargar la pagina tras guardar.

Verificacion local ejecutada:
- `node tests/horarios_regression_test.cjs` -> 20 OK.
- `python -m unittest tests.test_horarios_service` -> 40 pruebas OK.

Verificacion manual tras `Ctrl+Shift+R`:
1. Con `admin_general` o `rrhh`, abrir `/horarios` y confirmar
   `CONFIGURACION > Turnos y horarios` debajo de `Cargos y areas`.
2. En `Turnos y horarios`, ver `Manana` (`12:00 - 17:30`, `5.5 h`, bloque
   `Dia`) y `Noche` (`18:30 - 00:30`, `6.0 h`, bloque `Noche`); crear
   `Cocina Previa` con `10:00`, `16:00` y filtro `Dia`. Debe listarse con
   `6.0 h`; editarlo a `10:30 - 16:30` y confirmar el cambio.
3. En la Agenda con filtro `Dia`, abrir `Configurar dia` o `Nuevo/Editar
   trabajador`: `Cocina Previa` debe figurar en los selectores con su horario.
   Asignarlo a un trabajador y verificar que la celda muestre `10:30 - 16:30`
   (o el horario vigente) y que el trabajador aparezca bajo `Dia` y no bajo
   `Noche` por ese turno.
4. En `Asignacion laboral` del perfil del trabajador, confirmar que el turno
   nuevo aparece en el selector; probar `Desactivar` y verificar que deja de
   ofrecerse en selectores hasta `Activar`.
5. Entrar con `admin_sala`: el panel se ve en solo lectura, sin `+ Nuevo
   turno`, y las acciones de escritura no estan disponibles.

## Rediseno "Resumen general" como centro de control operativo - 28/12/2026

Trabajo estrictamente local, sin commit ni push. `app.py` sin cambios; la
logica de personal, asistencia y planificacion se consume de
`horarios_module.py`, `horarios_service.py` y `personal_service.py`. Paleta
oficial Punto 29 (`#F4EEE1`, `#E5C77F`, `#666666`, `#333333`) y tipografia
Poppins conservadas.

### 1. Backend

- `horarios_service.py`:
  - Se extrajo `unified_request_items(user)` desde `unified_requests(user)`
    (misma bandeja SQL + planes + documentos, sin cambios de permisos);
    `unified_requests` conserva la validacion de rol (`HR_ROLES`,
    `admin_sala`, `admin_almacen`) y devuelve `{solicitudes, revision}`.
  - `dashboard_summary(user)` y helpers `_dash_initials`, `_dash_utc_iso`,
    `_dash_worker_name`, `_dash_user_display`, `_dash_role_label`,
    `_dash_number` y `DASHBOARD_ROLE_LABELS`. Respuesta JSON:
    - `hoy`, `hora`, `servidorEn`, `revision` (fecha/hora America/Lima y
      revision actual de la agenda).
    - `asistencia`: proyeccion de `attendance_outcomes(data, hoy, hoy)`
      filtrada por alcance (`scoped`), con `trabajadorId`, `fecha`,
      `horaEntrada`, `horaSalida`, `estado`, `tardanza`,
      `minutosTrabajados`, `fuente`, `sedeId`.
    - `feriados`: feriados y fechas especiales de la semana en curso
      (lunes a domingo) desde `FeriadoLaboral` + `fechasEspeciales` del JSON,
      deduplicados; `{fecha, nombre, tipo, sedeId}`.
    - `actividad`: maximo 12 eventos recientes desde `AgendaAuditoria`
      (se omite `sincronizar_datos`; maximo 10 actualizaciones de agenda
      resumidas por diff de trabajadores, planificacion, permisos,
      excepciones, turnos/sedes, aprobaciones/rechazos de planificacion,
      incidencias/mermas visibles en bandeja, `rol_cargo` y `turno`) mas los
      documentos registrados en la bandeja (`Registro de merma (...)`,
      `Registro de incidencia (...)`). Cada evento: `id`, `timestamp` (UTC
      ISO), `actor`, `actorRol`, `initials`, `icon`, `tone`, `texto`,
      `workerId`.
    - `pendientes` (max. 20) y `pendientesTotal`: items sin resolver de la
      bandeja unificada (`Enviada`/`Observada` o documento no resuelto) con
      `source`, `id`, `tipo`, `tipoLabel`, `titulo`, `trabajador`, `sede`,
      `fecha`, `fechaFin`, `estado`, `origen`.
    - `apoyos`: `{solicitados, pendientes}` de los items `tipo=apoyo`
      `origen=plan`.
    - `altasMes`: trabajadores activos visibles con `fechaIngreso` del mes
      en curso; respaldo `FichaTrabajador.creado_en` por DNI.
  - `GET /api/horarios/dashboard` (en `horarios_module.py`) exige
    `login_required` y `can_view('horarios')`; responde `403 {"error":
    "forbidden"}` en caso contrario. Es solo lectura.

### 2. Frontend y plantilla

- `templates/horarios/agenda.html`: nueva hoja
  `css/dashboard.css?v=20261228-dashboard-v1` y `js/app.js?v=20261228-dashboard-v1`.
  Reemplazo completo de `#section-dashboard.page-section.active.dash-dashboard`:
  - Cabecera `.dash-header`: titulo `Resumen general`, subtitulo
    `Estado del personal, asistencia del día y planificación de sedes.` y
    botones `#btnNewWorker` (`+ Agregar trabajador`, `.dash-btn-primary`) y
    `#btnExportDashboard` (`Exportar resumen`, `.dash-btn-outline`).
  - Bloque 1 `.dash-metrics-grid` (2 filas x 4 columnas): 8 tarjetas
    `.dash-metric-card` con icono Font Awesome y badges
    (`#statWorkers*`, `#statDay*`, `#statNight*`, `#statDouble*`,
    `#statRest*`, `#statPermission*`, `#statAbsence*`, `#statVacation*`)
    incluyendo subtexto y nombres cortos (`stat*Names`).
  - Bloque 2 `.dash-main-grid` con 3 columnas: `Personal por sede`
    (`#dashboardLocations`, `#dashboardSitesFooter`), `Estado de asistencia
    hoy` con pill `Tiempo real`, donut SVG (`#dashAttendanceDonut`,
    `#dashDonutProgress`, `#dashAttendancePct`, `#dashAttendanceDetail`),
    `#dashAttendanceStates` y `#dashSupportLink`/`#dashSupportText`; y
    `Actividad reciente y solicitudes` con tabs `[data-dash-tab]`
    (`cambios` / `pendientes`), `#dashPendingCount`, `#dashboardActivity`,
    `#dashPendingList`, `#dashActivityFooterNote` y `[data-dash-goto]`.
  - Bloque 3 `.dash-week-card`: `Planificación semanal`,
    `#dashboardWeekSubtitle`, boton `Ver agenda completa`
    (`data-section-button="agenda"`) y `#dashboardWeekGrid`.
  - Se elimino el markup anterior (`.stats-grid`, `.secondary-stats`,
    `.dashboard-grid`, `.quick-calendar`, `#dashboardQuickDays`).
- `templates/horarios/css/dashboard.css` (nuevo): estilos `.dash-*` sobre
  `#F4EEE1`, con tarjetas blancas, acentos dorados, badges por tono
  (`is-green`, `is-amber`, `is-red`, `is-blue`, `is-slate`, `is-violet`,
  `is-gray`, `is-gold`), barras de sede, donut, timeline con linea vertical,
  pestañas y tarjetas semanales (incluye `.is-today`, `.is-past`, `.is-rush`,
  `.is-special`). Responsive en 1280, 1024, 860, 600 y 380 px.
- `templates/horarios/js/app.js`:
  - `inicializarBotones` enlaza `#btnExportDashboard` con
    `exportarResumenGeneralDashboard`; `inicializarNavegacion` refresca el
    dashboard al volver a el desde el menu lateral; `cambiarSeccion` protege
    `#pageTitle`/`#pageDescription` cuando no existen en el DOM.
  - `renderizarDashboard()` pinta con datos locales y luego llama
    `solicitarResumenDashboardServidor()` (TTL 20 s, sin peticiones
    simultaneas; si falla la API se conserva el resumen local).
  - Helpers: `dashboardHoyISO`, `dashboardMinutosHora`,
    `dashboardHoraActualMinutos` (hora del servidor o America/Lima),
    `dashboardIniciales`, `dashboardNombreCorto`, `dashboardFechaCorta`,
    `dashboardTiempoRelativo`, `dashboardBloqueHorario`,
    `dashboardClasificarTrabajador`, `dashboardMapaAsistencia`,
    `dashboardNombreSede` (`Oficina` => `Oficina / Admin`),
    `dashboardActividadLocal` (respaldo desde `historial`).
  - Clasificacion por trabajador: `descanso`/`vacaciones`/`falta`/
    `permiso|licencia|suspension|incapacidad` del horario; luego marcas del
    dia (`falta`, `descanso` o `horaEntrada` => `trabajando`); sin marca,
    compara la hora actual de Lima con `horaInicio` del plan o turno:
    antes de iniciar => `por_ingresar`, si no => `trabajando`.
  - Metricas: `enFunciones = trabajando + por_ingresar`,
    `asistenciaPct = round(enFunciones/total*100)`; Turno dia = programados
    con bloque distinto de Noche; Turno noche = bloque Noche y hora de
    entrada del turno Noche; Dobletes = `resumen.dobletes` o
    `horario.doblete` y horas extra por `duracionTurnoMinutos` del turno
    extra; Descansos por area; Permisos/vacaciones desde `permisos` y
    `planificacionDias`; Faltas/alertas con `obtenerAlertasPlanificacion`.
  - Sedes: ordenadas por cantidad y `Sin sede asignada` al final; badge por
    sede: rojo `x/y Presentes | N Falta(s)` si hay faltas, gris azulado
    `... | N Descanso(s)` si hay descansos, verde `... | 0 Faltas` en el
    resto; pie `Total hoy: N de T en funciones · D descanso(s)`.
  - Donut: `stroke-dasharray = (2*pi*50*pct/100) (2*pi*50)`; 5 filas de
    estado (`Trabajando`, `Por ingresar`, `En descanso`, `Faltas
    registradas`, `En permiso / vacaciones`) y enlace de apoyos.
  - Actividad: timeline con iniciales, actor, tiempo relativo y texto;
    pestana `Pendientes` con filas clicables y `pendientesTotal`; enlaces a
    `Solicitudes` via `cambiarSeccion("solicitudes")`.
  - Planificacion semanal: lunes a domingo de la semana de `hoy`
    (`obtenerResumenSemana`), subtitulo `Lunes 28 Dic – Domingo 03 Ene`,
    hitos desde `fechasEspeciales` del JSON y `feriados` del servidor (con
    filtro de sede para roles no globales); 7 tarjetas `button[data-dash-day]`
    con `HOY`, numero grande, `N Trab. programados`, descansos/permisos/
    vacaciones y hasta 2 etiquetas (`is-rush` / `is-special`). Al hacer clic
    abre la Agenda en esa fecha (`fechaCalendario`, `cambiarSeccion("agenda")`,
    `renderizarCalendario()`).
  - `exportarResumenGeneralDashboard()` arma un CSV por secciones (Resumen
    general, Metricas, Personal por sede, Estado de asistencia, Planificacion
    semanal) con `exportarCSV` (o Blob de respaldo) y notifica `Resumen
    general exportado en CSV.`.
- `tests/test_horarios_service.py`: nueva prueba
  `test_dashboard_summary_api_contract_and_role_gate` que valida el contrato
  JSON de `/api/horarios/dashboard`, feriado de la semana, evento de
  auditoria en actividad, `200` para `admin_sala` y `403` para `cajera`.

### 3. Verificacion ejecutada

- `node --check templates/horarios/js/app.js`: OK.
- `node tests/horarios_regression_test.cjs`: 20 OK.
- `node tests/horarios_ui_test.cjs` y
  `node tests/personal_workflows_ui_test.cjs`: OK.
- `python -m unittest tests.test_horarios_service`: 41 pruebas OK.
- `python -m unittest tests.test_personal_workflows
  tests.test_asistencia_service tests.test_solicitudes_service
  tests.test_horarios_service`: OK.
- La suite completa (`unittest discover -s tests -p "test_*.py"`) tiene 6
  errores preexistentes ajenos a este cambio (`test_ajustes` por constraint
  `agenda_persistencia`, `test_fixes` por `current_user` nulo en
  `_process_arqueo_save`, `test_operational` por falta del rol `supervisor`).
- Verificacion HTTP/navegador local con una copia de la BD en
  `127.0.0.1:5010`: login `admin`, `/horarios` 200 con el nuevo markup y
  `/api/horarios/dashboard` 200 JSON; sin errores de consola ni peticiones
  >= 400. Render real: 18 activos, 7 turno dia (100%), 7 turno noche, 3
  descansos, 1 vacacion activa, 5 filas de sede, donut 78% (14 de 18), 11
  eventos de actividad, 4 pendientes, semana `Lunes 28 Dic – Domingo 03 Ene`
  con hitos `Año Nuevo / Fin de año` (jue 31) y `Año Nuevo` (vie 1); pestana
  Pendientes, boton Exportar, tarjeta semanal y navegacion de regreso
  verificados.
- Capturas: `.codex-test-deps/dashboard-1440-full.png` y
  `.codex-test-deps/dashboard-mobile-390x844.png`.

### 4. Como probar en local tras recargar con `Ctrl+Shift+R`

1. Reiniciar el servidor local si estaba corriendo sin recarga automatica
   (`python app.py`); las rutas nuevas viven en `horarios_module.py` y
   `horarios_service.py`.
2. Iniciar sesion como `admin` (`admin_general`) y abrir `/horarios`;
   recargar con `Ctrl+Shift+R`. Debe verse el encabezado `Resumen general`,
   el subtitulo y los botones `+ Agregar trabajador` y `Exportar resumen`.
3. Revisar las 8 tarjetas: `Trabajadores activos` (con `+N este mes`),
   `Turno dia` (`% Asistencia`), `Turno noche` (`Entrada 18:30` y `por
   llegar`), `Dobletes / Horas extra`, `Descansos hoy` (desglose por area y
   nombres), `Permisos / Licencias`, `Faltas / Alertas` y `Vacaciones
   activas` (fecha `Hasta ...`). Cambiar un estado/descanso en la Agenda y
   volver al dashboard: los valores deben actualizarse.
4. En la fila central confirmar `Personal por sede` (barras, conteos,
   badges y pie `Total hoy`), `Estado de asistencia hoy` (donut, 5 estados y
   enlace de apoyos) y `Actividad reciente y solicitudes`: alternar
   `Ultimos cambios` / `Pendientes (N)` y abrir `Ver solicitudes >`.
5. Pulsar `Exportar resumen`: debe descargarse un CSV `resumen-general-
   AAAA-MM-DD.csv` y aparecer el aviso `Resumen general exportado en CSV.`
   (requiere cargar la API para incluir actividad y pendientes del servidor).
6. En `Planificacion semanal` revisar las 7 tarjetas LUN-DOM, el subtitulo
   de la semana y los hitos (`Año Nuevo` el vie 1, `Año Nuevo / Fin de año`
   el jue 31 si estan cargados). Hacer clic en cualquier dia debe abrir la
   Agenda en esa fecha; `Ver agenda completa` lleva a la Agenda.
7. Probar con un rol de sede (`admin_sala`): solo debe mostrar el personal y
   la informacion de su sede; con un rol sin permiso de Horarios (p. ej.
   `cajera`) `/api/horarios/dashboard` debe responder `403`.

## Tareo Excel profesional en Reportes — 28/12/2026

Trabajo estrictamente local, sin commit ni push. `app.py` sin cambios: toda la
logica de exportacion Excel con `openpyxl` vive en `horarios_service.py` y se
invoca desde `horarios_module.py`. Se conserva la paleta Punto 29 (`#F4EEE1`,
`#E5C77F`, `#666666`, `#333333`) y se agrega `#E5E0D5` para bordes finos.

### 1. Backend

- `horarios_service.py`:
  - `TAREO_STATUS_META`: `A` Trabajo (`#DCFCE7`/`#166534`), `D` Descanso
    (`#FEF3C7`/`#666666`), `F` Falta (`#FEE2E2`/`#991B1B`), `P` Permiso
    (`#DBEAFE`/`#1D4ED8`), `V` Vacaciones (`#EDE9FE`/`#6D28D9`), `DB` Dobleteo
    (`#FFEDD5`/`#C2410C`) y `AP` Apoyo (`#CCFBF1`/`#0F766E`).
  - `TAREO_COUNT_COLUMNS` (`ASISTENCIA`, `FALTA`, `DESCANSOS`,
    `PERMISO / LIC.`, `VACACIONES`, `TARDANZAS`, `APOYOS`) y
    `TAREO_HOUR_COLUMNS` (`HRS. PROGRAMADAS`, `HRS. EFECTIVAS`,
    `SALDO (HRS.)`, `HRS. EXTRAS`).
  - Helpers `_tareo_time_minutes`, `_tareo_span_minutes` (soporta turnos que
    cruzan medianoche), `_tareo_turno_minutes`, `_tareo_code_for_schedule`,
    `_tareo_sede_name` y `_tareo_data(period)`.
  - `_tareo_data` replica la resolucion de horarios de la Agenda
    (`obtenerHorarioReal` / `horarioDesdePlan`): cambios permanentes de
    `historial`, `diaDescanso`, `excepciones` (`estado_dia`,
    `cambio_descanso`, `cambio_turno`, `apoyo` confirmado, `doblete`),
    `permisos`, `planificacionDias` (ignora planes rechazados; el apoyo usa
    `sedeDestinoId`) y solicitudes SQL `SolicitudLaboral` de tipo `apoyo`
    aprobadas. Solo incluye trabajadores `activo` con al menos un dia en la
    sede; `Estado` es `Activo` si la sede base coincide o `Apoyo` si solo
    aparece por apoyo; `Turno` es `DIA`, `NOCHE` o `Personalizado`. Las
    faltas/descansos registrados en asistencia (`attendance_outcomes`)
    prevalecen en el codigo del dia. Horas programadas = duracion de turnos
    (`A`, `DB` con ambos turnos, `AP`); efectivas = minutos trabajados (con
    respaldo en `horaEntrada`/`horaSalida`); saldo = efectivas - programadas;
    extras = maximo(0, efectivas - programadas). `OBSERVACIONES` resume
    tardanzas/minutos, faltas, permisos, vacaciones, dobleteo y apoyos.
  - `build_tareo_workbook(period)`: hoja `Tareo`.
    - Fila 1 fusionada: `Tareo de Personal PUNTO 29 — <Sede> (Periodo:
      dd/mm/yyyy al dd/mm/yyyy)`, negrita 14, fondo `#F4EEE1`.
    - Fila 2: fondo `#333333`, texto blanco negrita centrado, borde inferior
      dorado `#E5C77F`, altura 28pt; `freeze_panes` en `E3` (despues de
      `Nombres` y debajo del encabezado).
    - Columnas: `Estado`, `Turno`, `DNI`, `Nombres`; una columna por dia del
      periodo (`dd/mm`); 7 columnas de conteo; 4 de horas; `OBSERVACIONES`.
    - Celdas de dia centradas con fondo/texto del estado; `HRS. PROGRAMADAS`
      fondo `#FAF7F0`; `HRS. EFECTIVAS` fondo `#F0FDF4`; formatos
      `0.0 "h"` y saldo `+0.0 "h";-0.0 "h";0.0 "h"` con fondo rojo
      `#FEE2E2`/texto `#991B1B` si es negativo o verde `#DCFCE7`/`#166534` si
      es positivo. Bordes finos `#E5E0D5` en toda la matriz y alineacion
      vertical centrada.
    - Fila `TOTALES` negrita, fondo `#F4EEE1`, borde superior doble, con
      formulas `=SUM(<col>3:<col>N)` en conteos y en las 4 columnas de horas.
    - Autoajuste real por columna (`max_len + 4`; incluye encabezado, datos y
      leyenda; topes 70 observaciones, 55 nombres, 18 DNI) y altura de fila
      segun texto envuelto en nombres/observaciones.
    - Leyenda de colores debajo (`A = Trabajo`, `D = Descanso`, `F = Falta`,
      `P = Permiso`, `V = Vacaciones`, `DB = Dobleteo`, `AP = Apoyo`) con
      etiquetas literales seguras (`'= Trabajo`, etc. para evitar que Excel
      las evalue como formulas) y nota de `SALDO (HRS.)` y `TARDANZAS`.
  - `export_tareo_report(payload, user)`: valida `id_periodo` (400), periodo
    inexistente (404) y sede con `assert_site` (403); responde el `.xlsx`
    como adjunto `tareo_<sede-slug>_<inicio>_<fin>.xlsx`.
- `horarios_module.py`: `GET /api/horarios/reportes/<formato>` mantiene
  `can_view('horarios')` y formatos permitidos; `xlsx` y `xlsx_planilla`
  llaman a `horarios_service.export_tareo_report`; `pdf` y `csv` siguen en
  `reportes_cierre_service.export_report`.
- `reportes_cierre_service.py`: `export_report` valida periodo y sede y
  deriva `xlsx`/`xlsx_planilla` a `horarios_service.export_tareo_report`;
  formatos desconocidos responden 400. Se elimino la generacion plana
  anterior con `Workbook` y su import; CSV y PDF quedan intactos.
- `tests/test_horarios_service.py`: nueva prueba
  `test_tareo_xlsx_export_formatting_formulas_and_scope` que valida titulo con
  sede y periodo, encabezados oscuros con borde dorado, `freeze_panes` `E3`,
  los 7 estados con sus colores, contadores, horas/formatos/fondos, saldo
  condicional, observaciones, fila `TOTALES` con `=SUM(...)`, leyenda, nota,
  autoajuste, `xlsx_planilla` con el mismo Tareo y `403` para `admin_sala` de
  otra sede.

### 2. Pruebas

- `node tests/horarios_regression_test.cjs`: 20 OK.
- `python -m unittest tests.test_horarios_service`: 42 pruebas OK.
- `python -m unittest tests.test_reportes_cierre_service`: 5 pruebas OK.

### 3. Verificacion ejecutada

- Muestra real generada con una copia de `instance/mi_app.db` (periodo 1
  `Produccion`: 2 filas activas; periodo 2 `Sede 17`: 7 filas): se comprobo
  titulo con sede/periodo, 47 columnas (4 fijas + 31 dias + 7 conteos + 4
  horas + observaciones), `freeze_panes` `E3`, codigos `A`, `D`, `F`, `P`, `V`
  con colores, formulas `=SUM(...)` en `TOTALES`, leyenda y nota. Muestras:
  `.codex-test-deps/tareo-local-sample.xlsx` y
  `.codex-test-deps/tareo-local-sample-2.xlsx`; la copia temporal de BD fue
  eliminada.

### 4. Como probar en local tras recargar con `Ctrl+Shift+R`

1. Reiniciar `python app.py` si estaba activo antes del cambio y recargar
   `/horarios` con `Ctrl+Shift+R`.
2. Ir a `Reportes`, elegir un periodo de cierre y pulsar `Excel` o
   `Planilla XLSX`: ambos descargan `tareo_<sede>_<inicio>_<fin>.xlsx` con el
   nuevo Tareo.
3. Abrir el archivo en Excel y confirmar: fila 1 con
   `Tareo de Personal PUNTO 29 — <Sede> (Periodo: ...)` en crema, fila 2
   carbon con linea dorada, panel inmovilizado en `E3`, dias con letras
   `A/D/F/P/V/DB/AP` coloreadas, columnas `HRS. PROGRAMADAS`, `HRS.
   EFECTIVAS`, `SALDO (HRS.)` y `HRS. EXTRAS` en horas, fila `TOTALES` con
   formulas que suman conteos y horas, leyenda de colores y nota al pie.
4. Pulsar `Planilla CSV` para confirmar que sigue descargando CSV de texto
   plano; `PDF` conserva el reporte PDF.
