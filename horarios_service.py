"""Validacion y escritura atomica de agenda con comparacion optimista."""
import copy
import json
import re
import unicodedata
import uuid
import logging
from datetime import date, datetime, timedelta, timedelta, timezone
from zoneinfo import ZoneInfo
from flask import jsonify
from sqlalchemy import update
from sqlalchemy.exc import IntegrityError
from database import db, AgendaPersistencia, AgendaAuditoria, Usuario

logger = logging.getLogger(__name__)

COLLECTIONS = {'trabajadores', 'permisos', 'excepciones', 'asistencias', 'historial', 'areas', 'subareas', 'cargos', 'sedes', 'turnos', 'asignacionesCatalogo', 'planificacionDias', 'fechasEspeciales'}
CATALOGS = {'areas', 'subareas', 'cargos', 'sedes', 'turnos', 'configuracion', 'asignacionesCatalogo', 'fechasEspeciales'}
PATCH_ALIASES = {
    'subarea': 'subareas',
    'puesto': 'subareas',
    'puestos': 'subareas',
    'subareasPuestos': 'subareas',
    'sub_areas': 'subareas',
    'asignaciones_catalogo': 'asignacionesCatalogo',
}

PATCH_COLLECTIONS = COLLECTIONS

PLANNED_STATES = {'trabaja', 'descanso', 'permiso', 'vacaciones', 'doblete', 'apoyo'}
TURNO_MANAGER_ROLES = {'admin_general', 'rrhh'}


def _texto_sin_acentos(value):
    return ''.join(
        c for c in unicodedata.normalize('NFD', str(value or ''))
        if not unicodedata.combining(c)
    ).strip().lower()


def normalizar_bloque_turno(value):
    """Clasifica un turno dentro del macro-turno Día o Noche del local."""
    texto = _texto_sin_acentos(value)
    if texto in {'dia', 'day', 'manana', 'matutino', 'dia/manana'}:
        return 'Día'
    if texto in {'noche', 'night', 'nocturno', 'tarde', 'tarde/noche'}:
        return 'Noche'
    return ''


def bloque_legacy_turno(turno):
    if not isinstance(turno, dict):
        return 'Día'
    gid = str(turno.get('id_global') or '').upper()
    if gid == 'NOCHE':
        return 'Noche'
    if gid == 'MANANA':
        return 'Día'
    nombre = _texto_sin_acentos(turno.get('nombre'))
    if 'noche' in nombre or 'tarde' in nombre:
        return 'Noche'
    return 'Día'


def bloque_turno(turno):
    explicito = normalizar_bloque_turno(turno.get('bloque') if isinstance(turno, dict) else '')
    return explicito or bloque_legacy_turno(turno)


def agenda_today():
    return datetime.now(ZoneInfo('America/Lima')).date()


PERU_SPECIAL_DATES_2026_2027 = (
    # Feriados nacionales de Perú 2026 (16)
    ('2026-01-01', 'feriado', 'Año Nuevo'),
    ('2026-04-02', 'feriado', 'Jueves Santo'),
    ('2026-04-03', 'feriado', 'Viernes Santo'),
    ('2026-05-01', 'feriado', 'Día del Trabajo'),
    ('2026-06-07', 'feriado', 'Batalla de Arica y Día de la Bandera'),
    ('2026-06-29', 'feriado', 'San Pedro y San Pablo'),
    ('2026-07-23', 'feriado', 'Día de la Fuerza Aérea del Perú'),
    ('2026-07-28', 'feriado', 'Fiestas Patrias (Independencia)'),
    ('2026-07-29', 'feriado', 'Fiestas Patrias (Gran Parada Militar)'),
    ('2026-08-06', 'feriado', 'Batalla de Junín'),
    ('2026-08-30', 'feriado', 'Santa Rosa de Lima'),
    ('2026-10-08', 'feriado', 'Combate de Angamos'),
    ('2026-11-01', 'feriado', 'Día de Todos los Santos'),
    ('2026-12-08', 'feriado', 'Inmaculada Concepción'),
    ('2026-12-09', 'feriado', 'Batalla de Ayacucho'),
    ('2026-12-25', 'feriado', 'Navidad'),
    # Feriados nacionales de Perú 2027 (16)
    ('2027-01-01', 'feriado', 'Año Nuevo'),
    ('2027-03-25', 'feriado', 'Jueves Santo'),
    ('2027-03-26', 'feriado', 'Viernes Santo'),
    ('2027-05-01', 'feriado', 'Día del Trabajo'),
    ('2027-06-07', 'feriado', 'Batalla de Arica y Día de la Bandera'),
    ('2027-06-29', 'feriado', 'San Pedro y San Pablo'),
    ('2027-07-23', 'feriado', 'Día de la Fuerza Aérea del Perú'),
    ('2027-07-28', 'feriado', 'Fiestas Patrias (Independencia)'),
    ('2027-07-29', 'feriado', 'Fiestas Patrias (Gran Parada Militar)'),
    ('2027-08-06', 'feriado', 'Batalla de Junín'),
    ('2027-08-30', 'feriado', 'Santa Rosa de Lima'),
    ('2027-10-08', 'feriado', 'Combate de Angamos'),
    ('2027-11-01', 'feriado', 'Día de Todos los Santos'),
    ('2027-12-08', 'feriado', 'Inmaculada Concepción'),
    ('2027-12-09', 'feriado', 'Batalla de Ayacucho'),
    ('2027-12-25', 'feriado', 'Navidad'),
    # Fechas festivas de alto consumo (Restaurantes Perú) 2026 (10)
    ('2026-02-07', 'rush', 'Día del Pisco Sour'),
    ('2026-02-14', 'rush', 'San Valentín'),
    ('2026-05-10', 'rush', 'Día de la Madre'),
    ('2026-06-21', 'rush', 'Día del Padre'),
    ('2026-06-28', 'rush', 'Día Nacional del Cebiche'),
    ('2026-07-19', 'rush', 'Día del Pollo a la Brasa'),
    ('2026-08-16', 'rush', 'Día del Niño'),
    ('2026-10-31', 'rush', 'Halloween y Día de la Canción Criolla'),
    ('2026-12-24', 'rush', 'Nochebuena'),
    ('2026-12-31', 'rush', 'Año Nuevo / Fin de año'),
    # Fechas festivas de alto consumo (Restaurantes Perú) 2027 (10)
    ('2027-02-06', 'rush', 'Día del Pisco Sour'),
    ('2027-02-14', 'rush', 'San Valentín'),
    ('2027-05-09', 'rush', 'Día de la Madre'),
    ('2027-06-20', 'rush', 'Día del Padre'),
    ('2027-06-28', 'rush', 'Día Nacional del Cebiche'),
    ('2027-07-18', 'rush', 'Día del Pollo a la Brasa'),
    ('2027-08-15', 'rush', 'Día del Niño'),
    ('2027-10-31', 'rush', 'Halloween y Día de la Canción Criolla'),
    ('2027-12-24', 'rush', 'Nochebuena'),
    ('2027-12-31', 'rush', 'Año Nuevo / Fin de año'),
)


def seed_peru_special_dates(data, force=False):
    """Precarga feriados y fechas comerciales de Perú 2026-2027 (globales) sin sobrescribir ediciones."""
    config = data.setdefault('configuracion', {})
    if not isinstance(config, dict):
        config = {}
        data['configuracion'] = config
    if config.get('fechasEspecialesPeruSeeded') and not force:
        return False
    lista = list(data.get('fechasEspeciales') or [])
    existing_keys = {
        (item.get('fecha'), None if item.get('sedeId') in (None, '', 'all') else str(item.get('sedeId')))
        for item in lista
        if isinstance(item, dict)
    }
    changed = False
    for index, (fecha, tipo, nombre) in enumerate(PERU_SPECIAL_DATES_2026_2027, start=1):
        if (fecha, None) in existing_keys:
            continue
        lista.append({
            'id': 880000 + index,
            'fecha': fecha,
            'tipo': tipo,
            'nombre': nombre,
            'sedeId': None,
            'origen': 'peru_oficial' if tipo == 'feriado' else 'peru_comercial',
        })
        existing_keys.add((fecha, None))
        changed = True
    data['fechasEspeciales'] = lista
    config['fechasEspecialesPeruSeeded'] = True
    return True


def get_special_dates(user):
    row = db.session.get(AgendaPersistencia, 1)
    original = row.datos_json if row else None
    data = normalize_agenda_collections(json.loads(original) if original else {})
    changed = seed_peru_special_dates(data)
    if changed:
        data['_revision'] = uuid.uuid4().hex
        encoded = json.dumps(data, ensure_ascii=False)
        if row:
            row.datos_json = encoded
            row.actualizado_por = user.id_usuario
        else:
            db.session.add(AgendaPersistencia(id_agenda=1, datos_json=encoded, actualizado_por=user.id_usuario))
        db.session.commit()
    lista = data.get('fechasEspeciales', [])
    if user.rol_nombre not in {'admin_general', 'rrhh'}:
        lista = [f for f in lista if f.get('sedeId') in (None, '', 'all') or str(f.get('sedeId')) == str(user.id_sede)]
    return jsonify(
        ok=True,
        fechasEspeciales=lista,
        revision=data.get('_revision', '0'),
        canManage=user.rol_nombre in {'admin_general', 'rrhh'},
    )


def save_special_dates_batch(payload, user):
    if user.rol_nombre not in {'admin_general', 'rrhh'}:
        return jsonify(error='forbidden', message='Solo Administrador General o RR. HH. pueden configurar fechas especiales.'), 403
    if not isinstance(payload, dict):
        return jsonify(error='invalid_payload', message='Solicitud inválida.'), 400
    fechas = payload.get('fechas')
    if not isinstance(fechas, list) or not fechas:
        return jsonify(error='invalid_dates', message='Selecciona al menos una fecha en el calendario.'), 400
    tipo = str(payload.get('tipo') or '').strip().lower()
    if tipo not in {'feriado', 'rush', 'domingo', 'eliminar'}:
        return jsonify(error='invalid_type', message='Tipo de fecha especial inválido.'), 400
    nombre = str(payload.get('nombre') or '').strip()[:120]
    raw_sede = payload.get('sedeId')
    if raw_sede in (None, '', 'all', 'todas'):
        sede_id = None
    else:
        try:
            sede_id = int(raw_sede)
        except (TypeError, ValueError):
            return jsonify(error='invalid_site', message='Sede inválida.'), 400

    normalized_dates = []
    for f in fechas:
        ds = str(f or '').strip()
        try:
            date.fromisoformat(ds)
        except ValueError:
            return jsonify(error='invalid_date', message=f'Fecha inválida: {ds}'), 400
        if ds not in normalized_dates:
            normalized_dates.append(ds)

    row = db.session.get(AgendaPersistencia, 1)
    original = row.datos_json if row else None
    data = normalize_agenda_collections(json.loads(original) if original else {})
    seed_peru_special_dates(data)
    if payload.get('revision') and payload.get('revision') != data.get('_revision', '0'):
        return jsonify(error='conflict', message='La agenda cambió en otra sesión. Recarga antes de guardar.'), 409

    if sede_id is not None:
        valid_sites = {str(s.get('id')) for s in data.get('sedes', [])}
        if str(sede_id) not in valid_sites:
            from database import Sede
            if not db.session.get(Sede, sede_id):
                return jsonify(error='invalid_site', message='La sede seleccionada no existe.'), 400

    before = copy.deepcopy(data.get('fechasEspeciales', []))
    target_set = set(normalized_dates)
    lista = [
        item for item in data.get('fechasEspeciales', [])
        if not (
            item.get('fecha') in target_set
            and (
                (sede_id is None and item.get('sedeId') in (None, '', 'all'))
                or (sede_id is not None and str(item.get('sedeId')) == str(sede_id))
            )
        )
    ]

    if tipo != 'eliminar':
        default_labels = {
            'feriado': 'Feriado nacional',
            'rush': 'Alta demanda / Rush',
            'domingo': 'Domingo especial',
        }
        used_ids = {int(item['id']) for item in lista if isinstance(item.get('id'), int)}
        for ds in normalized_dates:
            new_id = uuid.uuid4().int % (2**52) + 1
            while new_id in used_ids:
                new_id = uuid.uuid4().int % (2**52) + 1
            used_ids.add(new_id)
            lista.append({
                'id': new_id,
                'fecha': ds,
                'tipo': tipo,
                'nombre': nombre or default_labels[tipo],
                'sedeId': sede_id,
                'origen': 'manual',
            })

    lista.sort(key=lambda x: (x.get('fecha', ''), '' if x.get('sedeId') is None else str(x.get('sedeId'))))
    data['fechasEspeciales'] = lista
    data['_revision'] = uuid.uuid4().hex
    encoded = json.dumps(data, ensure_ascii=False)
    try:
        if row:
            with db.session.no_autoflush:
                changed = db.session.execute(update(AgendaPersistencia).where(
                    AgendaPersistencia.id_agenda == 1, AgendaPersistencia.datos_json == original
                ).values(datos_json=encoded, actualizado_por=user.id_usuario))
            if changed.rowcount != 1:
                db.session.rollback()
                return jsonify(error='conflict', message='La agenda cambió. Recarga antes de guardar.'), 409
        else:
            db.session.add(AgendaPersistencia(id_agenda=1, datos_json=encoded, actualizado_por=user.id_usuario))
        db.session.add(AgendaAuditoria(
            id_usuario=user.id_usuario,
            accion='fechas_especiales_lote',
            entidad='agenda',
            detalle_json=json.dumps({
                'sedeId': sede_id,
                'tipo': tipo,
                'nombre': nombre,
                'fechas': normalized_dates,
                'antes_count': len(before),
                'despues_count': len(lista),
            }, ensure_ascii=False),
        ))
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        return jsonify(error='conflict', message='Conflicto al guardar fechas especiales.'), 409
    return jsonify(ok=True, fechasEspeciales=lista, revision=data['_revision'], aplicadas=len(normalized_dates))


def construir_turnos_catalogo(persistidos):
    """Combina los turnos canónicos SQL con los turnos personalizados persistidos en JSON."""
    from user_management import canonical_shifts
    persistidos = persistidos if isinstance(persistidos, dict) else {}
    config_turnos = {
        str(item.get('id_global', item.get('id'))): item
        for item in persistidos.get('turnos', [])
        if isinstance(item, dict)
    }
    for number, key in (('1', 'MANANA'), ('2', 'NOCHE')):
        if key not in config_turnos and number in config_turnos:
            config_turnos[key] = config_turnos[number]

    def turno_id(turno):
        if turno.id_turno == 'MANANA':
            return 1
        if turno.id_turno == 'NOCHE':
            return 2
        return 1000 + sum((index + 1) * ord(char) for index, char in enumerate(turno.id_turno)) % 8000

    turnos = []
    for turno in canonical_shifts():
        if turno.id_turno == 'NA':
            continue
        base = dict(config_turnos.get(turno.id_turno, {}))
        entry = {
            **base,
            'id': turno_id(turno),
            'id_global': turno.id_turno,
            'nombre': base.get('nombre', turno.nombre_turno),
            'horaInicio': base.get('horaInicio', '12:00' if turno.id_turno == 'MANANA' else '18:30'),
            'horaFin': base.get('horaFin', '17:30' if turno.id_turno == 'MANANA' else '00:30'),
            'toleranciaMinutos': base.get('toleranciaMinutos', 10),
            'estado': base.get('estado', 'activo'),
        }
        entry['bloque'] = normalizar_bloque_turno(entry.get('bloque')) or (
            'Noche' if turno.id_turno == 'NOCHE' else 'Día'
        )
        entry['personalizado'] = False
        turnos.append(entry)

    ids = {str(item['id']) for item in turnos}
    for item in persistidos.get('turnos', []):
        if not isinstance(item, dict) or 'id' not in item:
            continue
        if str(item.get('id')) in ids:
            continue
        entry = {'toleranciaMinutos': 10, **item}
        entry['bloque'] = bloque_turno(entry)
        gid = str(entry.get('id_global') or '').upper()
        entry['personalizado'] = False if gid in {'MANANA', 'NOCHE'} else bool(entry.get('personalizado', True))
        turnos.append(entry)
        ids.add(str(entry['id']))
    return turnos


def listar_turnos(user):
    row = db.session.get(AgendaPersistencia, 1)
    data = normalize_agenda_collections(json.loads(row.datos_json) if row and row.datos_json else {})
    return jsonify(
        ok=True,
        turnos=construir_turnos_catalogo(data),
        revision=data.get('_revision', '0'),
        canManage=user.rol_nombre in TURNO_MANAGER_ROLES,
    )


