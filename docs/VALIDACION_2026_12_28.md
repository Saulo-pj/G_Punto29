# Validacion previa a GitHub

- Donut: tres segmentos 3/2/2 con colores #16A34A, #D97706 y #64748B;
  centro 71%, Asistencia hoy, 5 de 7; tooltips y resaltado cruzado.
  Prueba reproducible: `node tests/dashboard_donut_test.cjs`.
- 170 pruebas Python de los modulos modificados pasan con SQLite en memoria.
- Diez suites JavaScript pasan con jsdom; no utilizan la base de produccion.
- Cuatro errores de `tests.test_fixes.TestArqueoFixes` por ausencia de usuario
  autenticado se reproducen tambien ejecutando el app.py anterior de HEAD.
  No se modifico el comportamiento de Arqueo para ocultar esos errores.
- Migraciones de areas/subareas usan BOOLEAN DEFAULT TRUE, compatible con
  PostgreSQL. La normalizacion de catalogos conserva IDs y registros heredados
  equivalentes; no elimina areas/subareas al arrancar.
- La prueba de esquema verifica conservacion de marcaciones e idempotencia.
  Otra prueba verifica dos sincronizaciones conservando IDs heredados.
- Railway conecta el repositorio a main. El intento de crear un backup manual
  fue rechazado porque el workspace no dispone del plan Pro; no se creo backup.
  No se verificaron las migraciones contra una copia de PostgreSQL de produccion.
- No incluir cookies, HTML de login, bases locales ni directorios de herramientas.
