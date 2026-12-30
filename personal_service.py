"""Vinculo unidireccional: una cuenta siempre tiene ficha; una ficha no crea cuenta."""
import json
import os
import secrets
import unicodedata
import uuid
from datetime import date
from flask import jsonify
from sqlalchemy import event, inspect, update
from sqlalchemy.orm import Session
from database import AgendaPersistencia, Area, Sede, Subarea, Usuario, Rol

FIELDS = {'nombres': 'nombre', 'apellidos': 'apellido', 'dni': 'dni', 'email': 'email',
          'telefono': 'telefono', 'direccion': 'direccion', 'bio': 'bio', 'fecha_nacimiento': 'fechaNacimiento'}


@event.listens_for(Session, 'before_flush')
def link_users(session, context, instances):
    users = [u for u in session.new.union(session.dirty) if isinstance(u, Usuario)
             and (u in session.new or session.is_modified(u, include_collections=False))]
    if not users:
        return
    row = session.get(AgendaPersistencia, 1)
    original = row.datos_json if row else None
    data = json.loads(original) if original else {}
    workers = data.setdefault('trabajadores', [])
    for user in users:
        previous = inspect(user).attrs.id_usuario.history.deleted
        keys = {str(user.id_usuario), *(str(x) for x in previous)}
        matches = [w for w in workers if str(w.get('usuarioId')) in keys or
                   (user.dni and w.get('dni') == user.dni and not w.get('usuarioId'))]
        if len(matches) > 1:
            raise ValueError('Hay fichas de personal duplicadas para este usuario.')
        worker = matches[0] if matches else None
        if worker is None:
            worker = {'id': secrets.randbelow(2**52) + 1, 'estado': 'activo', 'cargos': [], 'otrosCargos': []}
            workers.append(worker)
        worker['usuarioId'] = user.id_usuario
        for source, target in FIELDS.items():
            value = getattr(user, source)
            if value is not None or target not in worker or inspect(user).attrs[source].history.has_changes():
                worker[target] = value.isoformat() if isinstance(value, date) else (value or '')
        if 'sedeId' not in worker or inspect(user).attrs.id_sede.history.has_changes():
            worker['sedeId'] = user.id_sede
        if 'turnoId' not in worker or inspect(user).attrs.id_turno.history.has_changes():
            worker['turnoId'] = {'MANANA': 1, 'NOCHE': 2}.get(user.id_turno, user.id_turno)
        role = session.get(Rol, user.id_rol) if user.id_rol else None
        if role:
            worker['roleId'] = role.id_rol
            worker['areaId'] = role.id_area
            worker['subareaId'] = role.id_subarea
            worker['cargos'] = [role.id_cargo or role.id_rol]
            subarea = session.get(Subarea, role.id_subarea) if role.id_subarea else None
            if subarea:
                user.subarea = subarea.nombre_subarea
    data['_revision'] = uuid.uuid4().hex
    encoded = json.dumps(data, ensure_ascii=False)
    if row:
        row.datos_json = encoded
    else:
        session.add(AgendaPersistencia(id_agenda=1, datos_json=encoded))


def profile_personal(user, session):
    row = session.get(AgendaPersistencia, 1)
    data = json.loads(row.datos_json) if row else {}
    return next((w for w in data.get('trabajadores', []) if w.get('usuarioId') == user.id_usuario), {})


def backfill_users(session):
    """Explicit migration for pre-existing accounts, in one transaction."""
    users = session.query(Usuario).all()
    for user in users:
        if not profile_personal(user, session):
            # Mark a mapped attribute so the same transactional linking rule runs.
            from sqlalchemy.orm.attributes import flag_modified
            flag_modified(user, 'dni')
    session.flush()


def delete_worker_profile(worker_id, revision, user, *, delete_account=False):
    """Remove one worker and its dependent profile records in one transaction."""
    from sqlalchemy import and_, delete, select, update
    from database import db, AgendaAuditoria, FichaTrabajador, Usuario
    from flask import jsonify

    if user.rol_nombre != 'admin_general':
        return jsonify(error='forbidden', message='Solo Administración General puede eliminar trabajadores.'), 403
    row = db.session.get(AgendaPersistencia, 1)
    if not row or not row.datos_json:
        return jsonify(error='not_found', message='Trabajador no encontrado.'), 404
    original = row.datos_json
    data = json.loads(original)
    if revision != data.get('_revision', '0'):
        return jsonify(error='conflict', message='La agenda cambió. Recarga antes de eliminar.'), 409
    worker = next((item for item in data.get('trabajadores', []) if str(item.get('id')) == str(worker_id)), None)
    if not worker:
        return jsonify(error='not_found', message='Trabajador no encontrado.'), 404
    account_id = worker.get('usuarioId')
    if account_id and not delete_account:
        return jsonify(error='linked_account', message='Este trabajador tiene una cuenta vinculada.'), 409
    if account_id and str(account_id) == str(user.id_usuario):
        return jsonify(error='self_delete', message='No puedes eliminar tu propia cuenta.'), 400

    # Quita también registros de agenda que referencian la ficha eliminada.
    data['trabajadores'] = [item for item in data['trabajadores'] if str(item.get('id')) != str(worker_id)]
    for name, items in data.items():
        if name == 'trabajadores' or not isinstance(items, list):
            continue
        data[name] = [item for item in items if not (isinstance(item, dict) and any(
            str(item.get(key)) == str(worker_id) for key in ('trabajadorId', 'workerId', 'trabajador_id')))]
    data['_revision'] = uuid.uuid4().hex
    changed = db.session.execute(update(AgendaPersistencia).where(
        AgendaPersistencia.id_agenda == 1, AgendaPersistencia.datos_json == original
    ).values(datos_json=json.dumps(data, ensure_ascii=False), actualizado_por=user.id_usuario))
    if changed.rowcount != 1:
        db.session.rollback()
        return jsonify(error='conflict', message='La agenda cambió. Recarga antes de eliminar.'), 409

    ficha = worker_ficha(worker)
    seen = set()

    def purge(table, primary_values):
        key = (table.name, tuple(primary_values))
        if key in seen:
            return
        seen.add(key)
        primary = list(table.primary_key.columns)
        condition = and_(*(column == value for column, value in zip(primary, primary_values)))
        record = db.session.execute(select(table).where(condition)).mappings().first()
        if record is None:
            return
        for child in db.metadata.tables.values():
            for fk in child.foreign_keys:
                if fk.column.table is not table:
                    continue
                values = db.session.execute(select(*child.primary_key.columns).where(
                    fk.parent == record[fk.column.name])).all()
                for values_row in values:
                    purge(child, values_row)
        db.session.execute(delete(table).where(condition))

    if ficha:
        purge(FichaTrabajador.__table__, (ficha.id_ficha,))

    if account_id and delete_account:
        # La cuenta se elimina junto con su personal: se anulan las referencias
        # opcionales y se purgan en cascada las que no admiten nulos.
        usuario_table = Usuario.__table__
        for child in db.metadata.tables.values():
            for fk in child.foreign_keys:
                if fk.column.table is not usuario_table:
                    continue
                column = child.columns[fk.parent.name]
                if column.nullable:
                    db.session.execute(update(child).where(column == account_id).values({column.name: None}))
                else:
                    for values_row in db.session.execute(select(*child.primary_key.columns).where(column == account_id)).all():
                        purge(child, tuple(values_row))
        db.session.execute(delete(usuario_table).where(usuario_table.c.id_usuario == account_id))
    db.session.add(AgendaAuditoria(id_usuario=user.id_usuario, accion='eliminar', entidad='trabajador',
                                  detalle_json=json.dumps({'id': worker_id, 'dni': worker.get('dni')}, ensure_ascii=False)))
    db.session.commit()
    return jsonify(ok=True, revision=data['_revision'])


def _normalize_text(value):
    text = str(value or '').strip().lower().replace('_', ' ').replace('/', ' ')
    text = ''.join(ch for ch in unicodedata.normalize('NFKD', text) if not unicodedata.combining(ch))
    return ' '.join(text.split())


def _format_excel_date(value):
    if value in (None, ''):
        return ''
    if hasattr(value, 'strftime'):
        return value.strftime('%Y-%m-%d')
    text = str(value).strip()
    if not text:
        return ''
    return text[:10] if len(text) >= 10 and text[4:5] == '-' and text[7:8] == '-' else text


CONFIDENTIAL_FIELDS = {'banco', 'numeroCuenta', 'cci', 'sueldo', 'pension', 'cts'}
SENSITIVE_WORKER_FIELDS = CONFIDENTIAL_FIELDS | {
    'tipoContrato', 'direccion', 'correoPersonal', 'emergenciaNombre', 'emergenciaParentesco',
    'emergenciaNumero', 'estadoCivil', 'cargaFamiliar', 'tallaUniforme',
    'gradoProfesional', 'profesion', 'institucionEstudios',
}
HR_ROLES = {'admin_general', 'rrhh', 'personal_rrhh', 'recursos_humanos'}
SENSITIVE_ROLES = HR_ROLES
ESSENTIAL_EXCEL_ROLES = HR_ROLES | {'admin_sala', 'admin_almacen'}
SITE_ADMIN_ROLES = {'admin_sala', 'admin_almacen'}
TRANSFER_PENDING_STATES = {'Borrador', 'Enviada', 'Observada'}
REAL_PHOTO_ROLES = {'admin_general', 'rrhh'}
WORKER_PHOTO_DIR = 'worker-photos'
USER_AVATAR_DIR = 'profile-uploads'
MAX_IMAGE_BYTES = 8 * 1024 * 1024
TRANSFER_ROLE_LABELS = {
    'admin_general': 'Admin General', 'rrhh': 'RR. HH.', 'personal_rrhh': 'RR. HH.',
    'recursos_humanos': 'RR. HH.', 'admin_sala': 'Admin Sala', 'admin_almacen': 'Admin Almacén',
}
ESSENTIAL_WORKER_COLUMNS = [
    'Nombre', 'Apellido', 'DNI', 'Celular', 'Cumpleaños', 'Fecha ingreso', 'Sede actual',
    'Turno habitual', 'Día descanso', 'Área', 'Puesto/Subárea', 'Cargo principal', 'Estado',
    'Jornada semanal', 'Otros cargos',
]
CONFIDENTIAL_EXCEL_COLUMNS = [
    ('dni', 'DNI'), ('nombre', 'Nombre'), ('apellido', 'Apellido'),
    ('banco', 'Banco'), ('numeroCuenta', 'N.° de cuenta'), ('cci', 'CCI'),
    ('tipoContrato', 'Tipo de contrato'), ('pension', 'Régimen / Pensión'),
    ('sueldo', 'Sueldo / Tarifa'), ('cts', 'CTS'),
    ('direccion', 'Dirección'), ('correoPersonal', 'Correo personal'),
    ('emergenciaNombre', 'Nombre contacto de emergencia'), ('emergenciaParentesco', 'Parentesco'),
    ('emergenciaNumero', 'Celular de emergencia'), ('estadoCivil', 'Estado civil'),
    ('cargaFamiliar', 'Carga familiar / Hijos'), ('tallaUniforme', 'Talla de uniforme'),
    ('gradoProfesional', 'Grado profesional'), ('profesion', 'Profesión'),
    ('institucionEstudios', 'Institución de estudios'),
]


def agenda_document():
    from database import db
    row = db.session.get(AgendaPersistencia, 1)
    return row, json.loads(row.datos_json) if row and row.datos_json else {}


def worker_ficha(worker, create=False):
    """Resolve the explicit agenda identity; never confuse independent primary keys."""
    from database import db, FichaTrabajador
    ficha = None
    if worker.get('usuarioId'):
        ficha = FichaTrabajador.query.filter_by(id_usuario=worker['usuarioId']).first()
    if not ficha and worker.get('dni'):
        ficha = FichaTrabajador.query.filter_by(dni=str(worker['dni'])).first()
    if not ficha and create:
        if not worker.get('dni') or not worker.get('sedeId'):
            raise ValueError('Completa el DNI y la sede del trabajador antes de registrar asistencia.')
        from asistencia_service import normalize_turno_key
        ficha = FichaTrabajador(dni=str(worker['dni']), id_usuario=worker.get('usuarioId'),
            nombres=worker.get('nombre') or '', apellidos=worker.get('apellido') or '',
            id_sede=worker['sedeId'], id_turno=normalize_turno_key(worker.get('turnoId')),
            id_area=worker.get('areaId'), id_subarea=worker.get('subareaId'), estado=worker.get('estado', 'activo'))
        db.session.add(ficha)
        db.session.flush()
    return ficha