def _validar_payload_turno(payload):
    nombre = str(payload.get('nombre') or '').strip()
    if not nombre:
        raise ValueError('El nombre del turno es obligatorio')
    if len(nombre) > 80:
        raise ValueError('El nombre del turno no puede superar 80 caracteres')
    hora_inicio = str(payload.get('horaInicio') or '').strip()
    hora_fin = str(payload.get('horaFin') or '').strip()
    for value in (hora_inicio, hora_fin):
        if not re.fullmatch(r'(?:[01]\d|2[0-3]):[0-5]\d', value):
            raise ValueError('Ingresa horas válidas (HH:MM)')
    if hora_inicio == hora_fin:
        raise ValueError('La hora de salida debe ser distinta a la hora de entrada')
    bloque = normalizar_bloque_turno(payload.get('bloque'))
    if not bloque:
        raise ValueError('Selecciona el filtro del turno: Día o Noche')
    raw_tol = payload.get('toleranciaMinutos', 10)
    try:
        tolerancia = int(raw_tol if raw_tol not in (None, '') else 10)
    except (TypeError, ValueError):
        raise ValueError('Tolerancia inválida')
    tolerancia = max(0, min(180, tolerancia))
    estado = str(payload.get('estado') or 'activo').strip().lower()
    if estado not in {'activo', 'inactivo'}:
        estado = 'activo'
    return nombre, hora_inicio, hora_fin, bloque, tolerancia, estado


def _persistir_turnos_agenda(data, row, original, user, accion, detalle):
    data['_revision'] = uuid.uuid4().hex
    encoded = json.dumps(data, ensure_ascii=False)
    try:
        if row:
            with db.session.no_autoflush:
                changed = db.session.execute(update(AgendaPersistencia).where(
                    AgendaPersistencia.id_agenda == 1, AgendaPersistencia.datos_json == original
                ).values(datos_json=encoded, actualizado_por=user.id_usuario))
            if changed.rowcount != 1:
                db.session.rollback()
                return None
        else:
            db.session.add(AgendaPersistencia(id_agenda=1, datos_json=encoded, actualizado_por=user.id_usuario))
        db.session.add(AgendaAuditoria(
            id_usuario=user.id_usuario,
            accion=accion,
            entidad='turno',
            detalle_json=json.dumps(detalle, ensure_ascii=False),
        ))
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        return None
    return data['_revision']


def _respuesta_turno(data, turno_id, revision, status=200):
    turnos = construir_turnos_catalogo(data)
    item = next((t for t in turnos if str(t.get('id')) == str(turno_id)), None)
    return jsonify(ok=True, item=item, turnos=turnos, revision=revision, canManage=True), status


def guardar_turno_horario(payload, user, turno_id=None):
    if user.rol_nombre not in TURNO_MANAGER_ROLES:
        return jsonify(error='forbidden', message='Solo Administrador General o RR. HH. pueden configurar turnos y horarios.'), 403
    if not isinstance(payload, dict):
        return jsonify(error='invalid_payload', message='Solicitud inválida.'), 400
    try:
        nombre, hora_inicio, hora_fin, bloque, tolerancia, estado = _validar_payload_turno(payload)
    except ValueError as exc:
        return jsonify(error='invalid_shift', message=str(exc)), 400

    row = db.session.get(AgendaPersistencia, 1)
    original = row.datos_json if row else None
    data = normalize_agenda_collections(json.loads(original) if original else {})
    if payload.get('revision') and str(payload.get('revision')) != str(data.get('_revision', '0')):
        return jsonify(error='conflict', message='La agenda cambió. Recarga antes de guardar.'), 409

    turnos_actuales = construir_turnos_catalogo(data)
    es_creacion = turno_id is None
    if not es_creacion:
        try:
            turno_id = int(turno_id)
        except (TypeError, ValueError):
            return jsonify(error='not_found', message='Turno no encontrado.'), 404
    existente_catalogo = None
    if not es_creacion:
        existente_catalogo = next((t for t in turnos_actuales if str(t.get('id')) == str(turno_id)), None)
        if not existente_catalogo:
            return jsonify(error='not_found', message='Turno no encontrado.'), 404

    lista = [dict(item) for item in data.get('turnos', []) if isinstance(item, dict)]
    indice = next((i for i, item in enumerate(lista) if str(item.get('id')) == str(turno_id)), None)
    persistido = lista[indice] if indice is not None else None
    gid_catalogo = str((existente_catalogo or {}).get('id_global') or '').upper()
    es_canonico = (not es_creacion) and (
        str(turno_id) in {'1', '2'} or gid_catalogo in {'MANANA', 'NOCHE'} or (
            persistido and str(persistido.get('id_global') or '').upper() in {'MANANA', 'NOCHE'}
        )
    )

    if es_creacion:
        usados = {1, 2}
        usados.update(
            item.get('id') for item in lista
            if isinstance(item.get('id'), int) and not isinstance(item.get('id'), bool)
        )
        nuevo_id = uuid.uuid4().int % (2**52) + 1
        while nuevo_id in usados:
            nuevo_id = uuid.uuid4().int % (2**52) + 1
        turno_id = nuevo_id

    base = dict(persistido) if persistido else {}
    if not base and existente_catalogo:
        base = {k: v for k, v in existente_catalogo.items() if k != 'id'}
    item = {
        **base,
        'id': turno_id,
        'nombre': nombre,
        'horaInicio': hora_inicio,
        'horaFin': hora_fin,
        'bloque': bloque,
        'toleranciaMinutos': tolerancia,
        'estado': estado,
        'personalizado': False if es_canonico else True,
    }
    if es_canonico:
        item['id_global'] = gid_catalogo or ('MANANA' if str(turno_id) == '1' else 'NOCHE')
    elif str(base.get('id_global') or '').upper() in {'MANANA', 'NOCHE'}:
        item['id_global'] = str(base.get('id_global')).upper()

    if indice is None:
        lista.append(item)
    else:
        lista[indice] = item
    data['turnos'] = lista
    revision = _persistir_turnos_agenda(
        data, row, original, user,
        'crear' if es_creacion else 'actualizar',
        {'turno': item, 'creacion': es_creacion},
    )
    if revision is None:
        return jsonify(error='conflict', message='La agenda cambió. Recarga antes de guardar.'), 409
    return _respuesta_turno(data, turno_id, revision, 201 if es_creacion else 200)


def cambiar_estado_turno(turno_id, payload, user):
    if user.rol_nombre not in TURNO_MANAGER_ROLES:
        return jsonify(error='forbidden', message='Solo Administrador General o RR. HH. pueden configurar turnos y horarios.'), 403
    payload = payload if isinstance(payload, dict) else {}
    row = db.session.get(AgendaPersistencia, 1)
    original = row.datos_json if row else None
    data = normalize_agenda_collections(json.loads(original) if original else {})
    if payload.get('revision') and str(payload.get('revision')) != str(data.get('_revision', '0')):
        return jsonify(error='conflict', message='La agenda cambió. Recarga antes de guardar.'), 409
    try:
        turno_id = int(turno_id)
    except (TypeError, ValueError):
        return jsonify(error='not_found', message='Turno no encontrado.'), 404
    activo = payload.get('activo')
    if isinstance(activo, bool):
        nuevo_estado = 'activo' if activo else 'inactivo'
    else:
        nuevo_estado = 'inactivo' if str(payload.get('estado') or 'inactivo').strip().lower() == 'inactivo' else 'activo'

    lista = [dict(item) for item in data.get('turnos', []) if isinstance(item, dict)]
    indice = next((i for i, item in enumerate(lista) if str(item.get('id')) == str(turno_id)), None)
    if indice is None:
        catalogo = construir_turnos_catalogo(data)
        existente = next((t for t in catalogo if str(t.get('id')) == str(turno_id)), None)
        if not existente:
            return jsonify(error='not_found', message='Turno no encontrado.'), 404
        item = {k: v for k, v in existente.items() if k != 'id'}
        item['id'] = turno_id
        if str(item.get('id_global') or '').upper() in {'MANANA', 'NOCHE'}:
            item['personalizado'] = False
        lista.append(item)
        indice = len(lista) - 1
    else:
        item = lista[indice]
    item['estado'] = nuevo_estado
    if 'bloque' not in item or not normalizar_bloque_turno(item.get('bloque')):
        item['bloque'] = bloque_turno(item)
    lista[indice] = item
    data['turnos'] = lista
    revision = _persistir_turnos_agenda(
        data, row, original, user, 'estado',
        {'id': turno_id, 'nombre': item.get('nombre'), 'estado': nuevo_estado},
    )
    if revision is None:
        return jsonify(error='conflict', message='La agenda cambió. Recarga antes de guardar.'), 409
    return _respuesta_turno(data, turno_id, revision, 200)


def validate_planning_configuration(data):
    sites = {str(s['id']) for s in data.get('sedes', [])}
    subareas = {str(s['id']): s for s in data.get('subareas', [])}
    for assignment in data.get('asignacionesCatalogo', []):
        configs = assignment.get('puestos', [])
        if not isinstance(configs, list):
            raise ValueError('Configuración de puestos inválida')
        seen = set()
        for config in configs:
            key = str(config.get('subareaId'))
            if key in seen or key not in subareas or key not in {str(x) for x in assignment.get('subareaIds', [])}:
                raise ValueError('Puesto duplicado o no habilitado')
            if str(subareas[key].get('areaId')) not in {str(x) for x in assignment.get('areaIds', [])}:
                raise ValueError('El área del puesto debe estar habilitada')
            seen.add(key)
            for field in ('prioridad', 'minimoNormal', 'minimoRush'):
                value = config.get(field)
                if type(value) is not int or value < (1 if field == 'prioridad' else 0) or value > 9999:
                    raise ValueError('Prioridad y dotaciones deben ser enteros válidos')
            if config['minimoRush'] < config['minimoNormal']:
                raise ValueError('La dotación Rush no puede ser menor a la normal')
    for special in data.get('fechasEspeciales', []):
        date.fromisoformat(special['fecha'])
        sede_val = special.get('sedeId')
        if special.get('tipo') not in {'feriado', 'domingo', 'rush'} or (sede_val not in (None, '', 'all') and str(sede_val) not in sites):
            raise ValueError('Fecha especial o sede inválida')
    workers = {str(w['id']) for w in data.get('trabajadores', [])}
    shifts = {str(t['id']) for t in data.get('turnos', [])}
    seen = set()
    for plan in data.get('planificacionDias', []):
        day = date.fromisoformat(plan['fecha'])
        key = (str(plan.get('trabajadorId')), day)
        if key in seen or key[0] not in workers or plan.get('estado') not in PLANNED_STATES:
            raise ValueError('Día planificado inválido o duplicado; Falta solo pertenece a Asistencia')
        seen.add(key)
        if str(plan.get('sedeId')) not in sites or str(plan.get('turnoId')) not in shifts:
            raise ValueError('Sede o turno del día inválido')
        if plan['estado'] == 'apoyo' and (str(plan.get('sedeDestinoId')) not in sites or str(plan.get('sedeDestinoId')) == str(plan.get('sedeId'))):
            raise ValueError('La sede destino del apoyo debe ser distinta a la sede actual del trabajador.')
        if plan['estado'] == 'doblete' and (str(plan.get('segundoTurnoId')) not in shifts or str(plan.get('segundoTurnoId')) == str(plan['turnoId'])):
            raise ValueError('Selecciona un segundo turno distinto')


def attendance_outcomes(data, start, end):
    """Proyección de lectura: nunca escribe ni reemplaza marcas originales."""
    from database import FichaTrabajador, MarcacionAsistencia, CorreccionMarcacion, IncidenciaLaboral, HorarioPlanificado
    result = {}
    workers = data.get('trabajadores', [])
    for record in data.get('asistencias', []):
        day = record.get('fecha', '')
        if start <= day <= end:
            late = int(record.get('tardanza') or 0)
            entry_t = record.get('horaEntrada')
            exit_t = record.get('horaSalida')
            worked = int(record.get('horasTrabajadas') or 0)
            if record.get('estado') == 'falta':
                state = 'falta'
            elif record.get('estado') == 'descanso':
                state = 'descanso'
            elif entry_t and not exit_t or (exit_t and not entry_t):
                state = 'incompleto'
            elif late > 0:
                state = 'tardanza'
            elif entry_t and exit_t:
                state = 'asistio'
            else:
                state = 'incompleto'
            result[(str(record.get('trabajadorId')), day)] = {
                'horaEntrada': entry_t, 'horaSalida': exit_t,
                'estado': state,
                'tardanza': late,
                'minutosTrabajados': worked,
                'fuente': 'asistencia',
                'sedeId': record.get('sedeId'),
            }
    by_ficha = {}
    for ficha in FichaTrabajador.query.all():
        worker = next((w for w in workers if (ficha.id_usuario and w.get('usuarioId') == ficha.id_usuario)
                       or (ficha.dni and w.get('dni') == ficha.dni) or w.get('fichaId') == ficha.id_ficha), None)
        if worker:
            by_ficha[ficha.id_ficha] = worker
    marks = MarcacionAsistencia.query.filter(MarcacionAsistencia.fecha >= date.fromisoformat(start), MarcacionAsistencia.fecha <= date.fromisoformat(end)).all()
    grouped = {}
    for mark in marks:
        worker = by_ficha.get(mark.id_ficha)
        if not worker:
            continue
        key = (str(worker['id']), mark.fecha.isoformat())
        effective = mark.marca_timestamp
        correction = CorreccionMarcacion.query.filter_by(id_marcacion=mark.id_marcacion).order_by(CorreccionMarcacion.version.desc()).first()
        kind = mark.tipo
        if correction:
            value = json.loads(correction.valor_nuevo_json)
            if value.get('marca_timestamp'):
                effective = datetime.fromisoformat(value['marca_timestamp'])
            kind = value.get('tipo', kind)
        grouped.setdefault(key, []).append((mark, effective, kind, worker))
    for key, rows in grouped.items():
        entries = [r for r in rows if r[2] == 'entrada']
        exits = [r for r in rows if r[2] == 'salida']
        late = 0
        worked_minutes = 0
        if entries:
            mark, stamp, _, worker = min(entries, key=lambda r: r[1])
            planned = HorarioPlanificado.query.filter_by(id_ficha=mark.id_ficha, fecha=mark.fecha).first()
            shift = next((t for t in data.get('turnos', []) if str(t['id']) == str(worker.get('turnoId'))), {})
            expected = planned.hora_entrada if planned else shift.get('horaInicio')
            if expected:
                scheduled = datetime.combine(mark.fecha, datetime.strptime(expected, '%H:%M').time())
                late = max(0, int((stamp.replace(tzinfo=None) - scheduled).total_seconds() / 60))
            if exits:
                _, exit_stamp, _, _ = max(exits, key=lambda r: r[1])
                span = int((exit_stamp.replace(tzinfo=None) - stamp.replace(tzinfo=None)).total_seconds() / 60)
                if span < 0:
                    span += 1440
                ref_outs = [r for r in rows if r[2] == 'refrigerio_salida']
                ref_ins = [r for r in rows if r[2] == 'refrigerio_retorno']
                if ref_outs and ref_ins:
                    ref_span = int((ref_ins[0][1].replace(tzinfo=None) - ref_outs[0][1].replace(tzinfo=None)).total_seconds() / 60)
                    if ref_span > 0:
                        span -= ref_span
                worked_minutes = max(0, span)
        if not entries or not exits:
            state = 'incompleto'
        elif late > 0:
            state = 'tardanza'
        else:
            state = 'asistio'
        result[key] = {
            'horaEntrada': min(entries, key=lambda r: r[1])[1].strftime('%H:%M') if entries else None,
            'horaSalida': max(exits, key=lambda r: r[1])[1].strftime('%H:%M') if exits else None,
            'estado': state,
            'tardanza': late,
            'minutosTrabajados': worked_minutes,
            'fuente': 'marcacion',
            'sedeId': rows[0][0].id_sede_destino or rows[0][0].id_sede,
        }
    for incident in IncidenciaLaboral.query.filter(IncidenciaLaboral.fecha >= date.fromisoformat(start), IncidenciaLaboral.fecha <= date.fromisoformat(end), IncidenciaLaboral.tipo == 'Falta', IncidenciaLaboral.estado.notin_(['rechazada', 'anulada'])).all():
        worker = by_ficha.get(incident.id_ficha)
        if worker:
            result[(str(worker['id']), incident.fecha.isoformat())] = {'estado': 'falta', 'tardanza': 0, 'minutosTrabajados': 0, 'fuente': 'incidencia', 'sedeId': incident.id_sede}
    return result


