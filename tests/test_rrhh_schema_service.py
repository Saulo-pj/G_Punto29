import unittest

from sqlalchemy import create_engine, text

from rrhh_schema_service import ensure_rrhh_schema


class RrhhSchemaServiceTest(unittest.TestCase):
    def test_upgrades_older_labor_tables_without_losing_rows(self):
        engine = create_engine('sqlite:///:memory:')
        with engine.begin() as connection:
            connection.execute(text('CREATE TABLE sedes (id_sede INTEGER PRIMARY KEY)'))
            connection.execute(text(
                'CREATE TABLE solicitudes_laborales (id_solicitud INTEGER PRIMARY KEY)'
            ))
            connection.execute(text(
                'CREATE TABLE horarios_planificados (id_horario INTEGER PRIMARY KEY, '
                'id_ficha INTEGER NOT NULL, fecha DATE NOT NULL, id_turno VARCHAR(20) NOT NULL, '
                'hora_entrada VARCHAR(5) NOT NULL, hora_salida VARCHAR(5) NOT NULL, '
                'refrigerio_minutos INTEGER NOT NULL, id_sede INTEGER NOT NULL, '
                'creado_por VARCHAR(50) NOT NULL, creado_en TIMESTAMP NOT NULL)'
            ))
            connection.execute(text(
                'CREATE TABLE marcaciones_asistencia (id_marcacion INTEGER PRIMARY KEY, '
                'id_ficha INTEGER NOT NULL, id_sede INTEGER NOT NULL, fecha DATE NOT NULL, '
                'tipo VARCHAR(30) NOT NULL, marca_timestamp TIMESTAMP NOT NULL, '
                'origen VARCHAR(20) NOT NULL, id_dispositivo VARCHAR(100), '
                'codigo_externo VARCHAR(100), timestamp_dispositivo TIMESTAMP, '
                'creado_por VARCHAR(50) NOT NULL, creado_en TIMESTAMP NOT NULL)'
            ))
            connection.execute(text(
                'CREATE TABLE solicitudes_correccion_marcacion ('
                'id_solicitud INTEGER PRIMARY KEY, id_marcacion INTEGER NOT NULL, '
                'id_sede INTEGER NOT NULL, propuesto_por VARCHAR(50) NOT NULL, '
                'motivo TEXT NOT NULL, valor_propuesto_json TEXT NOT NULL, '
                'estado VARCHAR(20) NOT NULL, revisado_por VARCHAR(50), '
                'revisado_en TIMESTAMP, creado_en TIMESTAMP NOT NULL)'
            ))
            connection.execute(text(
                "INSERT INTO marcaciones_asistencia "
                "(id_marcacion, id_ficha, id_sede, fecha, tipo, marca_timestamp, "
                "origen, creado_por, creado_en) "
                "VALUES (7, 2, 1, '2026-12-27', 'entrada', "
                "'2026-12-27 08:00:00', 'manual', 'admin', '2026-12-27 08:00:00')"
            ))

        added = ensure_rrhh_schema(engine)
        self.assertIn(('marcaciones_asistencia', 'id_sede_destino'), added)
        self.assertEqual(len(added), 8)
        self.assertEqual(ensure_rrhh_schema(engine), ())
        with engine.connect() as connection:
            row = connection.execute(text(
                'SELECT id_marcacion, id_sede_destino, id_tramo, es_doblete, es_apoyo '
                'FROM marcaciones_asistencia WHERE id_marcacion = 7'
            )).one()
            self.assertEqual(tuple(row), (7, None, 1, 0, 0))
            self.assertEqual(connection.execute(text(
                'SELECT COUNT(*) FROM marcaciones_asistencia'
            )).scalar_one(), 1)
        engine.dispose()


if __name__ == '__main__':
    unittest.main()