def _site_label(data, site_id):
    if site_id in (None, ''):
        return ''
    from database import db
    site = db.session.get(Sede, int(site_id)) if str(site_id).isdigit() else None
    if site:
        return site.nombre_sede or ''
    return next((s.get('nombre', '') for s in (data or {}).get('sedes', []) if str(s.get('id')) == str(site_id)), '')


def _detect_image_extension(header):
    if header[:3] == b'\xff\xd8\xff':
        return '.jpg'
    if header[:8] == b'\x89PNG\r\n\x1a\n':
        return '.png'
    if len(header) >= 12 and header[:4] == b'RIFF' and header[8:12] == b'WEBP':
        return '.webp'
    return None


def _read_image_upload(file_storage):
    if not file_storage or not getattr(file_storage, 'filename', ''):
        raise ValueError('Selecciona una imagen JPG, PNG o WEBP.')
    blob = file_storage.read(MAX_IMAGE_BYTES + 1)
    if not blob:
        raise ValueError('El archivo de imagen está vacío.')
    if len(blob) > MAX_IMAGE_BYTES:
        raise ValueError('La imagen no puede superar 8 MB.')
    extension = _detect_image_extension(blob[:16])
    if not extension:
        raise ValueError('Formato no permitido. Usa una imagen JPG, PNG o WEBP.')
    return blob, extension


def _media_url(endpoint, prefix, filename):
    from flask import url_for
    try:
        from werkzeug.routing import BuildError
    except ImportError:  # pragma: no cover
        BuildError = Exception
    try:
        return url_for(endpoint, filename=filename)
    except BuildError:
        return f'{prefix}/{filename}'


def _worker_photo_url(filename):
    return _media_url('horarios_worker_photo', '/horarios-media/trabajador', filename)


def _user_avatar_url(filename):
    return _media_url('profile_file_view', '/media/profile', filename)


def _store_instance_image(directory_name, blob, extension, url_builder):
    from flask import current_app
    directory = os.path.join(current_app.instance_path, directory_name)
    os.makedirs(directory, exist_ok=True)
    filename = f'{uuid.uuid4().hex}{extension}'
    with open(os.path.join(directory, filename), 'wb') as target:
        target.write(blob)
    return filename, url_builder(filename)


def _role_label_for_user(user_id):
    if not user_id:
        return ''
    from database import db
    actor = db.session.get(Usuario, user_id)
    if not actor:
        return ''
    return TRANSFER_ROLE_LABELS.get(actor.rol_nombre, actor.rol_nombre or '')


def transfer_steps_for_state(estado):
    estado = str(estado or 'Enviada')
    pending = estado in TRANSFER_PENDING_STATES
    observed = estado == 'Observada'
    approved = estado in {'Aprobada', 'En goce', 'Gozada'}
    rejected = estado in {'Rechazada', 'Anulada'}
    return [
        {'key': 'en_proceso', 'label': 'En proceso', 'state': 'current' if (pending and not observed) else 'done'},
        {'key': 'visto', 'label': 'Visto', 'state': 'current' if observed else ('pending' if pending else 'done')},
        {'key': 'resolucion', 'label': 'Aprobado' if approved else ('Rechazado' if rejected else 'Aprobado / Rechazado'),
         'state': 'rejected' if rejected else ('done' if approved else 'pending')},
    ]


def transfer_payload(request, data=None):
    if request is None:
        return None
    if data is None:
        _, data = agenda_document()
    estado = str(request.estado or 'Enviada')
    try:
        stored = json.loads(request.payload_json or '{}')
        stored = stored if isinstance(stored, dict) else {}
    except (TypeError, ValueError):
        stored = {}
    approved = estado in {'Aprobada', 'En goce', 'Gozada'}
    rejected = estado in {'Rechazada', 'Anulada'}
    return {
        'id_solicitud': request.id_solicitud,
        'tipo': 'traslado',
        'estado': estado,
        'resultado': 'aprobado' if approved else 'rechazado' if rejected else 'pendiente',
        'sede_origen_id': request.id_sede_origen,
        'sede_origen': _site_label(data, request.id_sede_origen),
        'sede_destino_id': request.id_sede_destino,
        'sede_destino': _site_label(data, request.id_sede_destino),
        'motivo': request.motivo or '',
        'motivo_resolucion': stored.get('motivo_resolucion', ''),
        'fecha_inicio': request.fecha_inicio.isoformat() if request.fecha_inicio else '',
        'fecha_fin': request.fecha_fin.isoformat() if request.fecha_fin else '',
        'creado_en': request.creado_en.isoformat() if request.creado_en else '',
        'solicitado_por': request.solicitado_por or '',
        'revisado_por': request.revisado_por or '',
        'revisado_rol': _role_label_for_user(request.revisado_por),
        'revisado_en': request.revisado_en.isoformat() if request.revisado_en else '',
        'pasos': transfer_steps_for_state(estado),
    }


def latest_transfer_for_worker(worker, data=None):
    from database import SolicitudLaboral
    ficha = worker_ficha(worker)
    if not ficha:
        return None
    transfers = SolicitudLaboral.query.filter_by(tipo='traslado', id_ficha_solicitante=ficha.id_ficha).order_by(
        SolicitudLaboral.creado_en.desc()).all()
    if not transfers:
        return None
    pending = next((row for row in transfers if row.estado in TRANSFER_PENDING_STATES), None)
    return transfer_payload(pending or transfers[0], data)


def worker_today_status(worker, data):
    from horarios_service import agenda_today, attendance_outcomes
    from database import HorarioPlanificado, SolicitudLaboral
    today = agenda_today()
    iso = today.isoformat()
    assignment = dict(worker)
    for change in sorted(data.get('historial', []), key=lambda c: c.get('fecha', '')):
        if str(change.get('trabajadorId')) == str(worker.get('id')) and change.get('tipo') == 'cambio_permanente' and change.get('fecha', '') <= iso:
            assignment.update(change.get('datoNuevo') or {})
    rest_raw = assignment.get('diaDescanso')
    is_rest = rest_raw not in (None, '') and str(rest_raw).strip().isdigit() and int(rest_raw) == (today.weekday() + 1) % 7
    state = 'descanso' if is_rest else 'trabaja'
    plan = next((p for p in data.get('planificacionDias', []) if str(p.get('trabajadorId')) == str(worker.get('id')) and p.get('fecha') == iso), {})
    if plan and (plan.get('estado') not in {'apoyo', 'vacaciones', 'permiso'} or plan.get('estadoAprobacion') == 'aprobado'):
        state = plan.get('estado') or state
    ficha = worker_ficha(worker)
    if ficha:
        sql_plan = HorarioPlanificado.query.filter_by(id_ficha=ficha.id_ficha, fecha=today).first()
        if sql_plan:
            state = sql_plan.estado
        support = SolicitudLaboral.query.filter_by(tipo='apoyo', estado='Aprobada', id_ficha_solicitante=ficha.id_ficha).filter(
            SolicitudLaboral.fecha_inicio <= today, SolicitudLaboral.fecha_fin >= today).first()
        if support:
            state = 'apoyo'
    real = attendance_outcomes(data, iso, iso).get((str(worker.get('id')), iso))
    registered = bool(real) and real.get('estado') != 'falta'
    if state == 'descanso':
        code, label, color = 'en_descanso', 'En descanso', '#e5ebf1'
    elif state == 'vacaciones':
        code, label, color = 'vacaciones', 'Vacaciones', '#ede9fe'
    elif state == 'permiso':
        code, label, color = 'permiso', 'Permiso', '#dbeafe'
    elif registered:
        code, label, color = 'trabajando', 'Trabajando', '#d8f5e3'
    else:
        code, label, color = 'aun_no_llega', 'Aún no llega', '#fef3c7'
    return {'fecha': iso, 'code': code, 'label': label, 'color': color, 'plan': state, 'marcado': registered}


def _set_transfer_resolution_reason(request, reason):
    try:
        stored = json.loads(request.payload_json or '{}')
        stored = stored if isinstance(stored, dict) else {}
    except (TypeError, ValueError):
        stored = {}
    stored['motivo_resolucion'] = reason
    request.payload_json = json.dumps(stored, ensure_ascii=False)


def format_worker_workbook(workbook):
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter
    import math
    for sheet in workbook:
        sheet.freeze_panes = 'A2'
        for index, column in enumerate(sheet.columns, 1):
            width = min(65, max(14, max(len(str(cell.value or '')) for cell in column) + 4))
            sheet.column_dimensions[get_column_letter(index)].width = width
            for cell in column:
                cell.alignment = Alignment(vertical='center', wrap_text=True)
        for row in sheet:
            lines = max(math.ceil(len(str(c.value or '')) / max(1, sheet.column_dimensions[c.column_letter].width - 3)) for c in row)
            sheet.row_dimensions[row[0].row].height = max(32 if row[0].row == 1 else 20, lines * 16 + 8)
        for cell in sheet[1]:
            cell.font = Font(bold=True, color='F4EEE1')
            cell.fill = PatternFill('solid', fgColor='333333')


def worker_profile(worker_id, user, confidential=False, payload=None):
    from database import db, AgendaAuditoria
    from horarios_service import agenda_today, attendance_outcomes
    row, data = agenda_document()
    worker = next((w for w in data.get('trabajadores', []) if str(w['id']) == str(worker_id)), None)
    if not worker:
        return jsonify(error='not_found', message='Trabajador no encontrado.'), 404
    general = user.rol_nombre in HR_ROLES
    site_admin = user.rol_nombre in SITE_ADMIN_ROLES and str(worker.get('sedeId')) == str(user.id_sede)
    if not general and not site_admin:
        return jsonify(error='forbidden_scope', message='No tienes acceso a este trabajador.'), 403
    if confidential:
        if user.rol_nombre not in SENSITIVE_ROLES:
            return jsonify(error='forbidden', message='Solo Administración General o RR. HH. puede consultar o editar datos confidenciales. Un administrador de sede no tiene acceso.'), 403
        if payload is not None:
            if payload.get('revision') != data.get('_revision', '0'):
                return jsonify(error='conflict', message='La ficha cambió. Recarga antes de guardar.'), 409
            before = {k: worker.get(k, '') for k in CONFIDENTIAL_FIELDS}
            for key in CONFIDENTIAL_FIELDS:
                if key in payload:
                    worker[key] = str(payload[key] or '').strip()
            data['_revision'] = uuid.uuid4().hex
            original = row.datos_json
            changed = db.session.execute(update(AgendaPersistencia).where(AgendaPersistencia.id_agenda == 1, AgendaPersistencia.datos_json == original).values(datos_json=json.dumps(data, ensure_ascii=False)))
            if changed.rowcount != 1:
                db.session.rollback()
                return jsonify(error='conflict'), 409
            # Audit field names only: confidential values stay out of generic logs.
            db.session.add(AgendaAuditoria(id_usuario=user.id_usuario, accion='editar_confidenciales', entidad='trabajador', detalle_json=json.dumps({'trabajadorId': worker_id, 'campos': sorted(k for k in CONFIDENTIAL_FIELDS if before[k] != worker.get(k, ''))})))
            db.session.commit()
        return jsonify(datos={k: worker.get(k, '') for k in CONFIDENTIAL_FIELDS}, revision=data.get('_revision', '0'))
    hidden_fields = CONFIDENTIAL_FIELDS if user.rol_nombre in SENSITIVE_ROLES else SENSITIVE_WORKER_FIELDS
    public = {k: v for k, v in worker.items() if k not in hidden_fields}
    return jsonify(trabajador=public, revision=data.get('_revision', '0'), puede_editar=general,
                   puede_editar_foto_real=user.rol_nombre in REAL_PHOTO_ROLES,
                   puede_asignar=general or site_admin,
                   puede_cambiar_sede_directo=general,
                   puede_solicitar_traslado=site_admin,
                   puede_confidenciales=user.rol_nombre in SENSITIVE_ROLES, hoy=agenda_today().isoformat(),
                   estado_hoy=worker_today_status(worker, data),
                   traslado=latest_transfer_for_worker(worker, data))


