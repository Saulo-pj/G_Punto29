import json
from datetime import date, datetime, timedelta

from flask import jsonify
from sqlalchemy import select

from database import (
	db,
	AgendaPersistencia,
	AsignacionHorario,
	AvisoHorarioPublicacion,
	ExcepcionHorario,
	FichaTrabajador,
	FeriadoLaboral,
	ParametrosLaboralesSede,
	PlantillaHorario,
	ProgramacionHorario,
)


GENERAL_ROLES = {'admin_general', 'rrhh', 'personal_rrhh', 'recursos_humanos'}
ALLOWED_STATES = {'Borrador', 'En revisión', 'Publicado', 'Modificado', 'Cerrado'}


def is_general(user):
	return user.rol_nombre in GENERAL_ROLES


def assert_site(user, id_sede):
	if is_general(user):
		return None
	if user.rol_nombre != 'admin_sala':
		return jsonify(error='forbidden_role'), 403
	if int(id_sede) != int(user.id_sede or 0):
		return jsonify(error='forbidden_scope'), 403
	return None


def audit(session, user, accion, entidad, entidad_id, anterior=None, nuevo=None, motivo=None):
	from rrhh_config_service import audit as rrhh_audit
	rrhh_audit(session, user, accion, entidad, entidad_id, anterior, nuevo, motivo)


def parse_time(value):
	try:
		hour, minute = str(value).split(':')
		return int(hour) * 60 + int(minute)
	except (TypeError, ValueError):
		raise ValueError('Hora invalida')


def interval(date_value, entry, exit):
	start = parse_time(entry)
	end = parse_time(exit)
	if end <= start:
		end += 1440
	return datetime.combine(date_value, datetime.min.time()) + timedelta(minutes=start), datetime.combine(date_value, datetime.min.time()) + timedelta(minutes=end)


def overlap(left_start, left_end, right_start, right_end):
	return left_start < right_end and right_start < left_end


def agenda_absences():
	row = db.session.get(AgendaPersistencia, 1)
	data = json.loads(row.datos_json) if row and row.datos_json else {}
	return data


def ficha_absent(ficha, fecha, data):
	if ficha.estado not in ('activo', 'activo_laboral'):
		return True, ficha.estado
	worker = None
	for item in data.get('trabajadores', []):
		if str(item.get('usuarioId')) == str(ficha.id_usuario) or str(item.get('dni')) == str(ficha.dni):
			worker = item
			break
	fecha_text = fecha.isoformat()
	for permiso in data.get('permisos', []):
		if worker and str(permiso.get('trabajadorId')) != str(worker.get('id')):
			continue
		tipo = str(permiso.get('tipo') or '').casefold()
		if tipo not in {'vacaciones', 'descanso_medico'}:
			continue
		if str(permiso.get('fechaInicio', '')) <= fecha_text <= str(permiso.get('fechaFin', '9999-12-31')):
			return True, tipo
	for excepcion in data.get('excepciones', []):
		if worker and str(excepcion.get('trabajadorId')) != str(worker.get('id')):
			continue
		if str(excepcion.get('fecha')) != fecha_text:
			continue
		estado = str(excepcion.get('estado') or excepcion.get('tipo') or '').casefold()
		if estado in {'vacaciones', 'descanso_medico', 'baja', 'cesado', 'cesada'}:
			return True, estado
	return False, None


def approved_exception(session, programacion, block_key):
	row = session.scalar(select(ExcepcionHorario).where(
		ExcepcionHorario.id_programacion == programacion.id_programacion,
		ExcepcionHorario.estado == 'aprobada',
	))
	if not row:
		return False
	for block in json.loads(row.bloqueos_json):
		if block.get('key') == block_key:
			return True
	return False


