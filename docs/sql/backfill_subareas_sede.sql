-- backfill_subareas_sede.sql
-- Repobla los vinculos sede -> area -> subarea (tabla `subareas_sede`) que usa
-- Pedidos Almacen ("Pedido Maestro") para mostrar sus pestanas de area.
--
-- Contexto:
--   `enabled_areas(sede)` (pedidos_service.py) calcula las areas SOLO a partir de
--   `subareas_sede` y NO tiene fallback. Si la tabla esta vacia, Pedidos arranca
--   sin areas. Inventario si tiene fallback, por eso ahi si se ven.
--
-- Alcance:
--   Solo INSERTA en `subareas_sede`. No toca `areas_sede`, no borra ni renombra
--   nada. Es idempotente: solo actua sobre sedes que hoy no tienen ningun vinculo.
--
-- Orden recomendado:
--   1) Desplegar la app con el fix de arranque y confirmar que levanta.
--   2) Ejecutar este script en la consola de PostgreSQL de Railway.
--   3) Reiniciar el servicio `web` para que Pedidos recargue las areas.
--
-- Motor: PostgreSQL (Railway).

BEGIN;

-- Estado previo (referencia):
--   SELECT count(*) FROM subareas_sede;

-- Enlaza cada sede SIN configuracion con sus subareas FISICAS activas.
INSERT INTO subareas_sede (id_sede, id_area, id_subarea, activo)
SELECT s.id_sede, sub.id_area, sub.id_subarea, TRUE
FROM sedes s
JOIN subareas sub ON sub.activo = TRUE
JOIN areas a ON a.id_area = sub.id_area AND a.activo = TRUE
WHERE COALESCE(sub.tipo_subarea, 'ambos') IN ('fisica', 'ambos')
  AND NOT EXISTS (
      SELECT 1 FROM subareas_sede y WHERE y.id_sede = s.id_sede
  )
ON CONFLICT (id_sede, id_area, id_subarea) DO UPDATE SET activo = TRUE;

COMMIT;

-- Verificacion (referencia): deberia listar las areas/subareas por sede.
--   SELECT ss.id_sede, a.nombre_area, s.nombre_subarea, ss.activo
--   FROM subareas_sede ss
--   JOIN areas a ON a.id_area = ss.id_area
--   JOIN subareas s ON s.id_subarea = ss.id_subarea
--   ORDER BY ss.id_sede, a.nombre_area;