def save_worker_real_photo(worker_id, file_storage, revision, user):
    """Foto oficial del trabajador (Perfil real): solo Administración General y RR. HH. exactos."""
    from database import db, AgendaAuditoria
    if user.rol_nombre not in REAL_PHOTO_ROLES:
        return jsonify(error='forbidden', message='Solo Administración General o RR. HH. puede subir o editar la foto real del trabajador.'), 403
    row, data = agenda_document()
    worker = next((w for w in data.get('trabajadores', []) if str(w.get('id')) == str(worker_id)), None)
    if not worker:
        return jsonify(error='not_found', message='Trabajador no encontrado.'), 404
    if revision not in (None, '') and str(revision) != str(data.get('_revision', '0')):
        return jsonify(error='conflict', message='La agenda cambió. Recarga antes de guardar la foto real.'), 409
    if not row:
        return jsonify(error='not_found', message='Agenda no inicializada.'), 404
    try:
        blob, extension = _read_image_upload(file_storage)
    except ValueError as exc:
        return jsonify(error='invalid_file', message=str(exc)), 400
    filename, photo_url = _store_instance_image(WORKER_PHOTO_DIR, blob, extension, _worker_photo_url)
    previous_url = str(worker.get('fotoOficial') or '')
    worker['fotoOficial'] = photo_url
    data['_revision'] = uuid.uuid4().hex
    original = row.datos_json
    changed = db.session.execute(update(AgendaPersistencia).where(
        AgendaPersistencia.id_agenda == 1, AgendaPersistencia.datos_json == original
    ).values(datos_json=json.dumps(data, ensure_ascii=False)))
    if changed.rowcount != 1:
        db.session.rollback()
        try:
            os.remove(os.path.join(current_app_instance_dir(WORKER_PHOTO_DIR), filename))
        except OSError:
            pass
        return jsonify(error='conflict', message='La agenda cambió. Recarga antes de guardar la foto real.'), 409
    db.session.add(AgendaAuditoria(
        id_usuario=user.id_usuario, accion='editar_foto_real', entidad='trabajador',
        detalle_json=json.dumps({'trabajadorId': worker.get('id')}, ensure_ascii=False),
    ))
    db.session.commit()
    if previous_url.startswith('/horarios-media/trabajador/'):
        old_name = previous_url.rsplit('/', 1)[-1]
        if old_name != filename and len(old_name) == 36 and old_name[32] == '.':
            try:
                os.remove(os.path.join(current_app_instance_dir(WORKER_PHOTO_DIR), old_name))
            except OSError:
                pass
    return jsonify(ok=True, revision=data['_revision'], fotoOficial=photo_url, trabajadorId=worker.get('id'))


def current_app_instance_dir(directory_name):
    from flask import current_app
    return os.path.join(current_app.instance_path, directory_name)


def save_worker_assignment(worker_id, payload, user):
    from database import db, AgendaAuditoria
    from horarios_service import validate_planning_changes, agenda_today
    import copy
    general = user.rol_nombre in HR_ROLES
    site_admin = user.rol_nombre in SITE_ADMIN_ROLES
    if not general and not site_admin:
        return jsonify(error='forbidden', message='Solo RR. HH., Administración General o el administrador de la sede puede cambiar la asignación.'), 403
    row, data = agenda_document()
    worker = next((w for w in data.get('trabajadores', []) if str(w['id']) == str(worker_id)), None)
    if not worker:
        return jsonify(error='not_found'), 404
    if not general and str(worker.get('sedeId')) != str(user.id_sede):
        return jsonify(error='forbidden_scope', message='Solo puedes editar trabajadores de tu sede.'), 403
    if payload.get('revision') != data.get('_revision', '0'):
        return jsonify(error='conflict', message='La agenda cambió. Recarga antes de guardar.'), 409
    try:
        current_site = int(worker['sedeId'])
        requested_raw = payload['sedeId'] if general else payload.get('sedeId', current_site)
        requested_site = int(requested_raw) if requested_raw not in (None, '') else current_site
        if not general and requested_site != current_site:
            return request_worker_transfer(worker_id, {**payload, 'sedeId': requested_site}, user)
        if 'turnoId' not in payload or 'diaDescanso' not in payload:
            raise ValueError('Selecciona turno y día de descanso.')
        shift = int(payload['turnoId'])
        rest = int(payload['diaDescanso'])
        day = agenda_today().isoformat() if not general else date.fromisoformat(str(payload.get('fecha'))).isoformat()
        site = requested_site
        if rest not in range(7) or not db.session.get(Sede, site) or not any(str(t['id']) == str(shift) for t in data.get('turnos', [])):
            raise ValueError('Sede, turno o descanso inválidos.')
        from reportes_cierre_service import period_is_closed
        if period_is_closed(site, date.fromisoformat(day)) or period_is_closed(worker['sedeId'], date.fromisoformat(day)):
            return jsonify(error='closed_period', message='El período está cerrado.'), 409
        before = copy.deepcopy(data)
        data.setdefault('historial', []).append({'id': secrets.randbelow(2**52) + 1,
            'tipo': 'cambio_permanente', 'trabajadorId': worker['id'], 'fecha': day,
            'datoNuevo': {'sedeId': site, 'turnoId': shift, 'diaDescanso': rest},
            'motivo': str(payload.get('motivo') or '').strip(), 'usuario': user.id_usuario})
        # La vigencia desde hoy o antes aplica de inmediato en la ficha base del trabajador.
        immediate = day <= agenda_today().isoformat()
        if immediate:
            worker.update({'sedeId': site, 'turnoId': shift, 'diaDescanso': rest})
        validate_planning_changes(before, data, user, payload.get('motivo', ''))
    except (ValueError, TypeError, KeyError) as exc:
        return jsonify(error='invalid_assignment', message=str(exc)), 400
    except PermissionError as exc:
        return jsonify(error='forbidden', message=str(exc)), 403
    data['_revision'] = uuid.uuid4().hex
    original = row.datos_json
    changed = db.session.execute(update(AgendaPersistencia).where(AgendaPersistencia.id_agenda == 1, AgendaPersistencia.datos_json == original).values(datos_json=json.dumps(data, ensure_ascii=False)))
    if changed.rowcount != 1:
        db.session.rollback()
        return jsonify(error='conflict'), 409
    if immediate and site != current_site:
        from database import FichaTrabajador, Usuario
        ficha = worker_ficha(worker)
        if ficha is not None:
            ficha.id_sede = site
        if worker.get('usuarioId'):
            db.session.execute(update(Usuario).where(Usuario.id_usuario == worker['usuarioId']).values(id_sede=site).execution_options(synchronize_session=False))
    db.session.add(AgendaAuditoria(id_usuario=user.id_usuario, accion='asignacion_laboral', entidad='trabajador', detalle_json=json.dumps(data['historial'][-1], ensure_ascii=False)))
    db.session.commit()
    return jsonify(ok=True, revision=data['_revision'], tipo='asignacion', estado_hoy=worker_today_status(worker, data))


def request_worker_transfer(worker_id, payload, user):
    from datetime import datetime, timedelta
    from database import db, SolicitudLaboral
    from horarios_service import agenda_today
    from reportes_cierre_service import period_is_closed
    general = user.rol_nombre in HR_ROLES
    site_admin = user.rol_nombre in SITE_ADMIN_ROLES
    if not general and not site_admin:
        return jsonify(error='forbidden', message='Solo el administrador de la sede o RR. HH. puede solicitar un traslado.'), 403
    row, data = agenda_document()
    worker = next((w for w in data.get('trabajadores', []) if str(w['id']) == str(worker_id)), None)
    if not worker:
        return jsonify(error='not_found', message='Trabajador no encontrado.'), 404
    if not general and str(worker.get('sedeId')) != str(user.id_sede):
        return jsonify(error='forbidden_scope', message='Solo puedes solicitar traslados de trabajadores de tu sede.'), 403
    if payload.get('revision') not in (None, '') and payload.get('revision') != data.get('_revision', '0'):
        return jsonify(error='conflict', message='La agenda cambió. Recarga antes de solicitar el traslado.'), 409
    try:
        origin = int(worker['sedeId'])
        raw_dest = payload.get('sedeId') if payload.get('sedeId') not in (None, '') else payload.get('id_sede_destino')
        dest = int(raw_dest)
    except (TypeError, ValueError, KeyError):
        return jsonify(error='invalid_transfer', message='Selecciona una sede de destino válida.'), 400
    if dest == origin:
        return jsonify(error='invalid_transfer', message='La nueva sede debe ser diferente a la sede actual.'), 400
    if not db.session.get(Sede, dest):
        return jsonify(error='invalid_transfer', message='La sede de destino no existe.'), 400
    motivo = str(payload.get('motivo') or '').strip()
    if not motivo:
        return jsonify(error='invalid_transfer', message='Indica el motivo del traslado.'), 400
    today = agenda_today()
    if period_is_closed(origin, today) or period_is_closed(dest, today):
        return jsonify(error='closed_period', message='El período está cerrado.'), 409
    try:
        ficha = worker_ficha(worker, create=True)
    except ValueError as exc:
        return jsonify(error='invalid_transfer', message=str(exc)), 400
    existing = SolicitudLaboral.query.filter_by(tipo='traslado', id_ficha_solicitante=ficha.id_ficha).filter(
        SolicitudLaboral.estado.in_(TRANSFER_PENDING_STATES)).order_by(SolicitudLaboral.creado_en.desc()).first()
    if existing:
        timeline = transfer_payload(existing, data)
        return jsonify(error='pending_transfer', message='Ya existe una solicitud de traslado en proceso.',
                       solicitud=timeline, traslado=timeline), 409
    request = SolicitudLaboral(
        tipo='traslado',
        id_ficha_solicitante=ficha.id_ficha,
        id_sede_origen=origin,
        id_sede_destino=dest,
        fecha_inicio=today,
        fecha_fin=today,
        id_puesto=ficha.id_subarea,
        payload_json=json.dumps({'trabajadorId': worker['id'], 'sede_origen': origin, 'sede_destino': dest}, ensure_ascii=False),
        estado='Enviada',
        motivo=motivo,
        plazo_respuesta=datetime.utcnow() + timedelta(hours=48),
        solicitado_por=user.id_usuario,
    )
    db.session.add(request)
    db.session.flush()
    from solicitudes_service import add_history, audit, notify, solicitud_json
    add_history(request, user, None, 'Enviada', motivo)
    audit(user, 'crear_traslado', 'solicitud_laboral', request.id_solicitud, None, solicitud_json(request), motivo)
    notify(request, ['solicitante', 'sede_origen', 'sede_destino', 'rrhh'])
    db.session.commit()
    timeline = transfer_payload(request, data)
    return jsonify(ok=True, revision=data.get('_revision', '0'), tipo='traslado', solicitud=timeline, traslado=timeline)


