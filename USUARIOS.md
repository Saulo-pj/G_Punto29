# Usuarios, roles y ubicación de sesión

La gestión está en **Usuarios** (`/admin/usuarios`), accesible al Administrador General. Incluye filtros combinables, creación, edición y activación/desactivación. Los formularios antiguos de Ajustes usan la misma validación; eliminar usuarios se reemplaza por desactivarlos para conservar la trazabilidad.

Al iniciar la aplicación, la migración agrega los campos faltantes sin eliminar registros. Conserva los ID y nombres completos antiguos; al editar un usuario, el administrador completa sus nombres/apellidos y un DNI válido. No se divide automáticamente un nombre antiguo porque sus apellidos no se pueden inferir con certeza. Cambiar el DNI actualiza las referencias históricas en una transacción.

Los selectores de usuarios ofrecen exactamente **Mañana**, **Noche** y **N/A**, en ese orden, con claves internas `MANANA`, `NOCHE` y `NA`. La migración normaliza `Manana` y `Turno Mañana` a `Mañana` y reasigna los usuarios a la clave canónica. Los identificadores históricos alternativos se conservan fuera de los selectores: fusionarlos podría colisionar con restricciones únicas de cierres, recordatorios o plantillas y perder registros. Los cierres históricos siguen vinculados a su turno original, con nombre normalizado.

`puede_cambiar_sede` y `puede_cambiar_turno` son independientes y comienzan en `False`. Solo Administrador de Sede y Cajera pueden habilitarlos. El permiso antiguo `puede_cambiar_turno_sede=True` activa ambos y luego se pone en `False`; la columna queda deprecada y no se usa para autorizar. Así, los reinicios no vuelven a activar permisos revocados. El Administrador General mantiene su acceso global. Los selectores de sesión se bloquean por separado y el backend rechaza cambios no autorizados. Revocar un permiso restablece solo esa dimensión a la asignación del usuario, conservando la otra si sigue autorizada. La selección de sesión nunca modifica la asignación persistida.

Antes del cambio de ubicación, la interfaz sincroniza las operaciones pendientes. Los nuevos envíos incluyen su sede y turno de origen; el servidor rechaza los que no coincidan con la sesión actual. El cambio invalida la caché de páginas offline y los borradores nuevos se separan por ubicación.

Cajera puede consultar incidencias y mermas; su escritura está deshabilitada por defecto y se puede configurar en la matriz. Las subáreas de Cocinero son Caliente, Frío y General.

Pruebas específicas: `python -m unittest discover -s tests -p test_users.py`. Las pruebas de DOM requieren Node.js y jsdom, igual que las pruebas de interfaz existentes.