def validate_planning_changes(before, after, user, reason=''):
    changed = []
    for name in ('planificacionDias', 'excepciones', 'permisos', 'historial'):
        old = {str(r['id']): r for r in before.get(name, [])}
        new = {str(r['id']): r for r in after.get(name, [])}
        for key in old.keys() | new.keys():
            if old.get(key) == new.get(key):
                continue
            if name != 'historial' and str(new.get(key, {}).get('estado', new.get(key, {}).get('tipo', ''))).lower() == 'falta':
                raise ValueError('Falta solo se registra en Asistencia')
            changed.extend(r for r in (old.get(key), new.get(key)) if r)
    if not changed:
        return
    past = (agenda_today() - timedelta(days=1)).isoformat()
    outcomes = attendance_outcomes(before, '1900-01-01', past)
    for record in changed:
        start = record.get('fechaInicio') or record.get('fecha') or record.get('fecha_modificada')
        end = record.get('fechaFin') or start
        if not start:
            continue
        locked = any(worker == str(record.get('trabajadorId')) and start <= day <= end for worker, day in outcomes)
        if locked:
            if user.rol_nombre != 'admin_general':
                raise PermissionError('Día cumplido con asistencia: solo Admin General puede editar la planificación')
            if not isinstance(reason, str) or not reason.strip():
                raise ValueError('Motivo obligatorio para desbloquear un día cumplido')


def agenda_context(start, end, user):
    from database import FeriadoLaboral
    start_date, end_date = date.fromisoformat(start), date.fromisoformat(end)
    if end_date < start_date or (end_date - start_date).days > 62:
        raise ValueError('Rango de agenda inválido (máximo 63 días)')
    row = db.session.get(AgendaPersistencia, 1)
    data = normalize_agenda_collections(json.loads(row.datos_json) if row else {})
    visible = scoped(data, user)
    ids = {str(w['id']) for w in visible.get('trabajadores', [])}
    outcomes = [{'trabajadorId': worker, 'fecha': day, **result} for (worker, day), result in attendance_outcomes(data, start, end).items() if worker in ids and (user.rol_nombre == 'admin_general' or result.get('sedeId') in (None, user.id_sede))]
    holidays = FeriadoLaboral.query.filter(FeriadoLaboral.activo.is_(True), FeriadoLaboral.fecha >= start_date, FeriadoLaboral.fecha <= end_date).all()
    return jsonify(hoy=agenda_today().isoformat(), asistencia=outcomes, feriados=[{'fecha': h.fecha.isoformat(), 'nombre': h.nombre, 'sedeId': h.id_sede, 'areaId': h.id_area} for h in holidays if user.rol_nombre == 'admin_general' or h.id_sede in (None, user.id_sede)])


def _is_night_shift(shift):
    if not isinstance(shift, dict):
        return False
    return bloque_turno(shift) == 'Noche'


def _opposite_shift(data, base_shift_id):
    all_shifts = [t for t in data.get('turnos', []) if isinstance(t, dict)]
    active = [t for t in all_shifts if t.get('estado', 'activo') != 'inactivo']
    base = next((t for t in active if str(t.get('id')) == str(base_shift_id)), None)
    if base is None:
        base = next((t for t in all_shifts if str(t.get('id')) == str(base_shift_id)), None)
    if base is None:
        return None
    target_night = not _is_night_shift(base)
    others = [t for t in active if str(t.get('id')) != str(base.get('id'))]
    canonical_key = 'NOCHE' if target_night else 'MANANA'
    candidate = next(
        (
            t for t in others
            if str(t.get('id_global') or '').upper() == canonical_key
            and _is_night_shift(t) == target_night
        ),
        None,
    )
    if candidate is None:
        candidate = next((t for t in others if _is_night_shift(t) == target_night), None)
    if candidate is None:
        candidate = others[0] if others else None
    return candidate


def save_planning_day(payload, user):
    if not isinstance(payload, dict):
        return jsonify(error='invalid_payload'), 400
    row = db.session.get(AgendaPersistencia, 1)
    data = normalize_agenda_collections(json.loads(row.datos_json) if row else {})
    plan = payload.get('dia')
    if not isinstance(plan, dict):
        return jsonify(error='invalid_payload'), 400
    worker = next((w for w in data['trabajadores'] if str(w['id']) == str(plan.get('trabajadorId'))), None)
    if not worker or (user.rol_nombre != 'admin_general' and not own(worker, user)):
        return jsonify(error='forbidden_scope'), 403
    estado = str(plan.get('estado') or '').strip()
    if estado not in PLANNED_STATES:
        return jsonify(error='invalid_planning_state', message='Estado planificado inválido; Falta solo pertenece a Asistencia'), 400
    fecha_base = str(plan.get('fecha') or plan.get('fechaInicio') or '').strip()
    try:
        date.fromisoformat(fecha_base)
    except ValueError:
        return jsonify(error='invalid_date', message='Selecciona una fecha válida'), 400

    turno_id = plan.get('turnoId') or worker.get('turnoId')
    try:
        turno_id = int(turno_id) if turno_id is not None and str(turno_id).isdigit() else turno_id
    except (TypeError, ValueError):
        pass
    segundo_turno_id = plan.get('segundoTurnoId') or None
    sede_destino_id = plan.get('sedeDestinoId') or None
    motivo = str(plan.get('motivo') or '').strip()
    estado_aprobacion = str(plan.get('estadoAprobacion') or '').strip().lower()
    if estado_aprobacion not in {'en_proceso', 'visto', 'aprobado', 'rechazado'}:
        estado_aprobacion = 'en_proceso'

    if estado == 'doblete':
        base_turno = worker.get('turnoId') or turno_id
        if base_turno is not None and str(base_turno).isdigit():
            base_turno = int(base_turno)
        opposite = _opposite_shift(data, base_turno)
        if not opposite:
            return jsonify(error='invalid_double_shift', message='No hay un segundo turno activo (Día/Noche) disponible para asignar Dobleteo'), 400
        turno_id = base_turno
        segundo_turno_id = int(opposite['id']) if str(opposite['id']).isdigit() else opposite['id']
        sede_destino_id = None
    elif estado == 'apoyo':
        if not sede_destino_id:
            return jsonify(error='invalid_support', message='Selecciona la sede destino del apoyo'), 400
        try:
            sede_destino_id = int(sede_destino_id)
        except (TypeError, ValueError):
            return jsonify(error='invalid_support', message='Sede destino inválida'), 400
        if str(sede_destino_id) == str(worker.get('sedeId')):
            return jsonify(error='same_site_support', message='La sede destino del apoyo debe ser distinta a la sede actual del trabajador.'), 400
        if not motivo:
            return jsonify(error='reason_required', message='Indica el motivo del apoyo'), 400
        segundo_turno_id = None
    elif estado == 'permiso':
        if not motivo:
            return jsonify(error='reason_required', message='Indica el motivo del permiso'), 400
        segundo_turno_id = None
        sede_destino_id = None
    elif estado == 'vacaciones':
        segundo_turno_id = None
        sede_destino_id = None
    else:
        segundo_turno_id = None
        sede_destino_id = None
        estado_aprobacion = ''

    # Rango de fechas para Vacaciones (1 o varios días consecutivos)
    fechas_objetivo = [fecha_base]
    fecha_inicio = fecha_base
    fecha_fin = fecha_base
    if estado == 'vacaciones':
        fecha_inicio = str(plan.get('fechaInicio') or fecha_base).strip()
        fecha_fin = str(plan.get('fechaFin') or fecha_inicio).strip()
        try:
            d_ini = date.fromisoformat(fecha_inicio)
            d_fin = date.fromisoformat(fecha_fin)
        except ValueError:
            return jsonify(error='invalid_dates', message='Ingresa un rango válido de vacaciones'), 400
        if d_fin < d_ini:
            return jsonify(error='inverted_dates', message='La fecha fin no puede ser menor a la fecha inicio'), 400
        if (d_fin - d_ini).days > 60:
            return jsonify(error='range_too_large', message='El rango de vacaciones no puede exceder 60 días'), 400
        fechas_objetivo = [
            (d_ini + timedelta(days=offset)).isoformat()
            for offset in range((d_fin - d_ini).days + 1)
        ]

    plans = list(scoped(data, user)['planificacionDias'])
    for day_str in fechas_objetivo:
        old = next((p for p in plans if str(p.get('trabajadorId')) == str(worker['id']) and p.get('fecha') == day_str), None)
        clean = {
            'id': old['id'] if old else uuid.uuid4().int % (2**52) + 1,
            'trabajadorId': worker['id'],
            'sedeId': worker['sedeId'],
            'fecha': day_str,
            'estado': estado,
            'turnoId': turno_id,
            'segundoTurnoId': segundo_turno_id,
            'sedeDestinoId': sede_destino_id,
            'motivo': motivo,
            'solicitadoPor': user.id_usuario,
        }
        if estado in {'permiso', 'vacaciones', 'apoyo', 'descanso'}:
            clean['estadoAprobacion'] = 'en_proceso'
        if estado == 'vacaciones':
            clean['fechaInicio'] = fecha_inicio
            clean['fechaFin'] = fecha_fin
        plans = [p for p in plans if not old or p['id'] != old['id']] + [clean]
    return guardar_agenda({'revision': payload.get('revision'), 'patch': {'planificacionDias': plans}, 'motivoDesbloqueo': payload.get('motivoDesbloqueo', '')}, user)


def guard_sql_planning(payload, user):
    """Protege también el editor de programaciones SQL heredado."""
    from database import AsignacionHorario, MarcacionAsistencia, IncidenciaLaboral
    rows = payload.get('asignaciones', [])
    if not isinstance(rows, list) or any(not isinstance(r, dict) for r in rows):
        return jsonify(error='invalid_payload'), 400
    if any(str(r.get('estado', '')).lower() == 'falta' for r in rows):
        return jsonify(error='invalid_planning_state', message='Falta solo pertenece a Asistencia'), 400
    previous = AsignacionHorario.query.filter_by(id_programacion=payload.get('id_programacion')).all() if payload.get('id_programacion') else []
    touched = {(str(r.get('id_ficha')), str(r.get('fecha'))) for r in rows}
    touched.update((str(r.id_ficha), r.fecha.isoformat()) for r in previous)
    for ficha, day in touched:
        if not ficha.isdigit() or day >= agenda_today().isoformat():
            continue
        try:
            day_date = date.fromisoformat(day)
        except ValueError:
            continue
        real = MarcacionAsistencia.query.filter_by(id_ficha=int(ficha), fecha=day_date).first() or IncidenciaLaboral.query.filter_by(id_ficha=int(ficha), fecha=day_date, tipo='Falta').first()
        if real:
            if user.rol_nombre != 'admin_general':
                return jsonify(error='attendance_locked', message='Día cumplido con asistencia: solo Admin General puede editar'), 403
            reason = payload.get('motivoDesbloqueo')
            if not isinstance(reason, str) or not reason.strip():
                return jsonify(error='unlock_reason_required', message='Motivo obligatorio para desbloquear'), 400
            db.session.add(AgendaAuditoria(id_usuario=user.id_usuario, accion='desbloquear_planificacion', entidad='agenda', detalle_json=json.dumps({'id_ficha': ficha, 'fecha': day, 'motivo': reason})))


def normalize_agenda_collections(data):
    if not isinstance(data, dict):
        return {}
    normalized = copy.deepcopy(data)
    normalized['asignacionesCatalogo'] = (
        normalized.get('asignacionesCatalogo')
        if isinstance(normalized.get('asignacionesCatalogo'), list)
        else []
    )
    for name in ('areas', 'subareas', 'cargos', 'sedes', 'turnos',
                 'trabajadores', 'permisos', 'excepciones', 'asistencias', 'historial', 'planificacionDias', 'fechasEspeciales'):
        if not isinstance(normalized.get(name), list):
            normalized[name] = []
    return normalized


def own(worker, user):
    return str(worker.get('sedeId')) == str(user.id_sede)


def unified_request_items(user):
    """Construye la bandeja unificada (SQL + planificación + documentos) para el dashboard."""
    from personal_service import HR_ROLES, agenda_document
    from database import SolicitudLaboral, FichaTrabajador, Sede
    from solicitudes_service import solicitud_json
    _, data = agenda_document()
    cargos = {str(c.get('id')): c.get('nombre') for c in data.get('cargos', []) if c.get('nombre')}
    subareas = {str(a.get('id')): a.get('nombre') for a in data.get('subareas', []) if a.get('nombre')}
    workers_by_dni = {str(w.get('dni')): w for w in data.get('trabajadores', []) if w.get('dni')}
    role_labels = {'admin_general': 'Admin General', 'rrhh': 'RR. HH.', 'personal_rrhh': 'RR. HH.', 'recursos_humanos': 'RR. HH.', 'admin_sala': 'Admin Sala'}

    def worker_cargo(worker):
        if not worker:
            return ''
        names = [cargos.get(str(cid)) for cid in (worker.get('cargos') or []) if cargos.get(str(cid))]
        return ', '.join(names) or subareas.get(str(worker.get('subareaId')), '')

    def site_name(site_id):
        if site_id in (None, '', 'all'):
            return ''
        numeric = str(site_id).isdigit()
        site = db.session.get(Sede, int(site_id)) if numeric else None
        if site:
            return site.nombre_sede or ''
        return next((s.get('nombre', '') for s in data.get('sedes', []) if str(s.get('id')) == str(site_id)), '')

    def reviewer_role(user_id):
        if not user_id:
            return ''
        actor = db.session.get(Usuario, user_id)
        if not actor:
            return ''
        return role_labels.get(actor.rol_nombre, actor.rol_nombre or '')

    result = []
    for request in SolicitudLaboral.query.order_by(SolicitudLaboral.creado_en.desc()).all():
        if user.rol_nombre not in HR_ROLES and user.id_sede not in {request.id_sede_origen, request.id_sede_destino}:
            continue
        item = solicitud_json(request)
        ficha = db.session.get(FichaTrabajador, request.id_ficha_solicitante)
        site = db.session.get(Sede, request.id_sede_origen)
        agenda_worker = workers_by_dni.get(str(ficha.dni)) if ficha and ficha.dni else None
        cargo = worker_cargo(agenda_worker) or (subareas.get(str(ficha.id_subarea), '') if ficha else '')
        item.update(origen='sql', trabajador=' '.join(filter(None, [ficha.nombres, ficha.apellidos])) if ficha else 'Sin ficha',
                    sede=site.nombre_sede if site else '', sede_destino=site_name(request.id_sede_destino), cargo=cargo,
                    revisado_por=request.revisado_por, revisado_rol=reviewer_role(request.revisado_por),
                    revisado_en=request.revisado_en.isoformat() if request.revisado_en else '',
                    puede_resolver=user.rol_nombre in HR_ROLES)
        if request.tipo == 'traslado':
            from personal_service import transfer_payload
            timeline = transfer_payload(request, data)
            item.update(pasos=timeline['pasos'], resultado=timeline['resultado'],
                        motivo_resolucion=timeline['motivo_resolucion'], estado_label=timeline['estado'],
                        revisado_rol=timeline['revisado_rol'] or item['revisado_rol'])
        result.append(item)
    for plan in data.get('planificacionDias', []):
        if plan.get('estado') not in {'apoyo', 'vacaciones', 'descanso', 'permiso'} or not plan.get('estadoAprobacion'):
            continue
        worker = next((w for w in data.get('trabajadores', []) if str(w['id']) == str(plan.get('trabajadorId'))), {})
        if user.rol_nombre not in HR_ROLES and str(worker.get('sedeId')) != str(user.id_sede):
            continue
        site = db.session.get(Sede, worker.get('sedeId')) if worker.get('sedeId') else None
        result.append({'origen': 'plan', 'id_solicitud': plan['id'], 'tipo': plan['estado'],
            'trabajador': ' '.join(filter(None, [worker.get('nombre'), worker.get('apellido')])),
            'sede': site.nombre_sede if site else '', 'sede_destino': site_name(plan.get('sedeDestinoId')),
            'cargo': worker_cargo(worker), 'fecha_inicio': plan.get('fechaInicio') or plan['fecha'],
            'fecha_fin': plan.get('fechaFin') or plan['fecha'],
            'motivo': plan.get('motivo', ''), 'estado': {'aprobado': 'Aprobada', 'rechazado': 'Rechazada'}.get(plan.get('estadoAprobacion'), 'Enviada'),
            'revisado_por': plan.get('revisadoPor', ''), 'revisado_rol': reviewer_role(plan.get('revisadoPor')),
            'revisado_en': plan.get('revisadoEn', ''),
            'puede_resolver': user.rol_nombre in HR_ROLES})
    from documentos_service import listar_documentos_bandeja
    result.extend(listar_documentos_bandeja(user))
    return result, data.get('_revision', '0')