def resolve_transfer_request(request_id, payload, user):
    from datetime import datetime
    import copy
    from database import db, AgendaAuditoria, FichaTrabajador, SolicitudLaboral
    from horarios_service import agenda_today, validate_planning_changes
    from reportes_cierre_service import period_is_closed
    from solicitudes_service import add_history, audit, notify
    if user.rol_nombre not in HR_ROLES:
        return jsonify(error='forbidden', message='Solo RR. HH. o Administración General puede resolver el traslado.'), 403
    try:
        request = db.session.get(SolicitudLaboral, int(request_id))
    except (TypeError, ValueError):
        request = None
    if not request or request.tipo != 'traslado':
        return jsonify(error='not_found', message='Solicitud de traslado no encontrada.'), 404
    action = str(payload.get('accion') or '').strip()
    if action not in {'aprobar', 'rechazar', 'observar'}:
        return jsonify(error='invalid_action', message='Acción inválida.'), 400
    if request.estado not in {'Enviada', 'Observada'}:
        return jsonify(error='invalid_state', message='La solicitud ya fue resuelta.'), 409
    reason = str(payload.get('motivo') or '').strip() or {
        'aprobar': 'Aprobación de traslado de sede.',
        'rechazar': 'Rechazo de traslado de sede.',
        'observar': 'Solicitud de traslado observada.',
    }[action]
    previous = request.estado
    agenda_revision = None
    data = None
    if action == 'observar':
        request.estado = 'Observada'
        request.revisado_por = user.id_usuario
        request.revisado_en = datetime.utcnow()
        _set_transfer_resolution_reason(request, reason)
        add_history(request, user, previous, 'Observada', reason)
        audit(user, 'observar_traslado', 'solicitud_laboral', request.id_solicitud,
              {'estado': previous}, {'estado': 'Observada'}, reason)
        notify(request, ['solicitante', 'sede_origen', 'sede_destino', 'rrhh'])
        db.session.commit()
        _, current_data = agenda_document()
        timeline = transfer_payload(request, current_data)
        return jsonify(ok=True, revision=current_data.get('_revision', '0'), solicitud=timeline, traslado=timeline)
    new_state = 'Aprobada' if action == 'aprobar' else 'Rechazada'
    if action == 'aprobar':
        row, data = agenda_document()
        if row is None:
            return jsonify(error='not_found', message='Agenda no inicializada.'), 404
        ficha = db.session.get(FichaTrabajador, request.id_ficha_solicitante)
        try:
            stored = json.loads(request.payload_json or '{}')
            stored = stored if isinstance(stored, dict) else {}
        except (TypeError, ValueError):
            stored = {}
        worker = None
        worker_id = stored.get('trabajadorId')
        if worker_id not in (None, ''):
            worker = next((w for w in data.get('trabajadores', []) if str(w.get('id')) == str(worker_id)), None)
        if worker is None and ficha is not None:
            if ficha.id_usuario:
                worker = next((w for w in data.get('trabajadores', []) if str(w.get('usuarioId')) == str(ficha.id_usuario)), None)
            if worker is None and ficha.dni:
                worker = next((w for w in data.get('trabajadores', []) if str(w.get('dni')) == str(ficha.dni)), None)
        if worker is None:
            return jsonify(error='worker_not_found', message='El trabajador ya no existe en la agenda.'), 404
        origin, dest = int(request.id_sede_origen), int(request.id_sede_destino or 0)
        current_site = worker.get('sedeId')
        if str(current_site) != str(origin) and str(current_site) != str(dest):
            return jsonify(error='site_mismatch', message='El trabajador ya no pertenece a la sede de origen.'), 409
        if not db.session.get(Sede, dest):
            return jsonify(error='invalid_transfer', message='La sede de destino no existe.'), 400
        today = agenda_today()
        if period_is_closed(origin, today) or period_is_closed(dest, today):
            return jsonify(error='closed_period', message='El período está cerrado.'), 409
        if str(current_site) != str(dest):
            before = copy.deepcopy(data)
            worker['sedeId'] = dest
            data.setdefault('historial', []).append({
                'id': secrets.randbelow(2**52) + 1,
                'tipo': 'cambio_permanente',
                'trabajadorId': worker['id'],
                'fecha': today.isoformat(),
                'datoNuevo': {'sedeId': dest, 'turnoId': worker.get('turnoId'), 'diaDescanso': worker.get('diaDescanso')},
                'motivo': request.motivo or reason,
                'usuario': user.id_usuario,
                'origen': 'traslado',
                'solicitudId': request.id_solicitud,
            })
            try:
                validate_planning_changes(before, data, user, reason)
            except (ValueError, PermissionError) as exc:
                db.session.rollback()
                return jsonify(error='invalid_transfer', message=str(exc)), 400
            data['_revision'] = uuid.uuid4().hex
            agenda_revision = data['_revision']
            original = row.datos_json
            changed = db.session.execute(update(AgendaPersistencia).where(
                AgendaPersistencia.id_agenda == 1, AgendaPersistencia.datos_json == original
            ).values(datos_json=json.dumps(data, ensure_ascii=False)))
            if changed.rowcount != 1:
                db.session.rollback()
                return jsonify(error='conflict', message='La agenda cambió. Reintenta.'), 409
            if ficha is None:
                try:
                    ficha = worker_ficha(worker, create=True)
                except ValueError:
                    ficha = None
            if ficha is not None:
                ficha.id_sede = dest
            if worker.get('usuarioId'):
                db.session.execute(update(Usuario).where(Usuario.id_usuario == worker['usuarioId']).values(id_sede=dest).execution_options(synchronize_session=False))
        request.estado = new_state
        request.revisado_por = user.id_usuario
        request.revisado_en = datetime.utcnow()
        _set_transfer_resolution_reason(request, reason)
        add_history(request, user, previous, new_state, reason)
        audit(user, 'aprobar_traslado', 'solicitud_laboral', request.id_solicitud,
              {'estado': previous, 'sede_origen': origin},
              {'estado': new_state, 'sede_destino': dest, 'trabajadorId': worker.get('id')}, reason)
        db.session.add(AgendaAuditoria(id_usuario=user.id_usuario, accion='aprobar_traslado', entidad='trabajador',
            detalle_json=json.dumps({'trabajadorId': worker.get('id'), 'sedeOrigenId': origin, 'sedeDestinoId': dest, 'solicitudId': request.id_solicitud}, ensure_ascii=False)))
    else:
        request.estado = new_state
        request.revisado_por = user.id_usuario
        request.revisado_en = datetime.utcnow()
        _set_transfer_resolution_reason(request, reason)
        add_history(request, user, previous, new_state, reason)
        audit(user, 'rechazar_traslado', 'solicitud_laboral', request.id_solicitud,
              {'estado': previous}, {'estado': new_state}, reason)
    notify(request, ['solicitante', 'sede_origen', 'sede_destino', 'rrhh'])
    db.session.commit()
    if data is None:
        _, data = agenda_document()
    timeline = transfer_payload(request, data)
    return jsonify(ok=True, revision=agenda_revision or data.get('_revision', '0'), solicitud=timeline, traslado=timeline)


def _calendar_days_for_worker(worker, data, start, end):
    from datetime import timedelta
    from horarios_service import agenda_today, attendance_outcomes
    from database import HorarioPlanificado, SolicitudLaboral
    from asistencia_service import effective_parameters, calculate_hours
    worker_id = worker.get('id')
    actual = attendance_outcomes(data, start.isoformat(), end.isoformat())
    ficha = worker_ficha(worker)
    sql_plans = {p.fecha.isoformat(): p for p in HorarioPlanificado.query.filter_by(id_ficha=ficha.id_ficha).filter(HorarioPlanificado.fecha >= start, HorarioPlanificado.fecha <= end).all()} if ficha else {}
    today = agenda_today().isoformat()
    days = []
    for offset in range((end - start).days + 1):
        day = start + timedelta(days=offset)
        iso = day.isoformat()
        assignment = dict(worker)
        for change in sorted(data.get('historial', []), key=lambda c: c.get('fecha', '')):
            if str(change.get('trabajadorId')) == str(worker_id) and change.get('tipo') == 'cambio_permanente' and change.get('fecha', '') <= iso:
                assignment.update(change.get('datoNuevo') or {})
        plan = next((p for p in data.get('planificacionDias', []) if str(p.get('trabajadorId')) == str(worker_id) and p.get('fecha') == iso), {})
        state = 'descanso' if assignment.get('diaDescanso') is not None and int(assignment['diaDescanso']) == (day.weekday() + 1) % 7 else 'trabaja'
        if plan and (plan.get('estado') not in {'apoyo', 'vacaciones', 'permiso'} or plan.get('estadoAprobacion') == 'aprobado'):
            state = plan['estado']
        shift = next((t for t in data.get('turnos', []) if str(t['id']) == str(plan.get('turnoId') or assignment.get('turnoId'))), {})
        sql = sql_plans.get(iso)
        if sql:
            state = sql.estado
        # Destination support is sourced from approved requests, not pending plans.
        support = SolicitudLaboral.query.filter_by(tipo='apoyo', estado='Aprobada', id_ficha_solicitante=ficha.id_ficha).filter(SolicitudLaboral.fecha_inicio <= day, SolicitudLaboral.fecha_fin >= day).first() if ficha else None
        if support:
            state = 'apoyo'
        real = actual.get((str(worker_id), iso))
        temporal = 'pasado' if iso < today else 'hoy' if iso == today else 'futuro'
        label = {'trabaja': 'Trabajo', 'descanso': 'Descanso', 'vacaciones': 'Vacaciones', 'permiso': 'Permiso', 'doblete': 'Doblete', 'apoyo': 'Apoyo'}.get(state, state)
        hours = ''
        extras = 0
        efectivas = 0
        if temporal != 'futuro':
            if real:
                late = int(real.get('tardanza') or 0)
                tolerance = effective_parameters(assignment['sedeId'], day)['tolerancia_entrada']
                label = {'falta': 'Faltó', 'descanso': 'Descanso', 'incompleto': 'Marca incompleta'}.get(real['estado'], 'Temprano' if late == 0 else 'Tolerancia' if late <= tolerance else 'Tarde')
                if state in {'doblete', 'apoyo'} and real.get('horaEntrada'):
                    label += ' · ' + ('Doblete' if state == 'doblete' else 'Apoyo')
                hours = f"{real.get('horaEntrada') or '—'}–{real.get('horaSalida') or '—'}"
                calculation = calculate_hours(day, assignment['sedeId'], sql.hora_entrada if sql else shift.get('horaInicio'), sql.hora_salida if sql else shift.get('horaFin'), real.get('horaEntrada'), real.get('horaSalida'))
                extras = calculation.get('exceso', {}).get('total', 0)
                efectivas = calculation.get('efectivas', 0)
            elif state not in {'descanso', 'vacaciones', 'permiso'}:
                label = 'Sin marcación' if temporal == 'pasado' else 'En curso · Sin entrada'
        elif state not in {'descanso', 'vacaciones', 'permiso'}:
            hours = f"{sql.hora_entrada if sql else shift.get('horaInicio', '—')}–{sql.hora_salida if sql else shift.get('horaFin', '—')}"
        days.append({'fecha': iso, 'temporal': temporal, 'estado': label, 'plan': state, 'horas': hours,
                     'tardanza': real.get('tardanza', 0) if real else 0, 'extras': extras,
                     'marcado': bool(real), 'efectivas': efectivas, 'turno': shift.get('nombre') or ''})
    return days, today


def worker_calendar(worker_id, args, user):
    permission = worker_profile(worker_id, user)
    if isinstance(permission, tuple):
        return permission
    _, data = agenda_document()
    worker = next(w for w in data.get('trabajadores', []) if str(w['id']) == str(worker_id))
    try:
        start, end = date.fromisoformat(args['desde']), date.fromisoformat(args['hasta'])
        if end < start or (end - start).days > 62:
            raise ValueError
    except (ValueError, TypeError, KeyError):
        return jsonify(error='invalid_range', message='Selecciona un período válido de hasta 63 días.'), 400
    days, today = _calendar_days_for_worker(worker, data, start, end)
    return jsonify(dias=days, hoy=today)


def _shift_token(data, value):
    if value in (None, ''):
        return ''
    raw = str(value).strip()
    for turno in data.get('turnos', []):
        if not isinstance(turno, dict):
            continue
        if str(turno.get('id')) == raw or str(turno.get('id_global') or '').strip().upper() == raw.upper():
            return str(turno.get('id_global') or turno.get('id')).strip().upper()
    return {'1': 'MANANA', '2': 'NOCHE', 'MANANA': 'MANANA', 'MAÑANA': 'MANANA', 'NOCHE': 'NOCHE'}.get(raw.upper(), raw.upper())


def _find_turno(data, value):
    raw = str(value or '').strip()
    if not raw:
        return {}
    for turno in data.get('turnos', []):
        if isinstance(turno, dict) and (str(turno.get('id')) == raw or str(turno.get('id_global') or '').upper() == raw.upper()):
            return turno
    return {}