def validate_publicacion(programacion, assignments=None, session=None):
	session = session or db.session
	assignments = assignments if assignments is not None else session.scalars(
		select(AsignacionHorario).where(AsignacionHorario.id_programacion == programacion.id_programacion)
	).all()
	data = agenda_absences()
	hard = []
	alerts = []

	fichas = {f.id_ficha: f for f in session.scalars(select(FichaTrabajador)).all()}
	worker_assignments = {}
	for row in assignments:
		if row.es_turno_abierto or row.id_ficha is None:
			continue
		worker_assignments.setdefault(row.id_ficha, []).append(row)

	for ficha_id, rows in worker_assignments.items():
		ordered = sorted(rows, key=lambda r: (r.fecha, r.hora_entrada))
		for index, left in enumerate(ordered):
			try:
				left_start, left_end = interval(left.fecha, left.hora_entrada, left.hora_salida)
			except ValueError as exc:
				hard.append({'key': f'hora_{left.id_asignacion}', 'code': 'invalid_time', 'message': str(exc)})
				continue
			ficha = fichas.get(ficha_id)
			if ficha:
				absent, reason = ficha_absent(ficha, left.fecha, data)
				if absent:
					key = f'absence_{ficha_id}_{left.fecha.isoformat()}'
					if not approved_exception(session, programacion, key):
						hard.append({'key': key, 'code': 'absence', 'message': f'Persona con estado {reason} no puede ser asignada.'})
			for right in ordered[index + 1:]:
				try:
					right_start, right_end = interval(right.fecha, right.hora_entrada, right.hora_salida)
				except ValueError:
					continue
				if left.fecha == right.fecha and overlap(left_start, left_end, right_start, right_end):
					key = f'cross_{ficha_id}_{left.fecha.isoformat()}'
					if not approved_exception(session, programacion, key):
						hard.append({'key': key, 'code': 'cross_shift', 'message': 'Cruce de turnos en el mismo horario.'})
				if left.id_sede != right.id_sede and left.fecha == right.fecha and overlap(left_start, left_end, right_start, right_end):
					key = f'double_site_{ficha_id}_{left.fecha.isoformat()}'
					if not approved_exception(session, programacion, key):
						hard.append({'key': key, 'code': 'double_site', 'message': 'La persona tiene asignaciones simultaneas en dos sedes.'})

		for previous, current in zip(ordered, ordered[1:]):
			try:
				previous_start, previous_end = interval(previous.fecha, previous.hora_entrada, previous.hora_salida)
				current_start, current_end = interval(current.fecha, current.hora_entrada, current.hora_salida)
			except ValueError:
				continue
			if current_start > previous_end:
				rest = (current_start - previous_end).total_seconds() / 3600
				if rest < 12:
					key = f'rest_{ficha_id}_{current.fecha.isoformat()}'
					if not approved_exception(session, programacion, key):
						hard.append({'key': key, 'code': 'minimum_rest', 'message': 'Descanso minimo entre turnos insuficiente.'})

		week_hours = {}
		for row in ordered:
			try:
				start, end = interval(row.fecha, row.hora_entrada, row.hora_salida)
				week_start = row.fecha - timedelta(days=row.fecha.weekday())
				week_hours[week_start] = week_hours.get(week_start, 0) + (end - start).total_seconds() / 3600
			except ValueError:
				continue
		for week_start, hours in week_hours.items():
			if hours > 48:
				key = f'weekly_{ficha_id}_{week_start.isoformat()}'
				if not approved_exception(session, programacion, key):
					hard.append({'key': key, 'code': 'weekly_hours', 'message': f'Jornada semanal excedida: {hours:.1f} h.'})

	open_count = sum(1 for row in assignments if row.es_turno_abierto or row.id_ficha is None)
	if open_count:
		alerts.append({'code': 'open_shift', 'message': f'Hay {open_count} turno(s) abierto(s) por cubrir.'})

	for row in assignments:
		fecha = row.fecha
		records = session.scalars(select(FeriadoLaboral).where(
			FeriadoLaboral.fecha == fecha,
			FeriadoLaboral.activo.is_(True),
		)).all()
		if records:
			alerts.append({'code': 'holiday', 'date': fecha.isoformat(),
			               'message': 'Dia marcado como feriado peruano; confirmar descanso o laborable segun sede/Area.'})

	return {'ok': not hard, 'hard': hard, 'alerts': alerts}