def unified_requests(user):
    from personal_service import HR_ROLES
    if user.rol_nombre not in HR_ROLES | {'admin_sala', 'admin_almacen'}:
        return jsonify(error='forbidden'), 403
    result, revision = unified_request_items(user)
    return jsonify(solicitudes=result, revision=revision)


DASHBOARD_ROLE_LABELS = {
    'admin_general': 'Admin General',
    'rrhh': 'RR. HH.',
    'personal_rrhh': 'RR. HH.',
    'recursos_humanos': 'RR. HH.',
    'admin_sala': 'Admin Sala',
    'admin_almacen': 'Admin Almacén',
}


def _dash_initials(name):
    parts = [p for p in re.split(r'[\s.]+', str(name or '').strip()) if p]
    if not parts:
        return '?'
    if len(parts) == 1:
        return parts[0][:2].upper()
    return (parts[0][0] + parts[-1][0]).upper()


def _dash_utc_iso(value):
    if not value:
        return ''
    if isinstance(value, datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc).isoformat().replace('+00:00', 'Z')
    return str(value)


def _dash_worker_name(worker):
    if not isinstance(worker, dict):
        return ''
    return ' '.join(filter(None, [worker.get('nombre'), worker.get('apellido')])).strip() or 'Sin nombre'


def _dash_user_display(actor):
    if not actor:
        return ''
    return (getattr(actor, 'nombre_completo', '') or getattr(actor, 'username', '') or '').strip()


def _dash_role_label(actor):
    role = getattr(actor, 'rol_nombre', '') or ''
    return DASHBOARD_ROLE_LABELS.get(role, role)


def _dash_number(value):
    try:
        number = float(value)
        return f'{number:g}'
    except (TypeError, ValueError):
        return str(value or '')


def dashboard_summary(user):
    """Resumen operativo del dashboard: asistencia de hoy, actividad reciente, pendientes y feriados."""
    from database import FeriadoLaboral, FichaTrabajador, AgendaAuditoria
    from personal_service import HR_ROLES, agenda_document

    role = getattr(user, 'rol_nombre', '') or ''
    is_global = role in HR_ROLES
    hoy_date = agenda_today()
    hoy = hoy_date.isoformat()
    now_lima = datetime.now(ZoneInfo('America/Lima'))
    _, data = agenda_document()
    data = normalize_agenda_collections(data or {})
    visible = scoped(data, user)
    visible_workers = visible.get('trabajadores', [])
    visible_ids = {str(w.get('id')) for w in visible_workers}
    all_workers = {str(w.get('id')): w for w in data.get('trabajadores', []) if isinstance(w, dict)}

    site_lookup = {str(s.get('id')): s.get('nombre', '') for s in data.get('sedes', []) if isinstance(s, dict)}
    try:
        from database import Sede
        for sede in Sede.query.all():
            site_lookup[str(sede.id_sede)] = sede.nombre_sede or site_lookup.get(str(sede.id_sede), '')
    except Exception:
        pass
    shift_lookup = {str(t.get('id')): t.get('nombre', '') for t in data.get('turnos', []) if isinstance(t, dict)}
    area_lookup = {str(a.get('id')): a.get('nombre', '') for a in data.get('areas', []) if isinstance(a, dict)}

    def site_name(value):
        if value in (None, '', 'all'):
            return ''
        return site_lookup.get(str(value), '')

    # Asistencia de hoy (misma proyección de lectura que la Agenda).
    asistencia = []
    try:
        outcomes = attendance_outcomes(data, hoy, hoy)
        for (worker_id, day), result in outcomes.items():
            if worker_id not in visible_ids:
                continue
            if not is_global and result.get('sedeId') not in (None, '') and str(result.get('sedeId')) != str(user.id_sede):
                continue
            asistencia.append({'trabajadorId': worker_id, 'fecha': day, **result})
    except Exception:
        logger.exception('No se pudo calcular la asistencia del dashboard')

    # Feriados / fechas especiales de la semana actual (lunes a domingo).
    monday = hoy_date - timedelta(days=hoy_date.weekday())
    sunday = monday + timedelta(days=6)
    feriados = []
    seen_holidays = set()
    try:
        holidays = FeriadoLaboral.query.filter(
            FeriadoLaboral.activo.is_(True),
            FeriadoLaboral.fecha >= monday,
            FeriadoLaboral.fecha <= sunday,
        ).all()
    except Exception:
        holidays = []
    for holiday in holidays:
        if not is_global and holiday.id_sede not in (None, user.id_sede):
            continue
        key = (holiday.fecha.isoformat(), holiday.nombre or 'Feriado')
        if key in seen_holidays:
            continue
        seen_holidays.add(key)
        feriados.append({'fecha': key[0], 'nombre': key[1], 'tipo': 'feriado', 'sedeId': holiday.id_sede})
    for item in data.get('fechasEspeciales', []):
        if not isinstance(item, dict) or not item.get('fecha'):
            continue
        day = str(item.get('fecha'))
        if not (monday.isoformat() <= day <= sunday.isoformat()):
            continue
        if not is_global and item.get('sedeId') not in (None, '', 'all') and str(item.get('sedeId')) != str(user.id_sede):
            continue
        nombre = item.get('nombre') or ('Feriado' if item.get('tipo') == 'feriado' else '')
        if not nombre:
            continue
        key = (day, nombre)
        if key in seen_holidays:
            continue
        seen_holidays.add(key)
        feriados.append({'fecha': day, 'nombre': nombre, 'tipo': item.get('tipo') or 'feriado', 'sedeId': item.get('sedeId')})

    # Bandeja unificada: pendientes y apoyos.
    can_tray = role in HR_ROLES | {'admin_sala', 'admin_almacen'}
    tray_items, revision = [], data.get('_revision', '0')
    if can_tray:
        try:
            tray_items, revision = unified_request_items(user)
        except Exception:
            logger.exception('No se pudo calcular la bandeja para el dashboard')
            tray_items = []
    pendientes = []
    apoyos = {'solicitados': 0, 'pendientes': 0}
    visible_doc_ids = set()
    docs_for_activity = []
    for item in tray_items:
        origen = item.get('origen') or ''
        estado = str(item.get('estado') or '')
        is_doc = bool(item.get('es_documento'))
        if is_doc:
            visible_doc_ids.add((origen, str(item.get('id_solicitud', item.get('id')))))
            docs_for_activity.append(item)
        pendiente = (not item.get('resuelto')) if is_doc else (estado in ('Enviada', 'Observada'))
        if item.get('tipo') == 'apoyo' and origen == 'plan':
            apoyos['solicitados'] += 1
            if pendiente:
                apoyos['pendientes'] += 1
        if not pendiente:
            continue
        pendientes.append({
            'source': origen or 'plan',
            'id': item.get('id_solicitud', item.get('id')),
            'tipo': item.get('tipo') or '',
            'tipoLabel': item.get('tipo_label') or item.get('titulo') or str(item.get('tipo') or 'Solicitud').capitalize(),
            'titulo': item.get('titulo') or item.get('motivo') or item.get('tipo_label') or 'Solicitud',
            'trabajador': item.get('trabajador') or '',
            'sede': item.get('sede') or '',
            'fecha': item.get('fecha') or item.get('fecha_inicio') or '',
            'fechaFin': item.get('fecha_fin') or '',
            'estado': estado or 'Pendiente',
            'origen': origen,
        })
    pendientes.sort(key=lambda p: (p.get('fecha') or ''), reverse=True)

    # Actividad reciente: auditoría + documentos registrados.
    events = []
    user_cache = {}

    def get_user(user_id):
        if not user_id:
            return None
        key = str(user_id)
        if key not in user_cache:
            user_cache[key] = db.session.get(Usuario, key)
        return user_cache[key]

    try:
        audit_rows = AgendaAuditoria.query.order_by(
            AgendaAuditoria.fecha_hora.desc(), AgendaAuditoria.id_auditoria.desc()
        ).limit(70).all()
    except Exception:
        audit_rows = []
    agenda_audits_seen = 0
    for row in audit_rows:
        if row.accion == 'sincronizar_datos':
            continue
        try:
            detalle = json.loads(row.detalle_json or '{}')
        except (ValueError, TypeError):
            detalle = {}
        if not isinstance(detalle, dict):
            detalle = {}
        actor_user = get_user(row.id_usuario)
        audit_actor = _dash_user_display(actor_user) or 'Sistema'
        audit_role = _dash_role_label(actor_user)
        stamp = _dash_utc_iso(row.fecha_hora)
        base_id = f'audit-{row.id_auditoria}'

        def emit(worker_id, actor, texto, icon, tone, actor_rol='', actor_fallback=''):
            wid = str(worker_id) if worker_id not in (None, '') else ''
            if not is_global and (not wid or wid not in visible_ids):
                return
            actor_final = actor or actor_fallback or audit_actor
            events.append({
                'id': f'{base_id}-{len(events)}',
                'timestamp': stamp,
                'actor': actor_final,
                'actorRol': actor_rol,
                'initials': _dash_initials(actor_final),
                'icon': icon,
                'tone': tone,
                'texto': texto,
                'workerId': wid or None,
            })

        if row.entidad == 'agenda' and isinstance(detalle.get('antes'), dict) and isinstance(detalle.get('despues'), dict):
            if agenda_audits_seen >= 10:
                continue
            agenda_audits_seen += 1
            antes, despues = detalle['antes'], detalle['despues']
            old_workers = {str(w.get('id')): w for w in antes.get('trabajadores', []) if isinstance(w, dict)}
            new_workers = {str(w.get('id')): w for w in despues.get('trabajadores', []) if isinstance(w, dict)}
            for wid in list(new_workers.keys() | old_workers.keys()):
                old_w, new_w = old_workers.get(wid), new_workers.get(wid)
                if old_w == new_w:
                    continue
                if not is_global and wid not in visible_ids and not (old_w and str(old_w.get('sedeId')) == str(user.id_sede)):
                    continue
                name = _dash_worker_name(new_w or old_w)
                if not old_w and new_w:
                    emit(wid, audit_role or audit_actor, f'Nuevo trabajador registrado ({name})', 'fa-user-plus', 'blue', actor_rol=audit_role)
                elif old_w and not new_w:
                    emit(wid, audit_role or audit_actor, f'Trabajador retirado ({name})', 'fa-user-minus', 'gray', actor_rol=audit_role)
                else:
                    changed = {k for k in (set(old_w) | set(new_w)) if old_w.get(k) != new_w.get(k)}
                    if changed & {'turnoId', 'turno'}:
                        turno_name = shift_lookup.get(str(new_w.get('turnoId')), '') or 'turno'
                        sede_name = site_name(new_w.get('sedeId')) or 'la sede'
                        emit(wid, audit_actor, f'Turno {turno_name.lower()} modificado en {sede_name}', 'fa-clock-rotate-left', 'amber', actor_rol=audit_role)
                    elif 'sedeId' in changed:
                        emit(wid, audit_actor, f'Traslado de {name} a {site_name(new_w.get("sedeId")) or "nueva sede"}', 'fa-right-left', 'blue', actor_rol=audit_role)
                    elif 'estado' in changed:
                        emit(wid, audit_actor, f'Estado de {name} actualizado a {new_w.get("estado") or "activo"}', 'fa-user-check', 'violet', actor_rol=audit_role)
                    else:
                        emit(wid, audit_actor, f'Perfil actualizado: {name}', 'fa-user-pen', 'gray', actor_rol=audit_role)

            old_plans = {str(p.get('id')): p for p in antes.get('planificacionDias', []) if isinstance(p, dict)}
            new_plans = {str(p.get('id')): p for p in despues.get('planificacionDias', []) if isinstance(p, dict)}
            plan_seen = 0
            for pid in list(new_plans.keys() | old_plans.keys()):
                if plan_seen >= 3:
                    break
                old_p, new_p = old_plans.get(pid), new_plans.get(pid)
                if old_p == new_p:
                    continue
                plan = new_p or old_p
                wid = str(plan.get('trabajadorId') or '')
                if not is_global and wid not in visible_ids:
                    continue
                worker = all_workers.get(wid) or {}
                name = _dash_worker_name(worker)
                estado = str(plan.get('estado') or '').lower()
                if not old_p and new_p:
                    if estado == 'vacaciones':
                        emit(wid, audit_actor, f'Vacaciones programadas para {name}', 'fa-umbrella-beach', 'violet', actor_rol=audit_role)
                    elif estado == 'apoyo':
                        area_name = area_lookup.get(str(worker.get('areaId')), '') or 'equipo'
                        emit(wid, audit_actor, f'Solicitud de apoyo de {area_name.lower()} enviada', 'fa-people-carry-box', 'amber', actor_rol=audit_role)
                    elif estado == 'permiso':
                        emit(wid, audit_actor, f'Permiso programado para {name}', 'fa-file-lines', 'blue', actor_rol=audit_role)
                    elif estado == 'descanso':
                        emit(wid, audit_actor, f'Descanso programado para {name}', 'fa-bed', 'blue-gray', actor_rol=audit_role)
                    elif estado == 'doblete':
                        emit(wid, audit_actor, f'Doblete programado para {name}', 'fa-repeat', 'amber', actor_rol=audit_role)
                    else:
                        emit(wid, audit_actor, f'Turno de {name} programado', 'fa-calendar-plus', 'blue', actor_rol=audit_role)
                elif old_p and not new_p:
                    emit(wid, audit_actor, f'Programación retirada para {name}', 'fa-calendar-minus', 'gray', actor_rol=audit_role)
                else:
                    emit(wid, audit_actor, f'Programación de {name} actualizada', 'fa-calendar-day', 'blue', actor_rol=audit_role)
                plan_seen += 1

            for coll, icon, tone in (('permisos', 'fa-file-lines', 'violet'), ('excepciones', 'fa-arrows-rotate', 'amber')):
                old_map = {str(x.get('id')): x for x in antes.get(coll, []) if isinstance(x, dict)}
                new_map = {str(x.get('id')): x for x in despues.get(coll, []) if isinstance(x, dict)}
                changed_seen = 0
                for rid in list(new_map.keys() | old_map.keys()):
                    if changed_seen >= 2:
                        break
                    old_r, new_r = old_map.get(rid), new_map.get(rid)
                    if old_r == new_r:
                        continue
                    record = new_r or old_r
                    wid = str(record.get('trabajadorId') or '')
                    if not is_global and wid not in visible_ids:
                        continue
                    worker = all_workers.get(wid) or {}
                    name = _dash_worker_name(worker)
                    if coll == 'permisos':
                        if not old_r and new_r:
                            emit(wid, audit_actor, f'Permiso de {str(record.get("tipo") or "ausencia").lower()} registrado para {name}', icon, tone, actor_rol=audit_role)
                        elif old_r and not new_r:
                            emit(wid, audit_actor, f'Permiso retirado para {name}', 'fa-file-circle-xmark', 'gray', actor_rol=audit_role)
                    elif not old_r and new_r:
                        labels = {'estado_dia': 'Estado del día', 'cambio_turno': 'Cambio de turno', 'apoyo': 'Apoyo', 'cambio_descanso': 'Cambio de descanso', 'doblete': 'Doblete'}
                        label = labels.get(record.get('tipo'), 'Excepción')
                        emit(wid, audit_actor, f'{label} registrado para {name}', icon, tone, actor_rol=audit_role)
                    changed_seen += 1

            if is_global:
                for coll, label in (('turnos', 'Turno'), ('sedes', 'Sede')):
                    old_map = {str(x.get('id')): x for x in antes.get(coll, []) if isinstance(x, dict)}
                    new_map = {str(x.get('id')): x for x in despues.get(coll, []) if isinstance(x, dict)}
                    for rid in list(new_map.keys() | old_map.keys()):
                        old_r, new_r = old_map.get(rid), new_map.get(rid)
                        if old_r == new_r:
                            continue
                        name = (new_r or old_r).get('nombre') or label
                        if not old_r:
                            emit('', audit_actor, f'{label} creada: {name}', 'fa-plus', 'green', actor_rol=audit_role)
                        elif not new_r:
                            emit('', audit_actor, f'{label} eliminada: {name}', 'fa-trash', 'gray', actor_rol=audit_role)
                        else:
                            emit('', audit_actor, f'{label} actualizada: {name}', 'fa-pen', 'amber', actor_rol=audit_role)

            if not events and is_global:
                events.append({
                    'id': f'{base_id}-cfg', 'timestamp': stamp, 'actor': audit_actor, 'actorRol': audit_role,
                    'initials': _dash_initials(audit_actor), 'icon': 'fa-calendar-check', 'tone': 'gray',
                    'texto': 'Configuración de agenda actualizada', 'workerId': None,
                })
            continue

        if row.entidad == 'planificacion' and row.accion in ('aprobar_solicitud_agenda', 'rechazar_solicitud_agenda'):
            plan = detalle
            wid = str(plan.get('trabajadorId') or '')
            if not is_global and wid not in visible_ids:
                continue
            worker = all_workers.get(wid) or {}
            name = _dash_worker_name(worker)
            revisor = get_user(plan.get('revisadoPor'))
            revisor_name = _dash_user_display(revisor) or 'administración'
            tipo = str(plan.get('estado') or 'solicitud').lower()
            if row.accion.startswith('aprobar'):
                texto, tone, icon = f'Solicitud de {tipo} aprobada por {revisor_name}', 'green', 'fa-circle-check'
                actor_rol = 'Trabajador'
            else:
                texto, tone, icon = f'Solicitud de {tipo} rechazada por {revisor_name}', 'red', 'fa-circle-xmark'
                actor_rol = 'Trabajador'
            emit(wid, name, texto, icon, tone, actor_rol=actor_rol)
            continue

        if row.entidad in ('incidencia', 'merma'):
            if not can_tray:
                continue
            doc_id = str(detalle.get('id') or '')
            if (row.entidad, doc_id) not in visible_doc_ids:
                continue
            codigo = detalle.get('codigo') or f'{row.entidad[:3].upper()}-{doc_id}'
            label = 'Incidencia' if row.entidad == 'incidencia' else 'Merma'
            if row.accion.startswith('aprobar'):
                estado_txt, tone, icon = 'aprobada', 'green', 'fa-circle-check'
            elif row.accion.startswith('rechazar'):
                estado_txt, tone, icon = 'rechazada', 'red', 'fa-circle-xmark'
            elif row.accion == 'marcar_vista_incidencia' or row.accion.startswith('marcar_vista'):
                estado_txt, tone, icon = 'marcada como vista', 'blue', 'fa-eye'
            else:
                estado_txt, tone, icon = str(row.accion or 'actualizada').replace('_', ' '), 'gray', 'fa-file-lines'
            emit('', audit_actor, f'{label} {codigo} {estado_txt}', icon, tone, actor_rol=audit_role)
            continue

        if row.entidad == 'rol_cargo' and is_global:
            nombre = detalle.get('nombre') or detalle.get('nombreRol') or 'Cargo'
            accion_txt = 'creado' if row.accion == 'crear' else 'actualizado'
            emit('', audit_actor, f'Cargo {accion_txt}: {nombre}', 'fa-briefcase', 'amber', actor_rol=audit_role)
            continue

        if row.entidad == 'turno' and is_global:
            turno = detalle.get('turno') if isinstance(detalle.get('turno'), dict) else detalle
            nombre = turno.get('nombre') or detalle.get('nombre') or 'Turno'
            if row.accion == 'crear':
                texto, tone, icon = f'Turno creado: {nombre}', 'green', 'fa-plus'
            elif row.accion == 'actualizar':
                texto, tone, icon = f'Turno actualizado: {nombre}', 'amber', 'fa-pen'
            else:
                estado = turno.get('estado') or detalle.get('estado') or ''
                texto, tone, icon = f'Turno {nombre} → {"activo" if estado != "inactivo" else "inactivo"}', 'blue', 'fa-clock'
            emit('', audit_actor, texto, icon, tone, actor_rol=audit_role)
            continue

    # Registros documentales (mermas / incidencias) como actividad.
    for doc in docs_for_activity[:10]:
        tipo = doc.get('origen') or doc.get('tipo') or ''
        try:
            fecha_txt = str(doc.get('fecha') or '')
            hora_txt = str(doc.get('hora') or '00:00').strip()[:5]
            base_dt = datetime.strptime(f'{fecha_txt} {hora_txt}', '%Y-%m-%d %H:%M')
            stamp = _dash_utc_iso(base_dt.replace(tzinfo=ZoneInfo('America/Lima')))
        except Exception:
            stamp = ''
        actor = doc.get('sede') or doc.get('registrado_por') or 'Sede'
        por = doc.get('registrado_por') or doc.get('trabajador') or ''
        if tipo == 'merma':
            prod = doc.get('producto') or {}
            detalle_txt = ' '.join(filter(None, [
                _dash_number(prod.get('cantidad')) if prod.get('cantidad') not in (None, '') else '',
                prod.get('unidad') or '', prod.get('nombre') or '',
            ])).strip()
            texto = f'Registro de merma ({detalle_txt})' + (f' por {por}' if por else '')
            icon, tone = 'fa-box-open', 'amber'
        else:
            titulo_doc = doc.get('titulo') or 'Incidencia'
            texto = f'Registro de incidencia ({titulo_doc})' + (f' por {por}' if por else '')
            icon, tone = 'fa-triangle-exclamation', 'red'
        events.append({
            'id': f'doc-{tipo}-{doc.get("id_solicitud")}',
            'timestamp': stamp,
            'actor': actor,
            'actorRol': 'Sede' if doc.get('sede') else (doc.get('registrado_rol') or ''),
            'initials': _dash_initials(actor),
            'icon': icon,
            'tone': tone,
            'texto': texto,
            'workerId': None,
        })

    events.sort(key=lambda ev: ev.get('timestamp') or '', reverse=True)
    activity = []
    seen_events = set()
    for event in events:
        if event['id'] in seen_events:
            continue
        seen_events.add(event['id'])
        activity.append(event)
        if len(activity) >= 12:
            break

    # Altas del mes (fechaIngreso del personal activo).
    mes_actual = hoy[:7]
    altas_mes = 0
    for worker in visible_workers:
        if worker.get('estado') != 'activo':
            continue
        fecha_ingreso = str(worker.get('fechaIngreso') or '')
        if fecha_ingreso.startswith(mes_actual):
            altas_mes += 1
    if not altas_mes:
        try:
            dnis = {str(w.get('dni')) for w in visible_workers if w.get('estado') == 'activo' and w.get('dni')}
            if dnis:
                altas_mes = sum(
                    1 for ficha in FichaTrabajador.query.filter(FichaTrabajador.dni.in_(dnis)).all()
                    if ficha.creado_en and ficha.creado_en.strftime('%Y-%m') == mes_actual
                )
        except Exception:
            pass

    return {
        'hoy': hoy,
        'hora': now_lima.strftime('%H:%M'),
        'servidorEn': now_lima.isoformat(),
        'revision': revision or data.get('_revision', '0'),
        'asistencia': asistencia,
        'feriados': feriados,
        'actividad': activity,
        'pendientes': pendientes[:20],
        'pendientesTotal': len(pendientes),
        'apoyos': apoyos,
        'altasMes': altas_mes,
    }