def _effective_worker_day(worker, data, day):
    """Estado efectivo del trabajador en una fecha, alineado con la Agenda y aprobaciones."""
    from database import HorarioPlanificado, SolicitudLaboral
    iso = day.isoformat()
    wid = str(worker.get('id'))
    assignment = dict(worker)
    changes = sorted((c for c in data.get('historial', []) if isinstance(c, dict) and str(c.get('trabajadorId')) == wid
                      and c.get('tipo') == 'cambio_permanente' and c.get('fecha') and str(c.get('fecha')) <= iso),
                     key=lambda c: str(c.get('fecha')))
    if changes:
        assignment.update({k: v for k, v in (changes[-1].get('datoNuevo') or {}).items() if v not in (None, '')})
    home_site = assignment.get('sedeId')
    work_site = home_site
    turno = assignment.get('turnoId')
    estado = 'trabaja'
    tipo = 'normal'
    doblete = False
    extra_turno = None
    rest = assignment.get('diaDescanso')
    if rest not in (None, '') and str(rest).strip().isdigit() and int(rest) == (day.weekday() + 1) % 7:
        estado = 'descanso'
        tipo = 'descanso'

    def excepcion(tipo_exc):
        return next((e for e in data.get('excepciones', []) if isinstance(e, dict)
                     and str(e.get('trabajadorId')) == wid and e.get('fecha') == iso and e.get('tipo') == tipo_exc), None)

    estado_dia = excepcion('estado_dia')
    if estado_dia:
        estado = estado_dia.get('estado') or estado
        tipo = estado
        work_site = estado_dia.get('sedeId') or work_site
        turno = estado_dia.get('turnoId') or turno
    permiso = None
    if not estado_dia:
        permiso = next((p for p in data.get('permisos', []) if isinstance(p, dict)
                        and str(p.get('trabajadorId')) == wid
                        and str(p.get('fechaInicio') or '') <= iso <= str(p.get('fechaFin') or '')), None)
        if permiso:
            estado = str(permiso.get('tipo') or 'permiso').strip().lower()
            tipo = 'ausencia'
    cambio_descanso = excepcion('cambio_descanso')
    if cambio_descanso:
        estado = 'descanso'
        tipo = 'descanso'
    cambio_turno = excepcion('cambio_turno')
    if cambio_turno:
        turno = cambio_turno.get('turnoId') or turno
        work_site = cambio_turno.get('sedeId') or work_site
        estado = 'trabaja'
        tipo = 'cambio_turno'
    apoyo_exc = excepcion('apoyo')
    if apoyo_exc and apoyo_exc.get('confirmado') is True:
        turno = apoyo_exc.get('turnoId') or turno
        work_site = apoyo_exc.get('sedeId') or work_site
        estado = 'trabaja'
        tipo = 'apoyo'
    doblete_exc = excepcion('doblete')
    if doblete_exc:
        estado = 'trabaja'
        doblete = True
        extra_turno = doblete_exc.get('turnoId')
    plan = next((p for p in data.get('planificacionDias', []) if isinstance(p, dict)
                 and str(p.get('trabajadorId')) == wid and p.get('fecha') == iso), None)
    if plan and (plan.get('estado') not in {'apoyo', 'vacaciones', 'permiso'} or plan.get('estadoAprobacion') == 'aprobado'):
        p_estado = plan.get('estado') or estado
        if p_estado == 'apoyo':
            estado = 'trabaja'
            tipo = 'apoyo'
            work_site = plan.get('sedeDestinoId') or plan.get('sedeId') or work_site
            turno = plan.get('turnoId') or turno
        elif p_estado == 'doblete':
            estado = 'trabaja'
            tipo = 'doblete'
            doblete = True
            work_site = plan.get('sedeId') or work_site
            turno = plan.get('turnoId') or turno
            extra_turno = plan.get('segundoTurnoId') or extra_turno
        else:
            estado = p_estado
            tipo = p_estado
            work_site = plan.get('sedeId') or work_site
            turno = plan.get('turnoId') or turno
            if p_estado != 'trabaja':
                doblete = False
                extra_turno = None
    ficha = worker_ficha(worker)
    if ficha:
        sql_plan = HorarioPlanificado.query.filter_by(id_ficha=ficha.id_ficha, fecha=day).first()
        if sql_plan:
            estado = sql_plan.estado
            if sql_plan.id_turno:
                turno = sql_plan.id_turno
            if sql_plan.id_sede:
                work_site = sql_plan.id_sede
        support = SolicitudLaboral.query.filter_by(tipo='apoyo', estado='Aprobada', id_ficha_solicitante=ficha.id_ficha).filter(
            SolicitudLaboral.fecha_inicio <= day, SolicitudLaboral.fecha_fin >= day).first()
        if support:
            estado = 'trabaja'
            tipo = 'apoyo'
            work_site = support.id_sede_destino or work_site
            try:
                stored = json.loads(support.payload_json or '{}')
            except (TypeError, ValueError):
                stored = {}
            if isinstance(stored, dict) and stored.get('turnoId') not in (None, ''):
                turno = stored.get('turnoId')
    return {'estado': str(estado or '').strip().lower(), 'tipo': tipo, 'home_site': home_site,
            'work_site': work_site, 'turno': turno, 'extra_turno': extra_turno,
            'doblete': doblete, 'permiso': permiso}


def _worker_cargo_match(worker, data, puesto_id, puesto_norm, puesto_nombre):
    cargos_by_id = {str(c.get('id')): c for c in data.get('cargos', []) if isinstance(c, dict)}

    def as_list(value):
        if value in (None, ''):
            return []
        return value if isinstance(value, list) else [value]

    def resolve(value):
        if isinstance(value, dict):
            return value
        found = cargos_by_id.get(str(value))
        return found if found else {'nombre': str(value), 'id': value}

    def matches(item):
        if not isinstance(item, dict):
            return False
        if str(item.get('subareaId')) == str(puesto_id):
            return True
        return bool(puesto_norm) and _normalize_text(item.get('nombre')) == puesto_norm

    principal_items = [resolve(v) for v in as_list(worker.get('cargos'))]
    otros_items = [resolve(v) for v in as_list(worker.get('otrosCargos'))]
    matching_principal = next((c for c in principal_items if matches(c)), None)
    matching_otros = [c for c in otros_items if matches(c)]
    subarea_match = str(worker.get('subareaId')) == str(puesto_id)
    if not (matching_principal or matching_otros or subarea_match):
        return {'compatible': False}
    subareas_by_id = {str(s.get('id')): s.get('nombre') for s in data.get('subareas', []) if isinstance(s, dict)}
    principal_name = next((str(c.get('nombre')) for c in principal_items if c.get('nombre')), '')
    if not principal_name:
        principal_name = subareas_by_id.get(str(worker.get('subareaId')), '') or (puesto_nombre if subarea_match else '')
    otros_names = []
    for cargo in matching_otros:
        name = str(cargo.get('nombre') or '').strip()
        if name and name not in otros_names and _normalize_text(name) != _normalize_text(principal_name):
            otros_names.append(name)
    compatible_names = []
    for cargo in ([matching_principal] if matching_principal else []) + matching_otros:
        name = str((cargo or {}).get('nombre') or '').strip()
        if name and name not in compatible_names:
            compatible_names.append(name)
    if not compatible_names and subarea_match:
        compatible_names.append(puesto_nombre or principal_name)
    return {'compatible': True, 'cargoPrincipal': principal_name, 'otrosCargos': otros_names,
            'cargosCompatibles': compatible_names, 'coincidePrincipal': bool(matching_principal or subarea_match)}


def _candidate_for_target(worker, data, day, target_site_id, puesto_id, puesto_norm, puesto_nombre, target_token):
    if not isinstance(worker, dict) or str(worker.get('estado', 'activo')).strip().lower() != 'activo':
        return None
    cargo_info = _worker_cargo_match(worker, data, puesto_id, puesto_norm, puesto_nombre)
    if not cargo_info.get('compatible'):
        return None
    day_info = _effective_worker_day(worker, data, day)
    home_site = day_info.get('home_site')
    if str(home_site) == str(target_site_id):
        return None
    estado = day_info.get('estado')
    if estado not in {'descanso', 'trabaja'}:
        return None
    if estado == 'descanso':
        code, label = 'en_descanso', 'En descanso hoy'
    else:
        tokens = {_shift_token(data, day_info.get('turno'))}
        if day_info.get('doblete') and day_info.get('extra_turno'):
            tokens.add(_shift_token(data, day_info.get('extra_turno')))
        tokens.discard('')
        if target_token and target_token in tokens:
            return None
        code, label = 'otro_turno', 'Otro turno'
    turno_actual = ''
    if code == 'otro_turno':
        turno_actual = str(_find_turno(data, day_info.get('turno')).get('nombre') or '')
    nombre = str(worker.get('nombre') or '').strip()
    apellido = str(worker.get('apellido') or '').strip()
    return {
        'id': worker.get('id'), 'trabajadorId': worker.get('id'),
        'nombre': nombre, 'apellido': apellido, 'nombreCompleto': ' '.join(filter(None, [nombre, apellido])),
        'dni': worker.get('dni') or '', 'fotoOficial': worker.get('fotoOficial') or '',
        'sedeOrigenId': home_site, 'sedeOrigen': _site_label(data, home_site),
        'cargoPrincipal': cargo_info['cargoPrincipal'], 'otrosCargos': cargo_info['otrosCargos'],
        'cargosCompatibles': cargo_info['cargosCompatibles'], 'coincidePrincipal': cargo_info['coincidePrincipal'],
        'disponibilidad': {'code': code, 'label': label},
        'disponibilidadCodigo': code, 'disponibilidadLabel': label, 'turnoActual': turno_actual,
        'estadoDia': estado,
    }


def _parse_positive_int(value):
    if value in (None, '') or isinstance(value, bool):
        return None
    try:
        parsed = int(str(value).strip())
    except (TypeError, ValueError):
        return None
    return parsed


def cubrir_falta_candidates(args, user):
    if hasattr(user, 'can_view') and not user.can_view('horarios'):
        return jsonify(error='forbidden', message='No tienes permiso para consultar cobertura de personal.'), 403
    try:
        day = date.fromisoformat(str(args.get('fecha') or '').strip())
    except (TypeError, ValueError):
        return jsonify(error='invalid_payload', message='Selecciona una fecha válida.'), 400
    puesto_id = _parse_positive_int(args.get('puestoId') or args.get('puesto') or args.get('puesto_id'))
    sede_id = _parse_positive_int(args.get('sedeId') or args.get('sede') or args.get('sede_id'))
    turno_id = _parse_positive_int(args.get('turnoId') if args.get('turnoId') not in (None, '') else args.get('turno'))
    if not puesto_id or not sede_id or not turno_id:
        return jsonify(error='invalid_payload', message='Indica puesto, sede y turno válidos.'), 400
    deficit = _parse_positive_int(args.get('deficit')) or 0
    _, data = agenda_document()
    subarea = next((s for s in data.get('subareas', []) if isinstance(s, dict) and str(s.get('id')) == str(puesto_id)), None)
    if subarea is None:
        from database import db, Subarea
        sql_subarea = db.session.get(Subarea, puesto_id)
        subarea = {'id': sql_subarea.id_subarea, 'nombre': sql_subarea.nombre_subarea} if sql_subarea else None
    puesto_nombre = str((subarea or {}).get('nombre') or f'Puesto {puesto_id}')
    puesto_norm = _normalize_text(puesto_nombre)
    target_turno = _find_turno(data, turno_id)
    target_token = _shift_token(data, turno_id)
    candidates = []
    for worker in data.get('trabajadores', []):
        candidate = _candidate_for_target(worker, data, day, sede_id, puesto_id, puesto_norm, puesto_nombre, target_token)
        if candidate:
            candidates.append(candidate)
    candidates.sort(key=lambda c: (0 if c.get('disponibilidadCodigo') == 'en_descanso' else 1,
                                   c.get('nombre', '').lower(), c.get('apellido', '').lower()))
    for candidate in candidates:
        candidate.pop('estadoDia', None)
    return jsonify(ok=True, puesto={'id': puesto_id, 'nombre': puesto_nombre},
                   sede={'id': sede_id, 'nombre': _site_label(data, sede_id)},
                   turno={'id': turno_id, 'nombre': target_turno.get('nombre') or str(turno_id),
                          'horaInicio': target_turno.get('horaInicio') or '', 'horaFin': target_turno.get('horaFin') or ''},
                   fecha=day.isoformat(), deficit=deficit, candidatos=candidates, total=len(candidates),
                   revision=data.get('_revision', '0'))