def programacion_json(programacion, include_assignments=True):
	result = {
		'id_programacion': programacion.id_programacion,
		'id_sede': programacion.id_sede,
		'id_turno': programacion.id_turno,
		'id_area': programacion.id_area,
		'id_subarea': programacion.id_subarea,
		'fecha_inicio': programacion.fecha_inicio.isoformat(),
		'fecha_fin': programacion.fecha_fin.isoformat(),
		'estado': programacion.estado,
		'version': programacion.version,
		'publicado_en': programacion.publicado_en.isoformat() if programacion.publicado_en else None,
	}
	if include_assignments:
		result['asignaciones'] = [{
			'id_asignacion': row.id_asignacion,
			'id_ficha': row.id_ficha,
			'dni': db.session.get(FichaTrabajador, row.id_ficha).dni if row.id_ficha else None,
			'id_sede': row.id_sede,
			'id_turno': row.id_turno,
			'id_area': row.id_area,
			'id_subarea': row.id_subarea,
			'fecha': row.fecha.isoformat(),
			'hora_entrada': row.hora_entrada,
			'hora_salida': row.hora_salida,
			'es_turno_abierto': row.es_turno_abierto,
		} for row in db.session.scalars(select(AsignacionHorario).where(
			AsignacionHorario.id_programacion == programacion.id_programacion
		).order_by(AsignacionHorario.fecha, AsignacionHorario.hora_entrada)).all()]
	return result


def list_or_save(payload, user):
	if payload is None:
		scope = None
		if user.rol_nombre == 'admin_sala':
			scope = AsignacionHorario.id_sede == user.id_sede
			rows = db.session.scalars(
				select(AsignacionHorario).where(scope)
			).all()
			ids = {row.id_programacion for row in rows}
			programaciones = db.session.scalars(
				select(ProgramacionHorario).where(ProgramacionHorario.id_programacion.in_(ids))
				.order_by(ProgramacionHorario.fecha_inicio.desc())
			).all() if ids else []
		else:
			programaciones = db.session.scalars(
				select(ProgramacionHorario).order_by(ProgramacionHorario.fecha_inicio.desc())
			).all()
		return jsonify(programaciones=[programacion_json(row) for row in programaciones])

	required = ('id_sede', 'fecha_inicio', 'fecha_fin', 'asignaciones')
	if any(key not in payload for key in required):
		return jsonify(error='invalid_payload', message='Faltan datos de programacion'), 400
	try:
		id_sede = int(payload['id_sede'])
		fecha_inicio = date.fromisoformat(str(payload['fecha_inicio']))
		fecha_fin = date.fromisoformat(str(payload['fecha_fin']))
		if fecha_fin < fecha_inicio:
			raise ValueError
	except (TypeError, ValueError):
		return jsonify(error='invalid_payload', message='Fechas invalidas'), 400
	from reportes_cierre_service import period_is_closed
	cursor = fecha_inicio
	while cursor <= fecha_fin:
		if period_is_closed(id_sede, cursor):
			return jsonify(error='closed_period', message='El periodo esta cerrado y bloqueado'), 409
		cursor += timedelta(days=1)
	scope = assert_site(user, id_sede)
	if scope:
		return scope
	if not isinstance(payload['asignaciones'], list):
		return jsonify(error='invalid_payload', message='Asignaciones debe ser una lista'), 400

	id_programacion = payload.get('id_programacion')
	row = db.session.get(ProgramacionHorario, int(id_programacion)) if id_programacion else None
	anterior = programacion_json(row) if row else None
	if row and row.id_sede != id_sede:
		return jsonify(error='forbidden_scope'), 403
	if row and row.estado == 'Cerrado':
		return jsonify(error='closed_schedule'), 409

	if row is None:
		row = ProgramacionHorario(
			id_sede=id_sede,
			fecha_inicio=fecha_inicio,
			fecha_fin=fecha_fin,
			estado='Borrador',
			creado_por=user.id_usuario,
		)
	elif row.estado == 'Publicado':
		row.estado = 'Modificado'
		row.version += 1
	row.id_turno = payload.get('id_turno')
	row.id_area = int(payload['id_area']) if payload.get('id_area') else None
	row.id_subarea = int(payload['id_subarea']) if payload.get('id_subarea') else None
	db.session.add(row)
	db.session.flush()

	db.session.query(AsignacionHorario).filter_by(id_programacion=row.id_programacion).delete()
	temporary = []
	for item in payload['asignaciones']:
		try:
			fecha = date.fromisoformat(str(item['fecha']))
			hora_entrada = str(item['hora_entrada'])
			hora_salida = str(item['hora_salida'])
			parse_time(hora_entrada)
			parse_time(hora_salida)
			if fecha < fecha_inicio or fecha > fecha_fin:
				raise ValueError
		except (KeyError, TypeError, ValueError):
			db.session.rollback()
			return jsonify(error='invalid_payload', message='Asignacion invalida'), 400
		open_shift = bool(item.get('es_turno_abierto')) or item.get('id_ficha') in (None, '')
		ficha_id = None if open_shift else int(item['id_ficha'])
		if ficha_id:
			ficha = db.session.get(FichaTrabajador, ficha_id)
			if not ficha:
				agenda = agenda_absences()
				agenda_worker = next((worker for worker in agenda.get('trabajadores', [])
				                      if str(worker.get('id')) == str(ficha_id)), None)
				if agenda_worker:
					ficha = db.session.scalar(select(FichaTrabajador).where(
						(FichaTrabajador.dni == agenda_worker.get('dni'))
						if agenda_worker.get('dni') else
						(FichaTrabajador.id_usuario == str(agenda_worker.get('usuarioId')))
					))
			if not ficha or ficha.id_sede != id_sede:
				db.session.rollback()
				return jsonify(error='forbidden_scope'), 403
			ficha_id = ficha.id_ficha
		assignment = AsignacionHorario(
			id_programacion=row.id_programacion,
			id_ficha=ficha_id,
			id_sede=int(item.get('id_sede') or id_sede),
			id_turno=item.get('id_turno') or payload.get('id_turno'),
			id_area=int(item['id_area']) if item.get('id_area') else row.id_area,
			id_subarea=int(item['id_subarea']) if item.get('id_subarea') else row.id_subarea,
			fecha=fecha,
			hora_entrada=hora_entrada,
			hora_salida=hora_salida,
			es_turno_abierto=open_shift,
			creado_por=user.id_usuario,
		)
		db.session.add(assignment)
		db.session.flush()
		temporary.append(assignment)

	audit(db.session, user, 'guardar_programacion', 'programacion_horario', row.id_programacion,
	      anterior, programacion_json(row), payload.get('motivo'))
	db.session.commit()
	return jsonify(ok=True, programacion=programacion_json(row))