def resolve_unified_request(source, request_id, payload, user):
    from personal_service import HR_ROLES, agenda_document
    from database import SolicitudLaboral
    if user.rol_nombre not in HR_ROLES:
        return jsonify(error='forbidden', message='Solo RR. HH. o Administración General puede resolver.'), 403
    action = payload.get('accion')
    if action not in {'aprobar', 'rechazar'}:
        return jsonify(error='invalid_action'), 400
    reason = str(payload.get('motivo') or ('Aprobación' if action == 'aprobar' else 'Rechazo') + ' desde bandeja de RR. HH.').strip()
    if source in {'incidencia', 'merma'}:
        from documentos_service import DocumentoError, resolver_documento
        try:
            documento = resolver_documento(source, request_id, action, payload.get('motivo'), user)
            return jsonify(ok=True, documento=documento)
        except DocumentoError as error:
            return jsonify(error=error.error, message=error.message), error.status
    if source == 'sql':
        from solicitudes_service import resolve_request
        request = db.session.get(SolicitudLaboral, request_id)
        if request and request.tipo == 'traslado':
            from personal_service import resolve_transfer_request
            return resolve_transfer_request(request_id, {**payload, 'accion': action, 'motivo': reason}, user)
        if request and request.tipo == 'intercambio' and action == 'aprobar' and not json.loads(request.payload_json).get('candidato_acepto'):
            return jsonify(error='acceptance_required', message='El candidato debe aceptar el intercambio primero.'), 409
        return resolve_request({'id_solicitud': request_id, 'accion': action, 'motivo': reason}, user)
    if source != 'plan':
        return jsonify(error='not_found'), 404
    row, data = agenda_document()
    if payload.get('revision') != data.get('_revision', '0'):
        return jsonify(error='conflict', message='La bandeja cambió. Recarga antes de resolver.'), 409
    plan = next((p for p in data.get('planificacionDias', []) if p['id'] == request_id), None)
    if not plan:
        return jsonify(error='not_found'), 404
    if plan.get('estadoAprobacion') not in {'en_proceso', 'visto'}:
        return jsonify(error='invalid_state', message='La solicitud ya fue resuelta.'), 409
    from reportes_cierre_service import period_is_closed
    if period_is_closed(plan.get('sedeId'), date.fromisoformat(plan['fecha'])):
        return jsonify(error='closed_period', message='El período está cerrado.'), 409
    plan.update(estadoAprobacion='aprobado' if action == 'aprobar' else 'rechazado', revisadoPor=user.id_usuario,
                revisadoEn=datetime.utcnow().isoformat(), motivoResolucion=reason)
    original = row.datos_json
    data['_revision'] = uuid.uuid4().hex
    changed = db.session.execute(update(AgendaPersistencia).where(AgendaPersistencia.id_agenda == 1, AgendaPersistencia.datos_json == original).values(datos_json=json.dumps(data, ensure_ascii=False)))
    if changed.rowcount != 1:
        db.session.rollback()
        return jsonify(error='conflict'), 409
    db.session.add(AgendaAuditoria(id_usuario=user.id_usuario, accion=action + '_solicitud_agenda', entidad='planificacion', detalle_json=json.dumps(plan, ensure_ascii=False)))
    db.session.commit()
    return jsonify(ok=True, revision=data['_revision'])


def allowed_record(record, data, user):
    worker = next((w for w in data.get('trabajadores', []) if str(w['id']) == str(record.get('trabajadorId'))), {})
    site = worker.get('sedeId')
    day = record.get('fecha')
    if day:
        changes = sorted((e for e in data.get('historial', []) if
                          str(e.get('trabajadorId')) == str(worker.get('id')) and
                          e.get('tipo') == 'cambio_permanente' and e.get('fecha', '') <= day),
                         key=lambda e: e.get('fecha', ''))
        for change in changes:
            site = change.get('datoNuevo', {}).get('sedeId', site)
        for exception in data.get('excepciones', []):
            if str(exception.get('trabajadorId')) != str(worker.get('id')) or exception.get('fecha') != day:
                continue
            if exception.get('tipo') in {'estado_dia', 'cambio_turno'} or (exception.get('tipo') == 'apoyo' and exception.get('confirmado') is True):
                site = exception.get('sedeId') or site
    return str(record.get('sedeId') or site) == str(user.id_sede)


def scoped(data, user):
    result = copy.deepcopy(data)
    from personal_service import CONFIDENTIAL_FIELDS, HR_ROLES, SENSITIVE_WORKER_FIELDS
    hidden_fields = CONFIDENTIAL_FIELDS if user.rol_nombre in HR_ROLES else SENSITIVE_WORKER_FIELDS
    for worker in result.get('trabajadores', []):
        for key in hidden_fields:
            worker.pop(key, None)
    if user.rol_nombre in HR_ROLES:
        return result
    support_ids = {str(e.get('trabajadorId')) for e in data.get('excepciones', [])
                   if e.get('tipo') == 'apoyo' and e.get('confirmado') is True and str(e.get('sedeId')) == str(user.id_sede)}
    workers = [w for w in result.get('trabajadores', []) if own(w, user) or str(w['id']) in support_ids]
    ids = {str(w['id']) for w in workers}
    result['trabajadores'] = workers
    for name in ('permisos', 'excepciones', 'asistencias', 'historial', 'planificacionDias'):
        result[name] = [r for r in data.get(name, []) if allowed_record(r, data, user)]
    return result


def leer_agenda(user):
    row = db.session.get(AgendaPersistencia, 1)
    data = normalize_agenda_collections(json.loads(row.datos_json) if row else {})
    from catalog_sync_service import ensure_role_catalog
    ensure_role_catalog(db.session)
    row = db.session.get(AgendaPersistencia, 1)
    if row and row.datos_json:
        current_data = normalize_agenda_collections(json.loads(row.datos_json))
        if seed_peru_special_dates(current_data):
            current_data['_revision'] = uuid.uuid4().hex
            row.datos_json = json.dumps(current_data, ensure_ascii=False)
    db.session.commit()
    row = db.session.get(AgendaPersistencia, 1)
    data = json.loads(row.datos_json) if row else data
    return jsonify(exists=bool(row), datos=scoped(data, user), revision=data.get('_revision', '0'))


def validate(data):
    if not isinstance(data.get('configuracion', {}), dict):
        raise ValueError('Configuracion invalida')
    for name in COLLECTIONS:
        rows = data.get(name, [])
        if not isinstance(rows, list) or any(not isinstance(r, dict) for r in rows):
            raise ValueError('Coleccion invalida: ' + name)
        ids = [str(r.get('id', '')) for r in rows]
        if '' in ids or len(ids) != len(set(ids)):
            raise ValueError('Identificadores duplicados o ausentes: ' + name)
        if any(not isinstance(r.get('id'), int) or isinstance(r['id'], bool) or not 0 < r['id'] <= 2**53 - 1 for r in rows):
            raise ValueError('Identificador invalido')
    workers = {str(w['id']) for w in data.get('trabajadores', [])}
    documents = [str(w.get('dni', '')).strip() for w in data.get('trabajadores', []) if str(w.get('dni') or '').strip()]
    if len(documents) != len(set(documents)):
        raise ValueError('DNI duplicado')
    validate_planning_configuration(data)
    for row in data.get('turnos', []):
        for field in ('horaInicio', 'horaFin'):
            if row.get(field) and not re.fullmatch(r'(?:[01]\d|2[0-3]):[0-5]\d', str(row[field])):
                raise ValueError('Hora de turno invalida')
        if row.get('bloque') and not normalizar_bloque_turno(row.get('bloque')):
            raise ValueError('Bloque de turno invalido')
    for name in ('permisos', 'excepciones', 'asistencias', 'historial'):
        for row in data.get(name, []):
            if row.get('tipo') == 'cambio_permanente' and not isinstance(row.get('datoNuevo'), dict):
                raise ValueError('Asignacion invalida')
            if str(row.get('trabajadorId')) not in workers:
                raise ValueError('Trabajador inexistente')
            required_dates = ('fechaInicio', 'fechaFin') if name == 'permisos' else ('fecha',) if name in {'excepciones', 'asistencias'} else ()
            if any(not row.get(field) for field in required_dates):
                raise ValueError('Fecha obligatoria')
            for field in ('fecha', 'fechaInicio', 'fechaFin'):
                if row.get(field):
                    date.fromisoformat(row[field])
            if row.get('fechaInicio', '') > row.get('fechaFin', '9999-12-31'):
                raise ValueError('Fechas invertidas')
            for field in ('horaEntrada', 'horaSalida', 'horaProgramadaEntrada', 'horaProgramadaSalida'):
                if row.get(field) and not re.fullmatch(r'(?:[01]\d|2[0-3]):[0-5]\d', str(row[field])):
                    raise ValueError('Hora invalida')
            if row.get('horaSalida') and not row.get('horaEntrada'):
                raise ValueError('Salida sin entrada')


