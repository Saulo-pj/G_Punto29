"""Aditive, non-destructive schema compatibility for labor tables."""
from sqlalchemy import inspect, text


_MISSING_COLUMNS = {
    'horarios_planificados': {
        'estado': "VARCHAR(20) NOT NULL DEFAULT 'trabaja'",
        'id_solicitud': 'INTEGER REFERENCES solicitudes_laborales(id_solicitud)',
    },
    'marcaciones_asistencia': {
        'id_sede_destino': 'INTEGER REFERENCES sedes(id_sede)',
        'id_tramo': 'INTEGER NOT NULL DEFAULT 1',
        'es_doblete': 'BOOLEAN NOT NULL DEFAULT FALSE',
        'es_apoyo': 'BOOLEAN NOT NULL DEFAULT FALSE',
    },
    'solicitudes_correccion_marcacion': {
        'evidencia_nombre': 'VARCHAR(255)',
        'evidencia_ruta': 'VARCHAR(500)',
    },
    'roles': {
        'nombre_mostrar': 'VARCHAR(50)',
        'nombre_normalizado': 'VARCHAR(80)',
        'descripcion': 'VARCHAR(255)',
        'activo': 'BOOLEAN NOT NULL DEFAULT TRUE',
        'id_cargo': 'INTEGER',
        'id_area': 'INTEGER',
        'id_subarea': 'INTEGER',
    },
}


def ensure_rrhh_schema(engine):
    """Add labor columns introduced after an existing database was created."""
    added = []
    dialect = engine.dialect.name
    with engine.begin() as connection:
        for table_name, columns in _MISSING_COLUMNS.items():
            inspector = inspect(connection)
            if not inspector.has_table(table_name):
                continue
            for column_name, definition in columns.items():
                existing = {
                    column['name']
                    for column in inspect(connection).get_columns(table_name)
                }
                if column_name in existing:
                    continue
                if dialect == 'postgresql':
                    statement = (
                        f'ALTER TABLE {table_name} ADD COLUMN IF NOT EXISTS '
                        f'{column_name} {definition}'
                    )
                else:
                    statement = (
                        f'ALTER TABLE {table_name} ADD COLUMN '
                        f'{column_name} {definition}'
                    )
                connection.execute(text(statement))
                added.append((table_name, column_name))
    return tuple(added)