def change_state(payload, user, action):
	id_programacion = payload.get('id_programacion')
	row = db.session.get(ProgramacionHorario, int(id_programacion)) if id_programacion else None
	if not row:
		return jsonify(error='not_found'), 404
	scope = assert_site(user, row.id_sede)
	if scope:
		return scope
	anterior = programacion_json(row)
	if action == 'review':
		if row.estado not in {'Borrador', 'Modificado'}:
			return jsonify(error='invalid_state', state=row.estado), 409
		row.estado = 'En revisión'
	elif action == 'publish':
		if row.estado not in {'En revisión', 'Modificado'}:
			return jsonify(error='invalid_state', state=row.estado), 409
		assignments = db.session.scalars(select(AsignacionHorario).where(
			AsignacionHorario.id_programacion == row.id_programacion
		)).all()
		validation = validate_publicacion(row, assignments)
		if not validation['ok']:
			db.session.rollback()
			return jsonify(error='publication_blocked', blockers=validation['hard'],
			               alerts=validation['alerts']), 422
		row.estado = 'Publicado'
		row.publicado_en = datetime.utcnow()
		row.publicado_por = user.id_usuario
		db.session.query(AvisoHorarioPublicacion).filter_by(id_programacion=row.id_programacion).delete()
		ficha_ids = {assignment.id_ficha for assignment in assignments if assignment.id_ficha}
		for ficha_id in ficha_ids:
			db.session.add(AvisoHorarioPublicacion(id_programacion=row.id_programacion, id_ficha=ficha_id))
	elif action == 'close':
		if not is_general(user):
			return jsonify(error='forbidden'), 403
		row.estado = 'Cerrado'
		row.cerrado_en = datetime.utcnow()
		row.cerrado_por = user.id_usuario
	else:
		return jsonify(error='invalid_action'), 400
	audit(db.session, user, f'programacion_{action}', 'programacion_horario', row.id_programacion,
	      anterior, programacion_json(row), payload.get('motivo'))
	db.session.commit()
	return jsonify(ok=True, programacion=programacion_json(row),
	              validation=validate_publicacion(row) if action == 'publish' else None)