def guardar_agenda(payload, user):
    if not isinstance(payload, dict):
        detail = 'payload debe ser un objeto JSON'
        logger.warning('PATCH_RECHAZADO: %s', detail)
        return jsonify(error='invalid_payload', message=detail), 400
    if 'revision' not in payload:
        detail = 'revision faltante'
        logger.warning('PATCH_RECHAZADO: %s; payload=%s', detail, json.dumps(payload, ensure_ascii=False))
        return jsonify(error='invalid_patch', message=detail), 400
    if not isinstance(payload.get('revision'), (str, int)):
        detail = "revision debe ser string o entero; recibido=" + type(payload.get('revision')).__name__
        logger.warning('PATCH_RECHAZADO: %s; payload=%s', detail, json.dumps(payload, ensure_ascii=False))
        return jsonify(error='invalid_patch', message=detail), 400
    row = db.session.get(AgendaPersistencia, 1)
    original = row.datos_json if row else None
    data = normalize_agenda_collections(json.loads(original) if original else {})
    if payload.get('revision') != data.get('_revision', '0'):
        return jsonify(error='conflict', message='La agenda cambio. Recarga antes de guardar.'), 409
    patch = payload.get('patch')
    if 'patch' not in payload:
        detail = 'clave "patch" faltante'
        logger.warning('PATCH_RECHAZADO: %s', detail)
        return jsonify(error='invalid_patch', message=detail), 400
    if not isinstance(patch, dict):
        detail = '"patch" debe ser objeto; recibido=' + type(patch).__name__
        logger.warning('PATCH_RECHAZADO: %s; payload=%s', detail, json.dumps(payload, ensure_ascii=False))
        return jsonify(error='invalid_patch', message=detail), 400
    if not patch:
        detail = 'No hay cambios válidos para guardar: "patch" está vacío'
        logger.warning('PATCH_RECHAZADO: %s', detail)
        return jsonify(error='invalid_patch', message=detail), 400
    patch = {PATCH_ALIASES.get(name, name): values for name, values in patch.items()}
    unknown_keys = sorted(set(patch) - PATCH_COLLECTIONS - {'configuracion'})
    patch = {name: values for name, values in patch.items()
             if name in PATCH_COLLECTIONS or name == 'configuracion'}
    if not patch:
        detail = 'clave no permitida: ' + ', '.join(unknown_keys) if unknown_keys else 'No hay una colección de datos válida para guardar'
        logger.warning('PATCH_RECHAZADO: %s; claves=%s', detail, sorted(payload.get('patch', {}).keys()))
        return jsonify(error='invalid_patch', message=detail), 400
    for name, values in patch.items():
        if name != 'configuracion' and not isinstance(values, list):
            detail = "invalid_patch: '%s' debe ser lista; recibido=%s" % (name, type(values).__name__)
            logger.warning('PATCH_RECHAZADO: %s; payload=%s', detail, json.dumps(payload, ensure_ascii=False))
            return jsonify(error='invalid_patch', message=detail), 400
    from reportes_cierre_service import period_is_closed
    for name in ('asistencias', 'excepciones', 'permisos', 'historial', 'planificacionDias'):
        values = patch.get(name)
        if not isinstance(values, list):
            continue
        for record in values:
            for field in ('fecha', 'fechaInicio', 'fechaFin'):
                value = record.get(field)
                if not value:
                    continue
                try:
                    period_date = date.fromisoformat(str(value))
                except (TypeError, ValueError):
                    continue
                sede_id = record.get('sedeId') or user.id_sede
                if period_is_closed(sede_id, period_date):
                    return jsonify(error='closed_period',
                                   message='El periodo esta cerrado y bloqueado'), 409
    visible = scoped(data, user)
    merged = copy.deepcopy(data)
    from personal_service import CONFIDENTIAL_FIELDS, HR_ROLES, SENSITIVE_WORKER_FIELDS
    # Generic forms and Excel cannot read, replace or clear confidential values or official photos.
    if 'trabajadores' in patch:
        originals_private = {str(w['id']): w for w in data.get('trabajadores', [])}
        patch['trabajadores'] = copy.deepcopy(patch['trabajadores'])
        for worker in patch['trabajadores']:
            previous = originals_private.get(str(worker.get('id')), {})
            for key in CONFIDENTIAL_FIELDS | {'fotoOficial'}:
                worker.pop(key, None)
                if key in previous:
                    worker[key] = previous[key]
    sensitive_worker_fields = SENSITIVE_WORKER_FIELDS
    try:
        for name, values in patch.items():
            if name == 'planificacionDias':
                old_plans = {str(p['id']): p for p in data.get(name, [])}
                for plan in values:
                    previous = old_plans.get(str(plan.get('id')), {})
                    if plan.get('estadoAprobacion') in {'aprobado', 'rechazado'} and plan != previous:
                        return jsonify(error='approval_endpoint_required', message='Resuelve la solicitud desde la bandeja de RR. HH.'), 403
            if user.rol_nombre == 'admin_general' or (name == 'trabajadores' and user.rol_nombre in HR_ROLES):
                merged[name] = values
                continue
            if name in CATALOGS or not isinstance(values, list):
                return jsonify(error='forbidden_scope'), 403
            old = {str(r['id']): r for r in data.get(name, [])}
            allowed = {str(r['id']) for r in visible.get(name, [])}
            if name == 'trabajadores':
                allowed = {str(r['id']) for r in data.get(name, []) if own(r, user)}
            worker_ids = {str(w['id']) for w in visible.get('trabajadores', [])}
            for index, record in enumerate(values):
                key = str(record['id'])
                if name == 'trabajadores':
                    if user.rol_nombre not in HR_ROLES:
                        record = copy.deepcopy(record)
                        for field in sensitive_worker_fields:
                            record.pop(field, None)
                        if key in old:
                            protected = copy.deepcopy(old[key])
                            for field in sensitive_worker_fields:
                                if field in protected:
                                    record[field] = protected[field]
                        values[index] = record
                if key in old and key not in allowed:
                    if name == 'trabajadores' and record == old[key]:
                        continue
                    return jsonify(error='forbidden_scope'), 403
                if name == 'trabajadores':
                    if not own(record, user) and record != old.get(key):
                        return jsonify(error='forbidden_scope'), 403
                elif not allowed_record(record, data, user):
                    return jsonify(error='forbidden_scope'), 403
                destination = record.get('datoNuevo')
                if isinstance(destination, dict) and destination.get('sedeId') not in (None, user.id_sede):
                    return jsonify(error='forbidden_scope'), 403
            accepted = [r for r in values if name != 'trabajadores' or own(r, user)]
            merged[name] = [r for r in data.get(name, []) if str(r['id']) not in allowed] + accepted
        merged = normalize_agenda_collections(merged)
        validate_planning_changes(data, merged, user, payload.get('motivoDesbloqueo', ''))
        if user.rol_nombre == 'admin_general':
            from catalog_sync_service import sync_master_from_agenda, RoleCargoConflictError
            merged = sync_master_from_agenda(db.session, merged)
        originals = {str(w['id']): w for w in data.get('trabajadores', [])}
        for worker in merged.get('trabajadores', []):
            previous = originals.get(str(worker['id']), {})
            if worker.get('usuarioId') != previous.get('usuarioId'):
                return jsonify(error='immutable_user_link'), 400
        linked = {str(w['id']) for w in data.get('trabajadores', []) if w.get('usuarioId')}
        if linked - {str(w['id']) for w in merged.get('trabajadores', [])}:
            return jsonify(error='linked_worker_cannot_be_deleted'), 400
        validate(merged)
        for w in merged.get('trabajadores', []):
            if w.get('fechaNacimiento'):
                date.fromisoformat(w['fechaNacimiento'])
    except PermissionError as exc:
        db.session.rollback()
        return jsonify(error='attendance_locked', message=str(exc)), 403
    except ValueError as exc:
        from catalog_sync_service import RoleCargoConflictError
        db.session.rollback()
        detail = str(exc).strip()
        if isinstance(exc, RoleCargoConflictError):
            return jsonify(error='duplicate_role_cargo', message=detail), 409
        return jsonify(error='invalid_agenda_data', message=detail or 'Datos de catálogo inválidos'), 400
    except (TypeError, KeyError) as exc:
        db.session.rollback()
        detail = str(exc).strip()
        return jsonify(error='invalid_agenda_data', message=detail or 'Datos de catálogo inválidos'), 400
    merged['_revision'] = uuid.uuid4().hex
    encoded = json.dumps(merged, ensure_ascii=False)
    try:
        if row:
            with db.session.no_autoflush:
                changed = db.session.execute(update(AgendaPersistencia).where(
                    AgendaPersistencia.id_agenda == 1, AgendaPersistencia.datos_json == original
                ).values(datos_json=encoded, actualizado_por=user.id_usuario))
            if changed.rowcount != 1:
                db.session.rollback()
                return jsonify(error='conflict'), 409
        else:
            db.session.add(AgendaPersistencia(id_agenda=1, datos_json=encoded, actualizado_por=user.id_usuario))
        from personal_service import FIELDS
        for worker in merged.get('trabajadores', []):
            if worker.get('usuarioId'):
                values = {source: worker.get(target) or None for source, target in FIELDS.items()}
                if values.get('fecha_nacimiento'):
                    values['fecha_nacimiento'] = date.fromisoformat(values['fecha_nacimiento'])
                values['nombre_completo'] = ' '.join(filter(None, [values['nombres'], values['apellidos']]))
                db.session.execute(update(Usuario).where(Usuario.id_usuario == worker['usuarioId']).values(**values))
        db.session.add(AgendaAuditoria(id_usuario=user.id_usuario, accion='actualizar', entidad='agenda',
            detalle_json=json.dumps({'antes': data, 'despues': merged, 'motivoDesbloqueo': payload.get('motivoDesbloqueo', '')}, ensure_ascii=False)))
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        return jsonify(error='conflict'), 409
    return jsonify(ok=True, revision=merged['_revision'])


ATTENDANCE_EXPORT_COLUMNS = [
    'Fecha', 'Puesto', 'Trabajador', 'Turno',
    'Entrada prog.', 'Entrada real', 'Salida ref.', 'Regreso ref.',
    'Salida prog.', 'Salida real', 'Estado',
    'Tardanza (min)', 'Horas trabajadas (min)', 'Horas extra (min)',
]


def _excel_safe_value(value):
    if isinstance(value, str) and value.lstrip().startswith(('=', '+', '-', '@')):
        return "'" + value
    return value


def format_attendance_workbook(workbook):
    """Aplica cabecera carbón/dorada, filas zebra y autoajuste real de columnas."""
    from math import ceil
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter

    header_fill = PatternFill('solid', fgColor='333333')
    header_font = Font(bold=True, color='FFFFFF', size=11)
    gold_side = Side(style='medium', color='E5C77F')
    thin_side = Side(style='thin', color='E5E0D5')
    white_fill = PatternFill('solid', fgColor='FFFFFF')
    cream_fill = PatternFill('solid', fgColor='FAF7F0')
    left_columns = {1, 2, 3, 4, 11}

    for sheet in workbook:
        max_row = sheet.max_row
        max_col = sheet.max_column
        widths = {}
        for col_idx in range(1, max_col + 1):
            max_len = 0
            for row_idx in range(1, max_row + 1):
                value = sheet.cell(row=row_idx, column=col_idx).value
                for line in str(value if value is not None else '').split('\n'):
                    max_len = max(max_len, len(line))
            width = min(max(10, max_len + 4), 80)
            widths[col_idx] = width
            sheet.column_dimensions[get_column_letter(col_idx)].width = width

        for cell in sheet[1]:
            cell.fill = header_fill
            cell.font = header_font
            cell.alignment = Alignment(horizontal='center', vertical='center', wrap_text=True)
            cell.border = Border(bottom=gold_side)
        sheet.row_dimensions[1].height = 29
        sheet.freeze_panes = 'A2'
        sheet.auto_filter.ref = f'A1:{get_column_letter(max_col)}{max_row}'

        for row_idx in range(2, max_row + 1):
            fill = white_fill if (row_idx - 2) % 2 == 0 else cream_fill
            row_lines = 1
            for col_idx in range(1, max_col + 1):
                cell = sheet.cell(row=row_idx, column=col_idx)
                text = '' if cell.value is None else str(cell.value)
                width = widths[col_idx]
                wrap = '\n' in text or len(text) > max(1, width - 2)
                lines = sum(max(1, ceil(len(line) / max(1, width - 2))) for line in text.split('\n')) if wrap else 1
                row_lines = max(row_lines, lines)
                cell.fill = fill
                cell.font = Font(color='333333', size=10)
                cell.border = Border(bottom=thin_side)
                cell.alignment = Alignment(
                    horizontal='left' if col_idx in left_columns else 'center',
                    vertical='center',
                    wrap_text=wrap,
                )
            sheet.row_dimensions[row_idx].height = max(22, row_lines * 15 + 7)


TAREO_STATUS_META = {
    'A': ('Trabajo', 'DCFCE7', '166534'),
    'D': ('Descanso', 'FEF3C7', '666666'),
    'F': ('Falta', 'FEE2E2', '991B1B'),
    'P': ('Permiso', 'DBEAFE', '1D4ED8'),
    'V': ('Vacaciones', 'EDE9FE', '6D28D9'),
    'DB': ('Dobleteo', 'FFEDD5', 'C2410C'),
    'AP': ('Apoyo', 'CCFBF1', '0F766E'),
}

TAREO_COUNT_COLUMNS = [
    ('asistencia', 'ASISTENCIA'),
    ('falta', 'FALTA'),
    ('descanso', 'DESCANSOS'),
    ('permiso', 'PERMISO / LIC.'),
    ('vacaciones', 'VACACIONES'),
    ('tardanza', 'TARDANZAS'),
    ('apoyo', 'APOYOS'),
]

TAREO_HOUR_COLUMNS = [
    ('programadas', 'HRS. PROGRAMADAS'),
    ('efectivas', 'HRS. EFECTIVAS'),
    ('saldo', 'SALDO (HRS.)'),
    ('extras', 'HRS. EXTRAS'),
]


def _tareo_time_minutes(value):
    match = re.fullmatch(r'(\d{1,2}):(\d{2})', str(value or '').strip())
    if not match:
        return None
    hours, minutes = int(match.group(1)), int(match.group(2))
    if hours > 23 or minutes > 59:
        return None
    return hours * 60 + minutes


def _tareo_span_minutes(start, end):
    start_minutes = _tareo_time_minutes(start)
    end_minutes = _tareo_time_minutes(end)
    if start_minutes is None or end_minutes is None:
        return 0
    return end_minutes - start_minutes if end_minutes >= start_minutes else (1440 - start_minutes) + end_minutes


def _tareo_turno_minutes(turno):
    if not isinstance(turno, dict):
        return 0
    return _tareo_span_minutes(turno.get('horaInicio'), turno.get('horaFin'))


def _tareo_code_for_schedule(schedule):
    estado = _texto_sin_acentos(schedule.get('estado') or 'trabaja')
    tipo = str(schedule.get('tipo') or '').strip().lower()
    if tipo == 'apoyo' or estado == 'apoyo':
        return 'AP'
    if tipo == 'doblete' or estado == 'doblete':
        return 'DB'
    if estado == 'vacaciones' or 'vacaci' in estado:
        return 'V'
    if estado == 'descanso':
        return 'D'
    if estado == 'falta':
        return 'F'
    if tipo == 'ausencia' or estado in {'permiso', 'licencia', 'suspension', 'incapacidad'} or 'permiso' in estado or 'licencia' in estado:
        return 'P'
    return 'A'


def _tareo_sede_name(data, id_sede):
    from database import Sede
    sede = db.session.get(Sede, id_sede)
    if sede and sede.nombre_sede:
        return sede.nombre_sede
    found = next((str(item.get('nombre')) for item in data.get('sedes', []) if isinstance(item, dict) and str(item.get('id')) == str(id_sede)), '')
    return found or f'Sede {id_sede}'