def request_support_from_candidate(payload, user):
    from datetime import datetime, timedelta
    from database import db, Sede, Subarea, SolicitudLaboral
    if hasattr(user, 'can_view') and not user.can_view('horarios'):
        return jsonify(error='forbidden', message='No tienes permiso para solicitar apoyo de personal.'), 403
    payload = payload if isinstance(payload, dict) else {}
    try:
        day = date.fromisoformat(str(payload.get('fecha') or '').strip())
    except (TypeError, ValueError):
        return jsonify(error='invalid_payload', message='Selecciona una fecha válida.'), 400
    worker_id = payload.get('trabajadorId') if payload.get('trabajadorId') not in (None, '') else (
        payload.get('candidatoId') if payload.get('candidatoId') not in (None, '') else payload.get('workerId'))
    puesto_id = _parse_positive_int(payload.get('puestoId') or payload.get('puesto') or payload.get('puesto_id'))
    sede_id = _parse_positive_int(payload.get('sedeId') or payload.get('sedeDestinoId') or payload.get('sede_id'))
    turno_id = _parse_positive_int(payload.get('turnoId') if payload.get('turnoId') not in (None, '') else payload.get('turno'))
    if worker_id in (None, '') or not puesto_id or not sede_id or not turno_id:
        return jsonify(error='invalid_payload', message='Faltan datos del trabajador, puesto, sede o turno.'), 400
    deficit = _parse_positive_int(payload.get('deficit')) or 0
    row, data = agenda_document()
    worker = next((w for w in data.get('trabajadores', []) if isinstance(w, dict) and str(w.get('id')) == str(worker_id)), None)
    if not worker:
        return jsonify(error='not_found', message='Trabajador candidato no encontrado.'), 404
    if not db.session.get(Sede, sede_id):
        return jsonify(error='invalid_payload', message='La sede de destino no existe.'), 400
    subarea = next((s for s in data.get('subareas', []) if isinstance(s, dict) and str(s.get('id')) == str(puesto_id)), None)
    sql_subarea = db.session.get(Subarea, puesto_id)
    if subarea is None and sql_subarea is None:
        return jsonify(error='invalid_payload', message='El puesto seleccionado no existe.'), 400
    puesto_nombre = str((subarea or {}).get('nombre') or (sql_subarea.nombre_subarea if sql_subarea else f'Puesto {puesto_id}'))
    puesto_norm = _normalize_text(puesto_nombre)
    target_turno = _find_turno(data, turno_id)
    target_token = _shift_token(data, turno_id)
    candidate = _candidate_for_target(worker, data, day, sede_id, puesto_id, puesto_norm, puesto_nombre, target_token)
    if not candidate:
        return jsonify(error='not_available', message='El trabajador ya no está disponible o no es compatible con el puesto.'), 409
    origin = _parse_positive_int(candidate.get('sedeOrigenId'))
    if not origin or not db.session.get(Sede, origin):
        return jsonify(error='invalid_payload', message='La sede de origen del trabajador no es válida.'), 400
    if payload.get('revision') not in (None, '') and str(payload.get('revision')) != str(data.get('_revision', '0')):
        return jsonify(error='conflict', message='La agenda cambió. Recarga antes de solicitar el apoyo.'), 409
    try:
        ficha = worker_ficha(worker, create=True)
    except ValueError as exc:
        return jsonify(error='invalid_payload', message=str(exc)), 400
    existing = SolicitudLaboral.query.filter_by(
        tipo='apoyo', id_ficha_solicitante=ficha.id_ficha, id_sede_destino=sede_id
    ).filter(
        SolicitudLaboral.estado.in_(TRANSFER_PENDING_STATES),
        SolicitudLaboral.fecha_inicio <= day, SolicitudLaboral.fecha_fin >= day
    ).first()
    if existing:
        from solicitudes_service import solicitud_json
        return jsonify(error='pending_support', message='Ya existe una solicitud de apoyo pendiente para este trabajador en esa fecha.',
                       solicitud=solicitud_json(existing)), 409
    turno_nombre = str(target_turno.get('nombre') or turno_id)
    sede_destino_nombre = _site_label(data, sede_id)
    motivo = str(payload.get('motivo') or '').strip() or f"Cubrir falta de {puesto_nombre} en {sede_destino_nombre} ({day.isoformat()})"
    stored = {
        'origen': 'cubrir_falta', 'trabajadorId': worker.get('id'),
        'trabajador': candidate.get('nombreCompleto'), 'fotoOficial': candidate.get('fotoOficial'),
        'puestoId': puesto_id, 'puesto': puesto_nombre,
        'sedeOrigenId': origin, 'sedeDestinoId': sede_id,
        'turnoId': turno_id, 'turno': turno_nombre, 'fecha': day.isoformat(),
        'disponibilidad': candidate.get('disponibilidad'), 'deficit': deficit,
        'cargoPrincipal': candidate.get('cargoPrincipal'), 'otrosCargos': candidate.get('otrosCargos'),
    }
    request = SolicitudLaboral(
        tipo='apoyo', id_ficha_solicitante=ficha.id_ficha,
        id_sede_origen=origin, id_sede_destino=sede_id,
        fecha_inicio=day, fecha_fin=day,
        hora_entrada=(str(target_turno.get('horaInicio')).strip() or None) if target_turno.get('horaInicio') else None,
        hora_salida=(str(target_turno.get('horaFin')).strip() or None) if target_turno.get('horaFin') else None,
        id_puesto=puesto_id if sql_subarea else None,
        payload_json=json.dumps(stored, ensure_ascii=False),
        estado='Enviada', motivo=motivo,
        plazo_respuesta=datetime.utcnow() + timedelta(hours=48),
        solicitado_por=user.id_usuario,
    )
    db.session.add(request)
    db.session.flush()
    from solicitudes_service import add_history, audit, notify, solicitud_json
    add_history(request, user, None, 'Enviada', motivo)
    audit(user, 'crear_apoyo_cobertura', 'solicitud_laboral', request.id_solicitud, None, solicitud_json(request), motivo)
    notify(request, ['solicitante', 'sede_origen', 'sede_destino', 'rrhh'])
    db.session.commit()
    return jsonify(ok=True, revision=data.get('_revision', '0'), tipo='apoyo', estado=request.estado,
                   solicitud=solicitud_json(request))


def _worker_for_user(data, user):
    workers = data.get('trabajadores', []) if isinstance(data, dict) else []
    worker = next((w for w in workers if isinstance(w, dict) and str(w.get('usuarioId')) == str(user.id_usuario)), None)
    if worker is None:
        dni = str(getattr(user, 'dni', '') or '').strip()
        if dni:
            worker = next((w for w in workers if isinstance(w, dict) and str(w.get('dni') or '').strip() == dni and not w.get('usuarioId')), None)
    return worker


def _initials_from_names(*values):
    parts = []
    for value in values:
        for token in str(value or '').strip().split():
            if token:
                parts.append(token[0].upper())
    return ''.join(parts[:2]) or '?'


def _dia_descanso_label(value):
    if value in (None, ''):
        return ''
    text = str(value).strip()
    if text.isdigit():
        return {0: 'Domingo', 1: 'Lunes', 2: 'Martes', 3: 'Miércoles', 4: 'Jueves', 5: 'Viernes', 6: 'Sábado'}.get(int(text), '')
    return text


def mi_cuenta(user):
    from database import db, Area, Subarea
    from horarios_service import agenda_today
    _, data = agenda_document()
    worker = _worker_for_user(data, user)
    nombre_completo = str(getattr(user, 'nombre_completo', '') or '').strip() or ' '.join(
        filter(None, [getattr(user, 'nombres', ''), getattr(user, 'apellidos', '')])
    ).strip()
    cuenta = {
        'id_usuario': user.id_usuario,
        'username': getattr(user, 'username', '') or '',
        'nombre_completo': nombre_completo,
        'nombres': getattr(user, 'nombres', '') or '',
        'apellidos': getattr(user, 'apellidos', '') or '',
        'dni': getattr(user, 'dni', '') or '',
        'email': getattr(user, 'email', '') or '',
        'rol': user.rol_nombre or '',
        'rol_label': TRANSFER_ROLE_LABELS.get(user.rol_nombre, (user.rol_nombre or '').replace('_', ' ').title()),
        'foto_perfil_url': getattr(user, 'foto_perfil_url', '') or '',
        'iniciales': _initials_from_names(getattr(user, 'nombres', '') or nombre_completo, getattr(user, 'apellidos', '')),
    }
    perfil_real = None
    kpis = {'asistencias': 0, 'tardanzas': 0, 'descansos': 0}
    today = agenda_today()
    if worker:
        areas = {str(a.get('id')): a.get('nombre', '') for a in data.get('areas', []) if isinstance(a, dict)}
        subareas = {str(s.get('id')): s.get('nombre', '') for s in data.get('subareas', []) if isinstance(s, dict)}
        cargos = {str(c.get('id')): c.get('nombre', '') for c in data.get('cargos', []) if isinstance(c, dict)}
        area_nombre = areas.get(str(worker.get('areaId')), '')
        if not area_nombre and str(worker.get('areaId') or '').isdigit():
            area_row = db.session.get(Area, int(worker['areaId']))
            area_nombre = area_row.nombre_area if area_row else ''
        puesto_nombre = subareas.get(str(worker.get('subareaId')), '')
        if not puesto_nombre and str(worker.get('subareaId') or '').isdigit():
            subarea_row = db.session.get(Subarea, int(worker['subareaId']))
            puesto_nombre = subarea_row.nombre_subarea if subarea_row else ''
        principal_ids = worker.get('cargos') if isinstance(worker.get('cargos'), list) else ([worker.get('cargos')] if worker.get('cargos') not in (None, '') else [])
        otros_ids = worker.get('otrosCargos') if isinstance(worker.get('otrosCargos'), list) else ([worker.get('otrosCargos')] if worker.get('otrosCargos') not in (None, '') else [])
        principal_names = [cargos[str(cid)] for cid in principal_ids if cargos.get(str(cid))]
        otros_names = [cargos[str(cid)] for cid in otros_ids if cargos.get(str(cid)) and cargos.get(str(cid)) not in principal_names]
        turno = _find_turno(data, worker.get('turnoId'))
        perfil_real = {
            'trabajadorId': worker.get('id'),
            'nombre': worker.get('nombre') or '',
            'apellido': worker.get('apellido') or '',
            'nombreCompleto': ' '.join(filter(None, [worker.get('nombre'), worker.get('apellido')])),
            'dni': worker.get('dni') or '',
            'fotoOficial': worker.get('fotoOficial') or '',
            'sedeId': worker.get('sedeId'),
            'sede': _site_label(data, worker.get('sedeId')),
            'areaId': worker.get('areaId'),
            'area': area_nombre,
            'puesto': puesto_nombre,
            'cargoPrincipal': principal_names[0] if principal_names else puesto_nombre,
            'otrosCargos': otros_names,
            'cargo': ', '.join([n for n in [principal_names[0] if principal_names else puesto_nombre, *otros_names] if n]),
            'turnoId': worker.get('turnoId'),
            'turno': turno.get('nombre') or '',
            'diaDescanso': worker.get('diaDescanso'),
            'diaDescansoLabel': _dia_descanso_label(worker.get('diaDescanso')),
            'fechaIngreso': worker.get('fechaIngreso') or '',
            'iniciales': _initials_from_names(worker.get('nombre'), worker.get('apellido')),
        }
        month_start = today.replace(day=1)
        days, _ = _calendar_days_for_worker(worker, data, month_start, today)
        kpis = {
            'asistencias': sum(1 for d in days if d.get('marcado') and not str(d.get('estado') or '').startswith(('Faltó', 'Descanso'))),
            'tardanzas': sum(1 for d in days if 'Tarde' in str(d.get('estado') or '')),
            'descansos': sum(1 for d in days if d.get('plan') == 'descanso'),
        }
    return jsonify(cuenta=cuenta, perfil_real=perfil_real, kpis=kpis, solo_lectura=True,
                   revision=data.get('_revision', '0'), hoy=today.isoformat())


def mi_cuenta_calendar(user, args):
    _, data = agenda_document()
    worker = _worker_for_user(data, user)
    if not worker:
        return jsonify(error='not_found', message='Tu cuenta no tiene una ficha de trabajador vinculada.'), 404
    try:
        start, end = date.fromisoformat(args['desde']), date.fromisoformat(args['hasta'])
        if end < start or (end - start).days > 62:
            raise ValueError
    except (ValueError, TypeError, KeyError):
        return jsonify(error='invalid_range', message='Selecciona un período válido de hasta 63 días.'), 400
    days, today = _calendar_days_for_worker(worker, data, start, end)
    return jsonify(dias=days, hoy=today, solo_lectura=True)


def update_user_avatar(file_storage, user):
    from database import db
    try:
        blob, extension = _read_image_upload(file_storage)
    except ValueError as exc:
        return jsonify(error='invalid_file', message=str(exc)), 400
    _, photo_url = _store_instance_image(USER_AVATAR_DIR, blob, extension, _user_avatar_url)
    db.session.execute(update(Usuario).where(Usuario.id_usuario == user.id_usuario).values(foto_perfil_url=photo_url))
    db.session.commit()
    return jsonify(ok=True, foto_perfil_url=photo_url,
                   message='Foto de perfil de usuario actualizada. Tu foto real de RR. HH. no fue modificada.')


def change_user_password(payload, user):
    from werkzeug.security import check_password_hash, generate_password_hash
    from user_management import valid_password
    from database import db
    payload = payload if isinstance(payload, dict) else {}

    def pick(*keys):
        for key in keys:
            if key in payload and payload.get(key) is not None:
                return str(payload.get(key) or '')
        return ''

    actual = pick('actual', 'current_password', 'password_actual')
    nueva = pick('nueva', 'new_password', 'nueva_password')
    confirmacion = pick('confirmacion', 'confirm_password', 'confirmacion_password')
    stored_hash = str(user.password_hash or '')
    current_ok = bool(actual) and (check_password_hash(stored_hash, actual) or stored_hash == actual)
    if not current_ok:
        return jsonify(error='invalid_password', message='La contraseña actual no coincide.'), 400
    if not nueva:
        return jsonify(error='invalid_password', message='Ingresa la nueva contraseña.'), 400
    if confirmacion != nueva:
        return jsonify(error='invalid_password', message='La confirmación de contraseña no coincide.'), 400
    if not valid_password(nueva):
        return jsonify(error='weak_password', message='La contraseña debe tener al menos 8 caracteres e incluir letras y números.'), 400
    db.session.execute(update(Usuario).where(Usuario.id_usuario == user.id_usuario).values(
        password_hash=generate_password_hash(nueva)
    ))
    db.session.commit()
    return jsonify(ok=True, message='Contraseña actualizada correctamente.')