def propose_exception(payload, user):
	if user.rol_nombre not in {'admin_sala'} | GENERAL_ROLES:
		return jsonify(error='forbidden'), 403
	required = ('id_programacion', 'tipo', 'motivo', 'bloqueos')
	if any(key not in payload for key in required) or not str(payload['motivo']).strip():
		return jsonify(error='invalid_payload', message='Motivo y bloqueos son obligatorios'), 400
	row = db.session.get(ProgramacionHorario, int(payload['id_programacion']))
	if not row:
		return jsonify(error='not_found'), 404
	scope = assert_site(user, row.id_sede)
	if scope:
		return scope
	if not isinstance(payload['bloqueos'], list):
		return jsonify(error='invalid_payload'), 400
	exception = ExcepcionHorario(
		id_programacion=row.id_programacion,
		id_sede=row.id_sede,
		propuesto_por=user.id_usuario,
		tipo=str(payload['tipo'])[:40],
		motivo=str(payload['motivo']).strip(),
		bloqueos_json=json.dumps(payload['bloqueos'], ensure_ascii=False),
	)
	db.session.add(exception)
	db.session.flush()
	audit(db.session, user, 'proponer_excepcion_horario', 'excepcion_horario', exception.id_excepcion,
	      None, {'tipo': exception.tipo, 'motivo': exception.motivo}, exception.motivo)
	db.session.commit()
	return jsonify(ok=True, id_excepcion=exception.id_excepcion, estado='pendiente')


def resolve_exception(payload, user):
	if not is_general(user):
		return jsonify(error='forbidden'), 403
	exception = db.session.get(ExcepcionHorario, int(payload['id_excepcion']))
	if not exception or exception.estado != 'pendiente':
		return jsonify(error='not_found_or_pending'), 404
	if exception.propuesto_por == user.id_usuario:
		return jsonify(error='self_approval_forbidden'), 403
	if not str(payload.get('motivo', '')).strip():
		return jsonify(error='invalid_payload', message='Motivo obligatorio'), 400
	exception.estado = 'aprobada' if payload.get('aprobar') else 'rechazada'
	exception.revisado_por = user.id_usuario
	exception.revisado_en = datetime.utcnow()
	audit(db.session, user, 'resolver_excepcion_horario', 'excepcion_horario', exception.id_excepcion,
	      {'estado': 'pendiente'}, {'estado': exception.estado}, str(payload['motivo']).strip())
	db.session.commit()
	return jsonify(ok=True, estado=exception.estado)


def confirm_read(payload, user):
	id_programacion = int(payload['id_programacion'])
	row = db.session.get(ProgramacionHorario, id_programacion)
	if not row or row.estado not in {'Publicado', 'Modificado'}:
		return jsonify(error='not_published'), 409
	ficha = db.session.scalar(select(FichaTrabajador).where(FichaTrabajador.id_usuario == user.id_usuario))
	if not ficha:
		return jsonify(error='worker_not_found'), 404
	aviso = db.session.scalar(select(AvisoHorarioPublicacion).where(
		AvisoHorarioPublicacion.id_programacion == id_programacion,
		AvisoHorarioPublicacion.id_ficha == ficha.id_ficha,
	))
	if not aviso:
		return jsonify(error='not_assigned'), 403
	aviso.confirmado_en = datetime.utcnow()
	audit(db.session, user, 'confirmar_lectura_horario', 'aviso_horario', aviso.id_aviso,
	      None, {'confirmado_en': aviso.confirmado_en.isoformat()}, None)
	db.session.commit()
	return jsonify(ok=True, confirmado_en=aviso.confirmado_en.isoformat())