def _tareo_data(period):
    """Arma filas del tareo: dias, codigos por estado y horas programadas/efectivas."""
    from database import FichaTrabajador, SolicitudLaboral
    from personal_service import agenda_document, worker_ficha

    _, data = agenda_document()
    data = normalize_agenda_collections(data or {})
    id_sede = int(period.id_sede)
    inicio, fin = period.fecha_inicio, period.fecha_fin
    if not inicio or not fin or fin < inicio:
        raise ValueError('Periodo invalido')
    days = [inicio + timedelta(days=offset) for offset in range((fin - inicio).days + 1)]
    day_strs = [day.isoformat() for day in days]
    sede_nombre = _tareo_sede_name(data, id_sede)

    turnos = construir_turnos_catalogo(data)
    turnos_by_id = {str(item.get('id')): item for item in turnos if isinstance(item, dict)}

    def turno_for(turno_id):
        if turno_id in (None, ''):
            return {}
        found = turnos_by_id.get(str(turno_id))
        if found:
            return found
        key = str(turno_id).upper()
        return next((item for item in turnos if str(item.get('id_global') or '').upper() == key), {})

    changes_by_worker = {}
    for record in data.get('historial', []):
        if isinstance(record, dict) and record.get('tipo') == 'cambio_permanente' and record.get('trabajadorId') not in (None, ''):
            changes_by_worker.setdefault(str(record['trabajadorId']), []).append(record)
    for records in changes_by_worker.values():
        records.sort(key=lambda item: str(item.get('fecha') or ''))

    plans_by_key = {}
    for plan in data.get('planificacionDias', []):
        if isinstance(plan, dict) and plan.get('trabajadorId') not in (None, '') and plan.get('fecha'):
            plans_by_key[(str(plan['trabajadorId']), str(plan['fecha']))] = plan

    exceptions_by_key = {}
    for item in data.get('excepciones', []):
        if isinstance(item, dict) and item.get('trabajadorId') not in (None, '') and item.get('fecha'):
            exceptions_by_key[(str(item['trabajadorId']), str(item['fecha']), str(item.get('tipo') or ''))] = item

    permisos_by_worker = {}
    for item in data.get('permisos', []):
        if isinstance(item, dict) and item.get('trabajadorId') not in (None, '') and item.get('fechaInicio') and item.get('fechaFin'):
            permisos_by_worker.setdefault(str(item['trabajadorId']), []).append(item)

    supports_by_ficha = {}
    try:
        requests = SolicitudLaboral.query.filter(
            SolicitudLaboral.tipo == 'apoyo',
            SolicitudLaboral.estado == 'Aprobada',
            SolicitudLaboral.fecha_inicio <= fin,
            SolicitudLaboral.fecha_fin >= inicio,
        ).all()
        for request_row in requests:
            supports_by_ficha.setdefault(request_row.id_ficha_solicitante, []).append(request_row)
    except Exception:
        supports_by_ficha = {}

    workers = [
        worker for worker in data.get('trabajadores', [])
        if isinstance(worker, dict) and (worker.get('estado') or 'activo') == 'activo'
    ]
    worker_fichas = {}
    for worker in workers:
        try:
            ficha = worker_ficha(worker)
        except Exception:
            ficha = None
        if ficha is not None:
            worker_fichas[str(worker.get('id'))] = ficha

    try:
        outcomes = attendance_outcomes(data, inicio.isoformat(), fin.isoformat())
    except Exception:
        logger.exception('No se pudo calcular la asistencia para el tareo')
        outcomes = {}

    def resolve_schedule(worker, wid, day_str):
        assignment = dict(worker)
        for change in changes_by_worker.get(wid, []):
            if str(change.get('fecha') or '') <= day_str:
                detail = change.get('datoNuevo')
                if isinstance(detail, dict):
                    assignment.update(detail)
        base_site = assignment.get('sedeId')
        base_turno = assignment.get('turnoId')
        schedule = {
            'estado': 'trabaja', 'tipo': 'normal', 'sedeId': base_site,
            'baseSedeId': base_site, 'turnoId': base_turno,
            'segundoTurnoId': None, 'motivo': '',
        }
        plan = plans_by_key.get((wid, day_str))
        if plan and str(plan.get('estadoAprobacion') or '').strip().lower() != 'rechazado':
            estado_plan = str(plan.get('estado') or '').strip().lower() or 'trabaja'
            plan_turno = plan.get('turnoId') or base_turno
            if estado_plan == 'apoyo':
                schedule.update(estado='trabaja', tipo='apoyo', sedeId=plan.get('sedeDestinoId'), turnoId=plan_turno, motivo=plan.get('motivo') or '')
            elif estado_plan == 'doblete':
                schedule.update(estado='trabaja', tipo='doblete', sedeId=plan.get('sedeId') or base_site, turnoId=plan_turno, segundoTurnoId=plan.get('segundoTurnoId'), motivo=plan.get('motivo') or '')
            else:
                schedule.update(estado=estado_plan, tipo=estado_plan, sedeId=plan.get('sedeId') or base_site, turnoId=plan_turno, motivo=plan.get('motivo') or '')
            return schedule

        js_weekday = (date.fromisoformat(day_str).weekday() + 1) % 7
        rest_day = assignment.get('diaDescanso')
        if rest_day not in (None, '') and str(rest_day).strip().isdigit() and int(str(rest_day)) == js_weekday:
            schedule.update(estado='descanso', tipo='descanso')

        estado_dia = exceptions_by_key.get((wid, day_str, 'estado_dia'))
        if estado_dia:
            new_estado = str(estado_dia.get('estado') or schedule['estado']).strip().lower()
            schedule.update(estado=new_estado, tipo=new_estado, motivo=estado_dia.get('motivo') or '')
            if estado_dia.get('sedeId') not in (None, ''):
                schedule['sedeId'] = estado_dia.get('sedeId')
            if estado_dia.get('turnoId') not in (None, ''):
                schedule['turnoId'] = estado_dia.get('turnoId')

        permiso = next((
            item for item in permisos_by_worker.get(wid, [])
            if str(item.get('fechaInicio')) <= day_str <= str(item.get('fechaFin'))
        ), None)
        if permiso and not estado_dia:
            schedule.update(estado=str(permiso.get('tipo') or 'permiso').strip().lower(), tipo='ausencia', motivo=permiso.get('motivo') or '')

        cambio_descanso = exceptions_by_key.get((wid, day_str, 'cambio_descanso'))
        if cambio_descanso:
            schedule.update(estado='descanso', tipo='descanso', motivo=cambio_descanso.get('motivo') or '')

        cambio_turno = exceptions_by_key.get((wid, day_str, 'cambio_turno'))
        if cambio_turno:
            schedule.update(estado='trabaja', tipo='cambio_turno', motivo=cambio_turno.get('motivo') or '')
            if cambio_turno.get('turnoId') not in (None, ''):
                schedule['turnoId'] = cambio_turno.get('turnoId')
            if cambio_turno.get('sedeId') not in (None, ''):
                schedule['sedeId'] = cambio_turno.get('sedeId')

        apoyo = exceptions_by_key.get((wid, day_str, 'apoyo'))
        if apoyo and apoyo.get('confirmado') is True:
            schedule.update(estado='trabaja', tipo='apoyo', motivo=apoyo.get('motivo') or '')
            if apoyo.get('turnoId') not in (None, ''):
                schedule['turnoId'] = apoyo.get('turnoId')
            if apoyo.get('sedeId') not in (None, ''):
                schedule['sedeId'] = apoyo.get('sedeId')

        doblete = exceptions_by_key.get((wid, day_str, 'doblete'))
        if doblete:
            schedule.update(estado='trabaja', tipo='doblete', motivo=doblete.get('motivo') or '')
            schedule['segundoTurnoId'] = doblete.get('turnoId') or schedule.get('segundoTurnoId')

        ficha = worker_fichas.get(wid)
        if ficha is not None:
            support = next((
                request_row for request_row in supports_by_ficha.get(ficha.id_ficha, [])
                if request_row.fecha_inicio.isoformat() <= day_str <= request_row.fecha_fin.isoformat()
            ), None)
            if support is not None:
                schedule.update(estado='trabaja', tipo='apoyo', sedeId=support.id_sede_destino or schedule['sedeId'], motivo=support.motivo or '')
        return schedule

    rows = []
    for worker in workers:
        wid = str(worker.get('id'))
        if not wid:
            continue
        day_entries = []
        for day, day_str in zip(days, day_strs):
            schedule = resolve_schedule(worker, wid, day_str)
            outcome = outcomes.get((wid, day_str))
            outcome_site = str(outcome.get('sedeId')) if outcome and outcome.get('sedeId') not in (None, '') else ''
            belongs = (
                str(schedule.get('sedeId')) == str(id_sede)
                or str(schedule.get('baseSedeId')) == str(id_sede)
                or outcome_site == str(id_sede)
            )
            if not belongs:
                day_entries.append({'fecha': day, 'code': '', 'baseSedeId': schedule.get('baseSedeId')})
                continue

            planned_code = _tareo_code_for_schedule(schedule)
            scheduled_minutes = 0
            if planned_code in {'A', 'DB', 'AP'}:
                scheduled_minutes = _tareo_turno_minutes(turno_for(schedule.get('turnoId')))
                if planned_code == 'DB' or schedule.get('tipo') == 'doblete':
                    extra_turno_id = schedule.get('segundoTurnoId')
                    if extra_turno_id not in (None, ''):
                        scheduled_minutes += _tareo_turno_minutes(turno_for(extra_turno_id))

            code = planned_code
            effective_minutes = 0
            tardanza_flag = False
            tardanza_minutes = 0
            if outcome:
                outcome_state = str(outcome.get('estado') or '').lower()
                raw_minutes = int(outcome.get('minutosTrabajados') or 0)
                if raw_minutes <= 0 and outcome.get('horaEntrada') and outcome.get('horaSalida'):
                    raw_minutes = _tareo_span_minutes(outcome.get('horaEntrada'), outcome.get('horaSalida'))
                tardanza_minutes = int(outcome.get('tardanza') or 0)
                has_presence = bool(outcome.get('horaEntrada') or outcome.get('horaSalida'))
                if outcome_state == 'falta':
                    code = 'F'
                    effective_minutes = 0
                    tardanza_minutes = 0
                elif outcome_state == 'descanso':
                    code = 'D'
                    effective_minutes = 0
                    tardanza_minutes = 0
                elif outcome_state in {'asistio', 'tardanza'} or (outcome_state == 'incompleto' and has_presence):
                    code = planned_code if planned_code in {'DB', 'AP'} else 'A'
                    effective_minutes = max(0, raw_minutes)
                    tardanza_flag = outcome_state == 'tardanza' or tardanza_minutes > 0
                else:
                    effective_minutes = 0
            extra_minutes = max(0, effective_minutes - scheduled_minutes) if effective_minutes else 0
            day_entries.append({
                'fecha': day, 'code': code, 'plannedCode': planned_code,
                'scheduledMinutes': scheduled_minutes, 'effectiveMinutes': effective_minutes,
                'extraMinutes': extra_minutes, 'tardanza': tardanza_flag,
                'tardanzaMinutes': tardanza_minutes if tardanza_flag else 0,
                'baseSedeId': schedule.get('baseSedeId'),
                'tipo': schedule.get('tipo') or '', 'turnoId': schedule.get('turnoId'),
            })

        included_days = [entry for entry in day_entries if entry.get('code')]
        if not included_days:
            continue

        is_base_worker = any(str(entry.get('baseSedeId')) == str(id_sede) for entry in day_entries)
        estado_col = 'Activo' if is_base_worker else 'Apoyo'

        counts = {
            'asistencia': sum(1 for entry in included_days if entry['code'] in {'A', 'DB'}),
            'falta': sum(1 for entry in included_days if entry['code'] == 'F'),
            'descanso': sum(1 for entry in included_days if entry['code'] == 'D'),
            'permiso': sum(1 for entry in included_days if entry['code'] == 'P'),
            'vacaciones': sum(1 for entry in included_days if entry['code'] == 'V'),
            'tardanza': sum(1 for entry in included_days if entry.get('tardanza')),
            'apoyo': sum(1 for entry in included_days if entry['code'] == 'AP'),
        }
        programadas_min = sum(int(entry.get('scheduledMinutes') or 0) for entry in included_days)
        efectivas_min = sum(int(entry.get('effectiveMinutes') or 0) for entry in included_days)
        extras_min = sum(int(entry.get('extraMinutes') or 0) for entry in included_days)

        def day_list(entries):
            return ', '.join(entry['fecha'].strftime('%d/%m') for entry in entries)

        notes = []
        tardanza_entries = [entry for entry in included_days if entry.get('tardanza')]
        if tardanza_entries:
            total_late = sum(int(entry.get('tardanzaMinutes') or 0) for entry in tardanza_entries)
            notes.append(f"Tardanzas: {len(tardanza_entries)}" + (f" ({total_late} min)" if total_late else ''))
        faltas = [entry for entry in included_days if entry['code'] == 'F']
        if faltas:
            notes.append('Faltas: ' + day_list(faltas))
        permisos = [entry for entry in included_days if entry['code'] == 'P']
        if permisos:
            notes.append('Permisos: ' + day_list(permisos))
        vacaciones = [entry for entry in included_days if entry['code'] == 'V']
        if vacaciones:
            if len(vacaciones) == 1:
                notes.append('Vacaciones: ' + vacaciones[0]['fecha'].strftime('%d/%m'))
            else:
                notes.append(f"Vacaciones: {vacaciones[0]['fecha'].strftime('%d/%m')} - {vacaciones[-1]['fecha'].strftime('%d/%m')}")
        dobletes = [entry for entry in included_days if entry['code'] == 'DB']
        if dobletes:
            notes.append('Dobleteo: ' + day_list(dobletes))
        apoyos = [entry for entry in included_days if entry['code'] == 'AP']
        if apoyos:
            notes.append('Apoyos: ' + day_list(apoyos))

        assignment_start = dict(worker)
        for change in changes_by_worker.get(wid, []):
            if str(change.get('fecha') or '') <= inicio.isoformat():
                detail = change.get('datoNuevo')
                if isinstance(detail, dict):
                    assignment_start.update(detail)
        turno = turno_for(assignment_start.get('turnoId') or worker.get('turnoId'))
        if turno:
            gid = str(turno.get('id_global') or '').upper()
            is_custom = turno.get('personalizado') is True or (gid not in {'MANANA', 'NOCHE'} and str(turno.get('id')) not in {'1', '2'})
            if is_custom:
                turno_label = 'Personalizado'
            elif bloque_turno(turno) == 'Noche':
                turno_label = 'NOCHE'
            else:
                turno_label = 'DIA'
        else:
            raw_turno = str(assignment_start.get('turnoId') or '').upper()
            turno_label = 'NOCHE' if raw_turno == 'NOCHE' else 'DIA' if raw_turno in {'MANANA', '1'} else 'Personalizado'

        nombre = ' '.join(filter(None, [
            str(worker.get('nombre') or '').strip(), str(worker.get('apellido') or '').strip(),
        ])).strip() or 'Sin nombre'
        rows.append({
            'estado': estado_col,
            'turno': turno_label,
            'dni': str(worker.get('dni') or ''),
            'nombres': nombre,
            'days': day_entries,
            'counts': counts,
            'programadasMin': programadas_min,
            'efectivasMin': efectivas_min,
            'extrasMin': extras_min,
            'observaciones': ' · '.join(notes),
        })

    rows.sort(key=lambda row: _texto_sin_acentos(row['nombres']))
    return sede_nombre, days, rows