def import_workers_upsert(file_storage, revision, user, dias_map):
    """Importa trabajadores haciendo upsert por DNI con reporte detallado por fila."""
    import openpyxl
    from catalog_sync_service import ensure_role_catalog
    from horarios_service import guardar_agenda
    from user_management import canonical_shifts
    from database import db

    if not file_storage:
        return jsonify({'error': 'missing_file', 'message': 'Selecciona un archivo Excel.'}), 400
    try:
        workbook = openpyxl.load_workbook(file_storage, read_only=True, data_only=True)
        worksheet = workbook.active
        rows = list(worksheet.iter_rows(values_only=True))
    except Exception as exc:
        return jsonify({'error': 'invalid_file', 'message': f'No se pudo leer el archivo Excel: {exc}'}), 400
    if not rows:
        return jsonify({'error': 'empty_file', 'message': 'El archivo está vacío.'}), 400

    header_aliases = {
        'nombre': 'nombre',
        'nombres': 'nombre',
        'apellido': 'apellido',
        'apellidos': 'apellido',
        'dni': 'dni',
        'documento': 'dni',
        'telefono': 'telefono',
        'celular': 'telefono',
        'numero de celular': 'telefono',
        'fecha nacimiento': 'fechaNacimiento',
        'fecha de nacimiento': 'fechaNacimiento',
        'cumpleanos': 'fechaNacimiento',
        'fecha cumpleanos': 'fechaNacimiento',
        'fecha ingreso': 'fechaIngreso',
        'fecha de ingreso': 'fechaIngreso',
        'direccion': 'direccion',
        'emergencia': 'emergenciaNumero',
        'contacto emergencia': 'emergenciaNumero',
        'grado profesional': 'gradoProfesional',
        'profesion': 'profesion',
        'institucion de estudios': 'institucionEstudios',
        'institucion': 'institucionEstudios',
        'area': 'area',
        'subarea': 'subarea',
        'puesto': 'subarea',
        'puesto subarea': 'subarea',
        'subarea puesto': 'subarea',
        'cargo principal': 'cargoPrincipal',
        'cargo': 'cargoPrincipal',
        'otros cargos': 'otrosCargos',
        'sede': 'sede',
        'sede actual': 'sede',
        'turno': 'turno',
        'turno habitual': 'turno',
        'dia descanso': 'diaDescanso',
        'dia de descanso': 'diaDescanso',
        'descanso': 'diaDescanso',
        'jornada semanal': 'jornadaSemanalHoras',
        'jornada semanal pactada': 'jornadaSemanalHoras',
        'jornada semanal horas': 'jornadaSemanalHoras',
        'horas semanales': 'jornadaSemanalHoras',
        'estado': 'estado',
    }
    headers = [_normalize_text(v) for v in rows[0]]
    col_map = {index: header_aliases[h] for index, h in enumerate(headers) if h in header_aliases}
    if 'dni' not in col_map.values():
        return jsonify({'error': 'missing_dni_column', 'message': 'El Excel debe incluir la columna DNI.'}), 400

    registro_pre = db.session.get(AgendaPersistencia, 1)
    payload_pre = json.loads(registro_pre.datos_json) if registro_pre and registro_pre.datos_json else {}
    rev_pre = str(payload_pre.get('_revision', '0'))
    if revision not in (None, '') and str(revision) != rev_pre:
        return jsonify({'error': 'conflict', 'message': 'La agenda cambió. Recarga antes de importar.'}), 409

    registro = db.session.get(AgendaPersistencia, 1)
    payload = json.loads(registro.datos_json) if registro and registro.datos_json else {}
    workers = [dict(item) for item in payload.get('trabajadores', []) if isinstance(item, dict)]
    existing_by_dni = {}
    for w in workers:
        dni_key = str(w.get('dni') or '').strip()
        if dni_key:
            existing_by_dni[dni_key] = w

    sedes_map = {str(s.nombre_sede).strip(): s.id_sede for s in Sede.query.all()}
    turnos_validos = [t for t in canonical_shifts() if t.id_turno != 'NA']
    turnos_map = {}
    for turno in turnos_validos:
        tid = 1 if turno.id_turno == 'MANANA' else 2 if turno.id_turno == 'NOCHE' else 1000 + sum((idx + 1) * ord(ch) for idx, ch in enumerate(turno.id_turno)) % 8000
        turnos_map[str(turno.nombre_turno).strip()] = tid
        turnos_map[str(turno.id_turno).strip()] = tid
    for t in payload.get('turnos', []):
        if isinstance(t, dict) and t.get('id') is not None:
            turnos_map.setdefault(str(t.get('nombre')).strip(), t['id'])
            if t.get('id_global'):
                turnos_map.setdefault(str(t.get('id_global')).strip(), t['id'])

    areas_sql = Area.query.all()
    areas_map = {str(a.nombre_area).strip(): a.id_area for a in areas_sql}
    for a in payload.get('areas', []):
        if isinstance(a, dict) and a.get('id') is not None:
            areas_map.setdefault(str(a.get('nombre')).strip(), a['id'])

    subareas_sql = Subarea.query.all()
    subareas_by_name = {}
    for sa in subareas_sql:
        key = str(sa.nombre_subarea).strip()
        subareas_by_name.setdefault(key, []).append({'id': sa.id_subarea, 'areaId': sa.id_area, 'nombre': sa.nombre_subarea})
    for sa in payload.get('subareas', []):
        if isinstance(sa, dict) and sa.get('id') is not None:
            key = str(sa.get('nombre')).strip()
            lst = subareas_by_name.setdefault(key, [])
            if not any(int(item['id']) == int(sa['id']) for item in lst):
                lst.append({'id': sa['id'], 'areaId': sa.get('areaId'), 'nombre': sa.get('nombre')})

    cargos_list = [c for c in payload.get('cargos', []) if isinstance(c, dict)]
    cargos_map = {str(c.get('nombre')).strip(): c.get('id') for c in cargos_list if c.get('id') is not None}

    dias_lookup = {str(nombre).strip(): day for day, nombre in dias_map.items()}
    for day in dias_map:
        dias_lookup[str(day)] = day

    estados_validos = {'activo', 'inactivo', 'cesado', 'vacaciones'}

    creados = 0
    actualizados = 0
    errores = []
    seen_dni = set()
    total_filas = 0

    for row_index, raw_row in enumerate(rows[1:], start=2):
        if not raw_row or all(v is None or str(v).strip() == '' for v in raw_row):
            continue
        total_filas += 1
        item = {}
        for col_idx, field in col_map.items():
            item[field] = raw_row[col_idx] if col_idx < len(raw_row) else None

        dni = str(item.get('dni') if item.get('dni') is not None else '').strip()
        if dni.endswith('.0') and dni[:-2].isdigit():
            dni = dni[:-2]
        nombre = str(item.get('nombre') or '').strip()
        apellido = str(item.get('apellido') or '').strip()
        etiqueta_nombre = f'{nombre} {apellido}'.strip()

        def add_error(motivo, columna='Fila'):
            errores.append({'fila': row_index, 'columna': columna, 'dni': dni or '—', 'nombre': etiqueta_nombre or '—', 'motivo': motivo})

        if not dni:
            add_error('DNI vacío (identificador único obligatorio).', 'DNI')
            continue
        if dni in seen_dni:
            add_error('DNI duplicado dentro del mismo archivo.', 'DNI')
            continue
        existing = existing_by_dni.get(dni)
        restricted_scope = user.rol_nombre not in SENSITIVE_ROLES
        if restricted_scope and existing is not None and str(existing.get('sedeId')) != str(user.id_sede):
            add_error('El trabajador pertenece a otra sede. Solo puedes importar trabajadores de tu sede.', 'Sede actual')
            continue
        if existing is None and (not nombre or not apellido):
            add_error('Nombre y apellido son obligatorios para crear un trabajador nuevo.', 'Nombre / Apellido')
            continue

        row_errors = []
        area_id = None
        area_raw = str(item.get('area') or '').strip()
        if area_raw:
            area_id = areas_map.get(str(area_raw).strip())
            if area_id is None:
                row_errors.append(('Área', f"Área inválida: '{area_raw}'."))

        effective_area_id = area_id if area_id is not None else (existing.get('areaId') if existing else None)
        subarea_id = None
        subarea_raw = str(item.get('subarea') or '').strip()
        if subarea_raw:
            matches = subareas_by_name.get(str(subarea_raw).strip(), [])
            if not matches:
                row_errors.append(('Puesto/Subárea', f"Subárea / Puesto inválido: '{subarea_raw}'."))
            elif effective_area_id is not None:
                same_area = [m for m in matches if m.get('areaId') is not None and int(m['areaId']) == int(effective_area_id)]
                if not same_area:
                    row_errors.append(('Puesto/Subárea', f"La subárea / puesto '{subarea_raw}' no pertenece al área indicada."))
                else:
                    subarea_id = same_area[0]['id']
            else:
                subarea_id = matches[0]['id']

        sede_id = None
        sede_raw = str(item.get('sede') or '').strip()
        if sede_raw:
            sede_id = sedes_map.get(str(sede_raw).strip())
            if sede_id is None:
                row_errors.append(('Sede actual', f"Sede inválida: '{sede_raw}'."))
            elif restricted_scope and str(sede_id) != str(user.id_sede):
                row_errors.append(('Sede actual', f"Solo puede importar trabajadores de su sede: '{sede_raw}' no corresponde."))
        elif restricted_scope:
            sede_id = user.id_sede

        turno_id = None
        turno_raw = str(item.get('turno') or '').strip()
        if turno_raw:
            turno_id = turnos_map.get(str(turno_raw).strip())
            if turno_id is None:
                row_errors.append(('Turno habitual', f"Turno inválido: '{turno_raw}'."))

        cargo_principal_id = None
        cargo_raw = str(item.get('cargoPrincipal') or '').strip()
        if cargo_raw:
            cargo_principal_id = cargos_map.get(str(cargo_raw).strip())
            if cargo_principal_id is None:
                row_errors.append(('Cargo principal', f"Cargo principal inválido: '{cargo_raw}'."))
        elif existing is None and not cargos_list:
            cargo_principal_id = None

        otros_cargos_ids = None
        otros_raw = str(item.get('otrosCargos') or '').strip()
        if otros_raw:
            otros_names = [p.strip() for p in otros_raw.split(';') if p.strip()]
            otros_cargos_ids = []
            for o_name in otros_names:
                cid = cargos_map.get(str(o_name).strip())
                if cid is None:
                    row_errors.append(('Otros cargos', f"Otro cargo inválido: '{o_name}'."))
                elif cid != cargo_principal_id and cid not in otros_cargos_ids:
                    otros_cargos_ids.append(cid)

        dia_descanso = None
        descanso_raw = str(item.get('diaDescanso') if item.get('diaDescanso') is not None else '').strip()
        if descanso_raw and _normalize_text(descanso_raw) not in {'sin asignar', 'none', 'na'}:
            dia_descanso = dias_lookup.get(descanso_raw)
            if dia_descanso is None:
                row_errors.append(('Día descanso', f"Día de descanso inválido: '{descanso_raw}'."))

        estado_val = None
        estado_raw = _normalize_text(item.get('estado'))
        if estado_raw:
            if estado_raw not in estados_validos:
                row_errors.append(('Estado', f"Estado inválido: '{item.get('estado')}'. Usa Activo, Cesado, Vacaciones o Inactivo."))
            else:
                estado_val = estado_raw

        jornada_val = None
        jornada_raw = item.get('jornadaSemanalHoras')
        if jornada_raw is not None and str(jornada_raw).strip() != '':
            try:
                jornada_num = float(jornada_raw) if isinstance(jornada_raw, (int, float)) else float(str(jornada_raw).strip().replace(',', '.'))
            except (TypeError, ValueError):
                row_errors.append(('Jornada semanal', f"Jornada semanal inválida: '{jornada_raw}'."))
            else:
                if 0 < jornada_num <= 168:
                    jornada_val = int(jornada_num) if jornada_num.is_integer() else jornada_num
                else:
                    row_errors.append(('Jornada semanal', f"Jornada semanal inválida: '{jornada_raw}'. Usa horas entre 1 y 168."))

        if row_errors:
            columnas = []
            for columna, _ in row_errors:
                if columna not in columnas:
                    columnas.append(columna)
            add_error(' '.join(motivo for _, motivo in row_errors), ' · '.join(columnas))
            continue

        seen_dni.add(dni)
        is_new = existing is None
        worker = {'id': secrets.randbelow(2**52) + 1, 'cargos': [], 'otrosCargos': [], 'estado': 'activo'} if is_new else existing
        worker['dni'] = dni
        if nombre:
            worker['nombre'] = nombre
        if apellido:
            worker['apellido'] = apellido
        for key in ('telefono', 'direccion', 'emergenciaNumero', 'gradoProfesional', 'profesion', 'institucionEstudios'):
            val = item.get(key)
            if val is not None and str(val).strip() != '':
                worker[key] = str(val).strip()
        for date_key in ('fechaNacimiento', 'fechaIngreso'):
            val = _format_excel_date(item.get(date_key))
            if val:
                worker[date_key] = val
        if sede_id is not None:
            worker['sedeId'] = sede_id
        if turno_id is not None:
            worker['turnoId'] = turno_id
        if area_id is not None:
            worker['areaId'] = area_id
        if subarea_id is not None:
            worker['subareaId'] = subarea_id
        if cargo_principal_id is not None:
            worker['cargos'] = [cargo_principal_id]
        if otros_cargos_ids is not None:
            worker['otrosCargos'] = otros_cargos_ids
        if dia_descanso is not None:
            worker['diaDescanso'] = dia_descanso
        if jornada_val is not None:
            worker['jornadaSemanalHoras'] = jornada_val
        if estado_val is not None:
            worker['estado'] = estado_val
        elif is_new:
            worker['estado'] = 'activo'

        if is_new:
            workers.append(worker)
            existing_by_dni[dni] = worker
            creados += 1
        else:
            actualizados += 1

    new_revision = payload.get('_revision', '0')
    if creados > 0 or actualizados > 0:
        save_resp = guardar_agenda(
            {'revision': new_revision, 'patch': {'trabajadores': workers}},
            user,
        )
        if isinstance(save_resp, tuple):
            resp_obj, status_code = save_resp
            if status_code >= 400:
                return save_resp
            saved_data = resp_obj.get_json() or {}
        else:
            saved_data = save_resp.get_json() or {}
        if not saved_data.get('ok'):
            return save_resp
        new_revision = saved_data.get('revision', new_revision)

    return jsonify({
        'ok': True,
        'revision': new_revision,
        'creados': creados,
        'actualizados': actualizados,
        'errores': errores,
        'total_procesados': creados + actualizados,
        'total_filas': total_filas,
    })


def export_confidential_workers(user):
    """Exporta solo datos confidenciales; exclusivo de Administración General y RR. HH."""
    from datetime import datetime
    from io import BytesIO
    from flask import send_file
    from openpyxl import Workbook
    if user.rol_nombre not in SENSITIVE_ROLES:
        return jsonify(error='forbidden', message='Solo Administración General o RR. HH. puede exportar datos confidenciales. Un administrador de sede no tiene acceso.'), 403
    _, data = agenda_document()
    workbook = Workbook()
    worksheet = workbook.active
    worksheet.title = 'Confidenciales'
    fields = [key for key, _ in CONFIDENTIAL_EXCEL_COLUMNS]
    rows = [[label for _, label in CONFIDENTIAL_EXCEL_COLUMNS]]
    for worker in data.get('trabajadores', []):
        rows.append([worker.get(key, '') if worker.get(key) is not None else '' for key in fields])
    for row in rows:
        worksheet.append([("'" + v) if isinstance(v, str) and v.lstrip().startswith(('=', '+', '-', '@')) else v for v in row])
    format_worker_workbook(workbook)
    buffer = BytesIO()
    workbook.save(buffer)
    buffer.seek(0)
    return send_file(buffer, as_attachment=True,
                     download_name=f'datos_confidenciales_{datetime.utcnow().strftime("%Y%m%d")}.xlsx',
                     mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')


def export_confidential_template(user):
    """Descarga el molde con todas las columnas de la pestaña Datos confidenciales."""
    from io import BytesIO
    from flask import send_file
    from openpyxl import Workbook
    from openpyxl.styles import Font
    if user.rol_nombre not in SENSITIVE_ROLES:
        return jsonify(error='forbidden', message='Solo Administración General o RR. HH. puede descargar el molde de datos confidenciales. Un administrador de sede no tiene acceso.'), 403
    workbook = Workbook()
    worksheet = workbook.active
    worksheet.title = 'Confidenciales'
    worksheet.append([label for _, label in CONFIDENTIAL_EXCEL_COLUMNS])
    for cell in worksheet[1]:
        cell.font = Font(bold=True)
    catalog_sheet = workbook.create_sheet('Catalogos')
    catalog_sheet.append(['Campo', 'Valores validos'])
    catalog_sheet.append(['Banco', 'BCP | BBVA | Interbank | Scotiabank | Otro'])
    catalog_sheet.append(['Tipo de contrato', 'Texto libre (ej. Indefinido, plazo fijo)'])
    catalog_sheet.append(['Regimen / Pension', 'AFP | ONP'])
    catalog_sheet.append(['Estado civil', 'Soltero/a | Casado/a | Convive | Divorciado/a | Viudo/a'])
    catalog_sheet.append(['Carga familiar / Hijos', 'si | no'])
    catalog_sheet.append(['Grado profesional', 'Secundaria | Técnico | Bachiller | Titulado | Maestría | Doctorado | Otro'])
    catalog_sheet.append(['Nota', 'Vincule por DNI. No crea trabajadores nuevos ni modifica datos esenciales.'])
    for cell in catalog_sheet[1]:
        cell.font = Font(bold=True)
    buffer = BytesIO()
    for sheet in workbook:
        for row_cells in sheet:
            for cell in row_cells:
                if isinstance(cell.value, str) and cell.value.lstrip().startswith(('=', '+', '-', '@')):
                    cell.value = "'" + cell.value
    format_worker_workbook(workbook)
    workbook.save(buffer)
    buffer.seek(0)
    return send_file(buffer, as_attachment=True, download_name='molde_datos_confidenciales.xlsx',
                     mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')


def import_confidential_workers(file_storage, revision, user):
    """Actualiza únicamente campos confidenciales por DNI; nunca crea fichas ni toca datos generales."""
    import openpyxl
    from database import db, AgendaAuditoria
    if user.rol_nombre not in SENSITIVE_ROLES:
        return jsonify(error='forbidden', message='Solo Administración General o RR. HH. puede importar datos confidenciales. Un administrador de sede no tiene acceso.'), 403
    if not file_storage:
        return jsonify(error='missing_file', message='Selecciona un archivo Excel confidencial.'), 400
    try:
        workbook = openpyxl.load_workbook(file_storage, read_only=True, data_only=True)
        rows = list(workbook.active.iter_rows(values_only=True))
    except Exception as exc:
        return jsonify(error='invalid_file', message=f'No se pudo leer el archivo Excel: {exc}'), 400
    if not rows:
        return jsonify(error='empty_file', message='El archivo está vacío.'), 400
    aliases = {
        'dni': 'dni', 'documento': 'dni',
        'banco': 'banco', 'nombre de banco': 'banco', 'entidad bancaria': 'banco',
        'n.° de cuenta': 'numeroCuenta', 'n° de cuenta': 'numeroCuenta', 'n de cuenta': 'numeroCuenta',
        'numero de cuenta': 'numeroCuenta', 'cuenta': 'numeroCuenta', 'cuenta bancaria': 'numeroCuenta',
        'cci': 'cci', 'codigo interbancario': 'cci',
        'tipo de contrato': 'tipoContrato', 'tipo contrato': 'tipoContrato', 'contrato': 'tipoContrato',
        'regimen pension': 'pension', 'regimen de pension': 'pension', 'pension': 'pension',
        'sistema de pension': 'pension', 'regimen': 'pension',
        'sueldo tarifa': 'sueldo', 'sueldo': 'sueldo', 'tarifa': 'sueldo', 'salario': 'sueldo', 'remuneracion': 'sueldo',
        'cts': 'cts', 'compensacion por tiempo de servicios': 'cts', 'compensacion tiempo de servicios': 'cts',
        'direccion': 'direccion', 'domicilio': 'direccion',
        'correo personal': 'correoPersonal', 'email personal': 'correoPersonal', 'correo': 'correoPersonal',
        'nombre contacto de emergencia': 'emergenciaNombre', 'contacto de emergencia': 'emergenciaNombre',
        'emergencia nombre': 'emergenciaNombre', 'nombre de emergencia': 'emergenciaNombre',
        'parentesco': 'emergenciaParentesco', 'parentesco emergencia': 'emergenciaParentesco',
        'celular de emergencia': 'emergenciaNumero', 'telefono de emergencia': 'emergenciaNumero',
        'numero de emergencia': 'emergenciaNumero', 'emergencia numero': 'emergenciaNumero',
        'estado civil': 'estadoCivil',
        'carga familiar hijos': 'cargaFamiliar', 'carga familiar': 'cargaFamiliar', 'hijos': 'cargaFamiliar',
        'talla de uniforme': 'tallaUniforme', 'talla uniforme': 'tallaUniforme', 'talla': 'tallaUniforme',
        'grado profesional': 'gradoProfesional', 'grado': 'gradoProfesional',
        'profesion': 'profesion', 'ocupacion': 'profesion',
        'institucion de estudios': 'institucionEstudios', 'institucion': 'institucionEstudios',
        'institucion educativa': 'institucionEstudios',
    }
    headers = [_normalize_text(v) for v in rows[0]]
    col_map = {index: aliases[h] for index, h in enumerate(headers) if h in aliases}
    if 'dni' not in col_map.values():
        return jsonify(error='missing_dni_column', message='El Excel confidencial debe incluir la columna DNI.'), 400
    if not any(field in SENSITIVE_WORKER_FIELDS for field in col_map.values()):
        return jsonify(error='missing_confidential_columns', message='El Excel no contiene columnas de datos confidenciales.'), 400
    row, data = agenda_document()
    if revision not in (None, '') and str(revision) != str(data.get('_revision', '0')):
        return jsonify(error='conflict', message='La agenda cambió. Recarga antes de importar.'), 409
    workers = [w for w in data.get('trabajadores', []) if isinstance(w, dict)]
    by_dni = {str(w.get('dni') or '').strip(): w for w in workers if str(w.get('dni') or '').strip()}
    actualizados = 0
    errores = []
    seen_dni = set()
    changed_fields = set()
    total_filas = 0
    for row_index, raw_row in enumerate(rows[1:], start=2):
        if not raw_row or all(v is None or str(v).strip() == '' for v in raw_row):
            continue
        total_filas += 1
        item = {field: (raw_row[idx] if idx < len(raw_row) else None) for idx, field in col_map.items()}
        dni = str(item.get('dni') if item.get('dni') is not None else '').strip()
        if dni.endswith('.0') and dni[:-2].isdigit():
            dni = dni[:-2]

        def add_error(motivo, columna='Fila'):
            errores.append({'fila': row_index, 'columna': columna, 'dni': dni or '—', 'nombre': '—', 'motivo': motivo})

        if not dni:
            add_error('DNI vacío (identificador único obligatorio).', 'DNI')
            continue
        if dni in seen_dni:
            add_error('DNI duplicado dentro del mismo archivo.', 'DNI')
            continue
        worker = by_dni.get(dni)
        if worker is None:
            add_error(f"DNI no registrado en trabajadores: '{dni}'. La importación confidencial no crea fichas.", 'DNI')
            continue
        updates = {}
        for field in SENSITIVE_WORKER_FIELDS:
            raw = item.get(field)
            if raw is None:
                continue
            if isinstance(raw, float) and raw.is_integer():
                value = str(int(raw))
            else:
                value = str(raw).strip()
            if field == 'cargaFamiliar' and value != '':
                norm = _normalize_text(value)
                value = 'si' if norm in {'si', 'true', '1'} else 'no' if norm in {'no', 'false', '0'} else value
            if value != '':
                updates[field] = value
        if not updates:
            add_error('Sin datos confidenciales para actualizar.')
            continue
        seen_dni.add(dni)
        for field, value in updates.items():
            if str(worker.get(field, '') or '') != value:
                changed_fields.add(field)
            worker[field] = value
        actualizados += 1
    if actualizados == 0:
        return jsonify(ok=True, revision=data.get('_revision', '0'), creados=0, actualizados=0,
                       errores=errores, total_procesados=0, total_filas=total_filas)
    if row is None:
        return jsonify(error='not_found', message='Agenda no inicializada.'), 404
    data['_revision'] = uuid.uuid4().hex
    original = row.datos_json
    changed = db.session.execute(update(AgendaPersistencia).where(
        AgendaPersistencia.id_agenda == 1, AgendaPersistencia.datos_json == original
    ).values(datos_json=json.dumps(data, ensure_ascii=False)))
    if changed.rowcount != 1:
        db.session.rollback()
        return jsonify(error='conflict'), 409
    db.session.add(AgendaAuditoria(
        id_usuario=user.id_usuario, accion='importar_confidenciales', entidad='trabajador',
        detalle_json=json.dumps({'actualizados': actualizados, 'campos': sorted(changed_fields)}),
    ))
    db.session.commit()
    return jsonify(ok=True, revision=data['_revision'], creados=0, actualizados=actualizados,
                   errores=errores, total_procesados=actualizados, total_filas=total_filas)