def build_tareo_workbook(period):
    """Construye el libro .xlsx tipo Tareo de Personal Punto 29 con colores y formulas."""
    from math import ceil
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter

    sede_nombre, days, rows = _tareo_data(period)
    day_headers = [day.strftime('%d/%m') for day in days]
    fixed_headers = ['Estado', 'Turno', 'DNI', 'Nombres']
    headers = (
        fixed_headers + day_headers
        + [label for _, label in TAREO_COUNT_COLUMNS]
        + [label for _, label in TAREO_HOUR_COLUMNS]
        + ['OBSERVACIONES']
    )
    total_cols = len(headers)
    day_start_col = len(fixed_headers) + 1
    count_start_col = day_start_col + len(days)
    hour_start_col = count_start_col + len(TAREO_COUNT_COLUMNS)
    obs_col = hour_start_col + len(TAREO_HOUR_COLUMNS)

    workbook = Workbook()
    ws = workbook.active
    ws.title = 'Tareo'

    title_fill = PatternFill('solid', fgColor='F4EEE1')
    header_fill = PatternFill('solid', fgColor='333333')
    header_font = Font(bold=True, color='FFFFFF', size=10)
    title_font = Font(bold=True, color='333333', size=14)
    gold_bottom = Side(style='medium', color='E5C77F')
    thin_side = Side(style='thin', color='E5E0D5')
    double_top = Side(style='double', color='333333')
    base_font = Font(color='333333', size=10)
    white_fill = PatternFill('solid', fgColor='FFFFFF')
    cream_fill = PatternFill('solid', fgColor='F4EEE1')
    hours_prog_fill = PatternFill('solid', fgColor='FAF7F0')
    hours_efec_fill = PatternFill('solid', fgColor='F0FDF4')
    negative_fill = PatternFill('solid', fgColor='FEE2E2')
    negative_font = Font(bold=True, color='991B1B', size=10)
    positive_fill = PatternFill('solid', fgColor='DCFCE7')
    positive_font = Font(bold=True, color='166534', size=10)
    center = Alignment(horizontal='center', vertical='center')
    left = Alignment(horizontal='left', vertical='center')
    left_wrap = Alignment(horizontal='left', vertical='center', wrap_text=True)
    cell_border = Border(left=thin_side, right=thin_side, top=thin_side, bottom=thin_side)
    status_fills = {code: PatternFill('solid', fgColor=meta[1]) for code, meta in TAREO_STATUS_META.items()}
    status_fonts = {code: Font(bold=True, color=meta[2], size=10) for code, meta in TAREO_STATUS_META.items()}

    title = (
        f"Tareo de Personal PUNTO 29 — {sede_nombre} "
        f"(Periodo: {period.fecha_inicio.strftime('%d/%m/%Y')} al {period.fecha_fin.strftime('%d/%m/%Y')})"
    )
    ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=total_cols)
    title_cell = ws.cell(row=1, column=1, value=title)
    title_cell.font = title_font
    title_cell.fill = title_fill
    title_cell.alignment = Alignment(horizontal='left', vertical='center', indent=1)
    ws.row_dimensions[1].height = 28

    for col_idx, label in enumerate(headers, start=1):
        cell = ws.cell(row=2, column=col_idx, value=label)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal='center', vertical='center', wrap_text=True)
        cell.border = Border(bottom=gold_bottom)
    ws.row_dimensions[2].height = 28
    ws.freeze_panes = ws.cell(row=3, column=day_start_col)

    for row_idx, row in enumerate(rows, start=3):
        counts = row['counts']
        programadas_h = round(row['programadasMin'] / 60, 4)
        efectivas_h = round(row['efectivasMin'] / 60, 4)
        saldo_h = round((row['efectivasMin'] - row['programadasMin']) / 60, 4)
        extras_h = round(row['extrasMin'] / 60, 4)
        values = {
            1: _excel_safe_value(row['estado']),
            2: row['turno'],
            3: _excel_safe_value(row['dni']),
            4: _excel_safe_value(row['nombres']),
        }
        for offset, entry in enumerate(row['days']):
            values[day_start_col + offset] = entry.get('code') or None
        for offset, (key, _) in enumerate(TAREO_COUNT_COLUMNS):
            values[count_start_col + offset] = counts.get(key, 0)
        for offset, value in enumerate([programadas_h, efectivas_h, saldo_h, extras_h]):
            values[hour_start_col + offset] = value
        values[obs_col] = _excel_safe_value(row['observaciones'])

        for col_idx in range(1, obs_col + 1):
            cell = ws.cell(row=row_idx, column=col_idx, value=values.get(col_idx))
            cell.border = cell_border
            cell.font = base_font
            cell.fill = white_fill
            cell.alignment = center
        ws.cell(row=row_idx, column=4).alignment = left
        ws.cell(row=row_idx, column=obs_col).alignment = left_wrap
        for offset, entry in enumerate(row['days']):
            code = entry.get('code') or ''
            if code in TAREO_STATUS_META:
                cell = ws.cell(row=row_idx, column=day_start_col + offset)
                cell.fill = status_fills[code]
                cell.font = status_fonts[code]
        prog_cell = ws.cell(row=row_idx, column=hour_start_col)
        prog_cell.fill = hours_prog_fill
        prog_cell.number_format = '0.0 "h"'
        efec_cell = ws.cell(row=row_idx, column=hour_start_col + 1)
        efec_cell.fill = hours_efec_fill
        efec_cell.number_format = '0.0 "h"'
        saldo_cell = ws.cell(row=row_idx, column=hour_start_col + 2)
        saldo_cell.number_format = '+0.0 "h";-0.0 "h";0.0 "h"'
        if saldo_h < 0:
            saldo_cell.fill = negative_fill
            saldo_cell.font = negative_font
        elif saldo_h > 0:
            saldo_cell.fill = positive_fill
            saldo_cell.font = positive_font
        ws.cell(row=row_idx, column=hour_start_col + 3).number_format = '0.0 "h"'

    total_row = 3 + len(rows)
    last_data_row = total_row - 1
    total_font = Font(bold=True, color='333333', size=10)
    for col_idx in range(1, obs_col + 1):
        cell = ws.cell(row=total_row, column=col_idx)
        cell.fill = cream_fill
        cell.font = total_font
        cell.alignment = center
        cell.border = Border(left=thin_side, right=thin_side, top=double_top, bottom=thin_side)
    total_label = ws.cell(row=total_row, column=1, value='TOTALES')
    total_label.alignment = Alignment(horizontal='left', vertical='center', indent=1)
    ws.row_dimensions[total_row].height = 22

    for offset, _ in enumerate(TAREO_COUNT_COLUMNS):
        col_idx = count_start_col + offset
        letter = get_column_letter(col_idx)
        cell = ws.cell(row=total_row, column=col_idx)
        cell.value = f'=SUM({letter}3:{letter}{last_data_row})' if rows else 0
        cell.number_format = '0'
    totals_prog_h = round(sum(row['programadasMin'] for row in rows) / 60, 4)
    totals_efec_h = round(sum(row['efectivasMin'] for row in rows) / 60, 4)
    totals_saldo_h = round((sum(row['efectivasMin'] for row in rows) - sum(row['programadasMin'] for row in rows)) / 60, 4)
    totals_extras_h = round(sum(row['extrasMin'] for row in rows) / 60, 4)
    hour_formats = ['0.0 "h"', '0.0 "h"', '+0.0 "h";-0.0 "h";0.0 "h"', '0.0 "h"']
    for offset, value in enumerate([totals_prog_h, totals_efec_h, totals_saldo_h, totals_extras_h]):
        col_idx = hour_start_col + offset
        letter = get_column_letter(col_idx)
        cell = ws.cell(row=total_row, column=col_idx)
        cell.value = f'=SUM({letter}3:{letter}{last_data_row})' if rows else value
        cell.number_format = hour_formats[offset]
    saldo_total_cell = ws.cell(row=total_row, column=hour_start_col + 2)
    if totals_saldo_h < 0:
        saldo_total_cell.fill = negative_fill
        saldo_total_cell.font = negative_font
    elif totals_saldo_h > 0:
        saldo_total_cell.fill = positive_fill
        saldo_total_cell.font = positive_font

    legend_row = total_row + 2
    legend_title = ws.cell(row=legend_row, column=1, value='Leyenda')
    legend_title.font = Font(bold=True, color='333333', size=10)
    legend_title.alignment = left
    for index, code in enumerate(['A', 'D', 'F', 'P', 'V', 'DB', 'AP']):
        code_col = 2 + index * 2
        text_col = code_col + 1
        if text_col > total_cols:
            break
        code_cell = ws.cell(row=legend_row, column=code_col, value=code)
        code_cell.fill = status_fills[code]
        code_cell.font = status_fonts[code]
        code_cell.alignment = center
        code_cell.border = cell_border
        label_cell = ws.cell(row=legend_row, column=text_col, value=_excel_safe_value(f'= {TAREO_STATUS_META[code][0]}'))
        label_cell.font = Font(color='666666', size=9)
        label_cell.alignment = left
    ws.row_dimensions[legend_row].height = 20
    note_row = legend_row + 1
    ws.merge_cells(start_row=note_row, start_column=1, end_row=note_row, end_column=total_cols)
    note_cell = ws.cell(row=note_row, column=1, value='SALDO (HRS.) = HRS. EFECTIVAS - HRS. PROGRAMADAS · TARDANZAS = días con ingreso posterior a la hora programada')
    note_cell.font = Font(italic=True, color='666666', size=9)
    note_cell.alignment = Alignment(horizontal='left', vertical='center')

    widths = {}
    for col_idx in range(1, total_cols + 1):
        max_len = len(str(headers[col_idx - 1]))
        for row_idx in list(range(2, total_row + 1)) + [legend_row]:
            cell = ws.cell(row=row_idx, column=col_idx)
            value = cell.value
            if value is None:
                continue
            if isinstance(value, str) and value.startswith('='):
                max_len = max(max_len, 8)
                continue
            if isinstance(value, (int, float)) and hour_start_col <= col_idx < obs_col:
                text = f'{value:.1f}'
            else:
                text = str(value)
            for line in text.split('\n'):
                max_len = max(max_len, len(line))
        width = max(8, max_len + 4)
        if col_idx == obs_col:
            width = min(width, 70)
        elif col_idx == 4:
            width = min(width, 55)
        elif col_idx == 3:
            width = min(width, 18)
        widths[col_idx] = width
        ws.column_dimensions[get_column_letter(col_idx)].width = width

    for row_idx, _ in enumerate(rows, start=3):
        lines = 1
        for col_idx in (4, obs_col):
            value = ws.cell(row=row_idx, column=col_idx).value
            text = '' if value is None else str(value)
            width = widths.get(col_idx, 10)
            if len(text) > max(1, width - 2):
                lines = max(lines, ceil(len(text) / max(1, width - 2)))
        ws.row_dimensions[row_idx].height = max(22, lines * 14 + 8)

    return workbook


def export_tareo_report(payload, user):
    """Exporta el Tareo de Personal en .xlsx para un periodo de cierre."""
    from io import BytesIO
    from flask import jsonify, send_file
    from database import PeriodoCierre, Sede
    from reportes_cierre_service import assert_site

    try:
        id_periodo = int(payload.get('id_periodo') or 0)
    except (TypeError, ValueError):
        return jsonify(error='invalid_payload', message='Periodo invalido.'), 400
    period = db.session.get(PeriodoCierre, id_periodo)
    if not period:
        return jsonify(error='not_found'), 404
    scope = assert_site(user, period.id_sede)
    if scope:
        return scope
    try:
        workbook = build_tareo_workbook(period)
    except ValueError as exc:
        return jsonify(error='invalid_period', message=str(exc)), 400
    buffer = BytesIO()
    workbook.save(buffer)
    buffer.seek(0)
    sede = db.session.get(Sede, period.id_sede)
    slug = re.sub(r'[^A-Za-z0-9]+', '-', _texto_sin_acentos(sede.nombre_sede if sede and sede.nombre_sede else f'Sede {period.id_sede}')).strip('-') or f'sede-{period.id_sede}'
    filename = f'tareo_{slug}_{period.fecha_inicio.isoformat()}_{period.fecha_fin.isoformat()}.xlsx'
    return send_file(
        buffer,
        as_attachment=True,
        download_name=filename,
        mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    )


def export_attendance_workbook(payload, user):
    """Genera el reporte diario de asistencia en .xlsx a partir de roster y marcaciones."""
    from io import BytesIO
    from flask import jsonify, send_file
    from openpyxl import Workbook
    from sqlalchemy import select
    from database import FichaTrabajador, MarcacionAsistencia
    from personal_service import agenda_document
    from asistencia_service import (
        GENERAL_ROLES, HoraPlanificadaDefaults, assert_site, attendance_roster,
        calculate_hours, normalize_turno_key,
    )

    if user.rol_nombre not in {'admin_sala', 'admin_general'} | GENERAL_ROLES:
        return jsonify(error='forbidden'), 403
    try:
        fecha = date.fromisoformat(str(payload.get('fecha'))) if payload.get('fecha') else date.today()
        id_sede = int(payload['id_sede']) if payload.get('id_sede') else int(user.id_sede or 0)
    except (TypeError, ValueError):
        return jsonify(error='invalid_payload', message='Fecha o sede inválida.'), 400
    if not id_sede:
        return jsonify(error='invalid_payload', message='Fecha o sede inválida.'), 400
    scope = assert_site(user, id_sede)
    if scope:
        return scope

    turno_key = normalize_turno_key(payload.get('id_turno'))
    _, data = agenda_document()
    roster = attendance_roster(fecha, id_sede, data)
    if turno_key != 'ALL':
        roster = [member for member in roster if normalize_turno_key(member.get('turnoId')) == turno_key]

    subareas = {str(item.get('id')): item.get('nombre', '') for item in data.get('subareas', []) if isinstance(item, dict)}
    turnos = [item for item in data.get('turnos', []) if isinstance(item, dict)]

    def turno_info(turno_id):
        for item in turnos:
            if str(item.get('id')) == str(turno_id) or str(item.get('id_global') or '').upper() == str(turno_id or '').upper():
                return item
        key = normalize_turno_key(turno_id)
        return next((item for item in turnos if str(item.get('id_global') or '').upper() == key), None)

    def programmed_hours(member, ficha_id):
        turno = turno_info(member.get('turnoId')) or {}
        entry, exit_time = turno.get('horaInicio'), turno.get('horaFin')
        if entry and exit_time:
            return entry, exit_time
        if ficha_id is not None:
            defaults = HoraPlanificadaDefaults(ficha_id, fecha)
            return defaults.entry, defaults.exit
        return '', ''

    rows = db.session.scalars(select(MarcacionAsistencia).where(
        MarcacionAsistencia.fecha == fecha,
        (MarcacionAsistencia.id_sede == id_sede) | (MarcacionAsistencia.id_sede_destino == id_sede),
    ).order_by(MarcacionAsistencia.id_ficha, MarcacionAsistencia.id_tramo, MarcacionAsistencia.marca_timestamp)).all()
    marks_by_ficha = {}
    for row in rows:
        marks_by_ficha.setdefault(row.id_ficha, []).append(row)

    roster_dnis = [str(member.get('dni')) for member in roster if member.get('dni')]
    ficha_by_dni = {}
    if roster_dnis:
        for ficha in db.session.scalars(select(FichaTrabajador).where(FichaTrabajador.dni.in_(roster_dnis))).all():
            ficha_by_dni[str(ficha.dni)] = ficha.id_ficha
    plans_by_worker = {
        str(plan.get('trabajadorId')): plan
        for plan in data.get('planificacionDias', [])
        if isinstance(plan, dict) and plan.get('fecha') == fecha.isoformat()
    }
    from asistencia_service import get_attendance_lock
    lock = get_attendance_lock(id_sede, fecha, turno_key)

    export_rows = []
    for member in roster:
        ficha_id = member.get('id_ficha') or ficha_by_dni.get(str(member.get('dni') or ''))
        tramos = marks_by_ficha.get(ficha_id, [])
        entrada = next((r for r in tramos if r.tipo == 'entrada'), None)
        salida = next((r for r in reversed(tramos) if r.tipo == 'salida'), None)
        ref_salida = next((r for r in tramos if r.tipo == 'refrigerio_salida'), None)
        ref_retorno = next((r for r in tramos if r.tipo == 'refrigerio_retorno'), None)
        prog_entry, prog_exit = programmed_hours(member, ficha_id)
        entrada_txt = entrada.marca_timestamp.strftime('%H:%M') if entrada else ''
        salida_txt = salida.marca_timestamp.strftime('%H:%M') if salida else ''
        ref_salida_txt = ref_salida.marca_timestamp.strftime('%H:%M') if ref_salida else ''
        ref_retorno_txt = ref_retorno.marca_timestamp.strftime('%H:%M') if ref_retorno else ''
        calculation = calculate_hours(
            fecha, id_sede, prog_entry, prog_exit,
            entrada_txt or None, salida_txt or None,
            ref_salida_txt or None, ref_retorno_txt or None,
        )

        duplicado = any(len([r for r in tramos if r.tipo == tipo]) > 1 for tipo in ('entrada', 'refrigerio_salida', 'refrigerio_retorno', 'salida'))
        tardanza = max(0, int(calculation.get('tardanza') or 0) - int(calculation.get('tolerancia_entrada') or 0))
        plan = plans_by_worker.get(str(member.get('trabajadorId'))) or {}
        if lock:
            estado = 'Confirmada'
        elif duplicado:
            estado = 'Duplicado'
        elif plan.get('estado') == 'descanso' and not entrada_txt:
            estado = 'Descanso'
        elif not tramos:
            estado = 'Pendiente'
        elif (entrada_txt and not salida_txt) or (not entrada_txt and salida_txt):
            estado = 'Incompleto'
        elif tardanza > 0:
            estado = 'Tardanza'
        else:
            estado = 'Presente / Temprano'
        if member.get('es_apoyo'):
            estado = f'Apoyo · {estado}'

        turno = turno_info(member.get('turnoId')) or {}
        turno_nombre = turno.get('nombre') or turno.get('id_global') or str(member.get('turnoId') or '')
        puesto = subareas.get(str(member.get('subareaId')), '') or 'Sin puesto'
        trabajador_nombre = ' '.join(filter(None, [member.get('nombre'), member.get('apellido')]))
        efectivas = int(calculation.get('efectivas') or 0) if entrada_txt and salida_txt else 0
        horas_extra = int((calculation.get('exceso') or {}).get('total') or 0) if salida_txt else 0
        export_rows.append([
            fecha.isoformat(), puesto, trabajador_nombre, turno_nombre,
            prog_entry, entrada_txt, ref_salida_txt, ref_retorno_txt,
            prog_exit, salida_txt, estado, tardanza, efectivas, horas_extra,
        ])

    workbook = Workbook()
    worksheet = workbook.active
    worksheet.title = 'Asistencia'
    worksheet.append(ATTENDANCE_EXPORT_COLUMNS)
    for row in export_rows:
        worksheet.append([_excel_safe_value(value) for value in row])
    format_attendance_workbook(workbook)
    buffer = BytesIO()
    workbook.save(buffer)
    buffer.seek(0)
    return send_file(
        buffer,
        as_attachment=True,
        download_name=f'asistencia_{fecha.isoformat()}.xlsx',
        mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    )
