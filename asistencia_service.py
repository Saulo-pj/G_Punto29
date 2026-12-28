import json
import os
import uuid
from datetime import date, datetime, timedelta

from flask import jsonify, send_file
from sqlalchemy import select

from database import (
	db,
	ConfirmacionAsistencia,
	FichaTrabajador,
	FeriadoLaboral,
	HorarioPlanificado,
	IncidenciaLaboral,
	MarcacionAsistencia,
	ParametrosLaboralesSede,
	SolicitudCorreccionMarcacion,
)


GENERAL_ROLES = {'admin_general', 'rrhh', 'personal_rrhh', 'recursos_humanos'}
ALLOWED_MIMES = {'application/pdf', 'image/jpeg', 'image/png'}
MAX_BYTES = 5 * 1024 * 1024
INCIDENT_TYPES = {
	'Tardanza', 'Falta', 'Permiso', 'Descanso médico', 'Licencia',
	'Suspensión', 'Abandono de turno', 'Salida anticipada',
}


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


def audit(user, accion, entidad, entidad_id=None, anterior=None, nuevo=None, motivo=None):
	from rrhh_config_service import audit as rrhh_audit
	rrhh_audit(db.session, user, accion, entidad, entidad_id, anterior, nuevo, motivo)


def parse_time(value):
	if not value:
		return None
	try:
		hour, minute = str(value).strip().split(':')
		hour, minute = int(hour), int(minute)
		if hour < 0 or hour > 23 or minute < 0 or minute > 59:
			return None
		return hour * 60 + minute
	except (TypeError, ValueError):
		return None


def minutes_span(entry, exit):
	start = parse_time(entry)
	end = parse_time(exit)
	if start is None or end is None:
		return None
	if end <= start:
		end += 1440
	return end - start


def nocturnal_minutes(entry, exit):
	start = parse_time(entry)
	end = parse_time(exit)
	if start is None or end is None:
		return 0
	if end <= start:
		end += 1440
	total = 0
	for minute in range(start, end):
		clock = minute % 1440
		if clock >= 1320 or clock < 360:
			total += 1
	return total


def effective_parameters(id_sede, fecha):
	param = db.session.scalar(
		select(ParametrosLaboralesSede)
		.where(ParametrosLaboralesSede.id_sede == int(id_sede),
		       ParametrosLaboralesSede.vigente_desde <= fecha)
		.order_by(ParametrosLaboralesSede.vigente_desde.desc())
		.limit(1)
	)
	if param:
		return {
			'refrigerio': param.refrigerio_minutos,
			'tolerancia_entrada': param.tolerancia_entrada_minutos,
			'tolerancia_retorno': param.tolerancia_retorno_minutos,
			'tolerancia_salida': param.tolerancia_salida_anticipada_minutos,
			'tolerancia_exceso': param.tolerancia_exceso_salida_minutos,
			'sobretiempo': json.loads(param.regla_sobretiempo_json or '{}'),
		}
	return {
		'refrigerio': 45,
		'tolerancia_entrada': 10,
		'tolerancia_retorno': 5,
		'tolerancia_salida': 0,
		'tolerancia_exceso': 15,
		'sobretiempo': {
			'primeras_horas': 2,
			'porcentaje_inicial': 25,
			'porcentaje_siguiente': 35,
		},
	}


def overtime_status(minutes, rule, estado_aprobacion=None):
	return {
		'pendiente': 0 if estado_aprobacion else minutes,
		'autorizado': minutes if estado_aprobacion == 'aprobado' else 0,
		'observado': minutes if estado_aprobacion == 'observado' else 0,
		'porcentaje_inicial': rule.get('porcentaje_inicial', 25),
		'porcentaje_siguiente': rule.get('porcentaje_siguiente', 35),
		'total': minutes,
	}


def calculate_hours(fecha, id_sede, programmed_entry, programmed_exit,
                    real_entry=None, real_exit=None, refrigerio_salida=None,
                    refrigerio_retorno=None, sobretiempo_estado=None,
                    refrigerio_override=None):
	fecha = fecha if isinstance(fecha, date) else date.fromisoformat(str(fecha))
	params = effective_parameters(id_sede, fecha)
	refrigerio = int(refrigerio_override if refrigerio_override is not None else params['refrigerio'])

	programadas = minutes_span(programmed_entry, programmed_exit)
	programadas = max(0, (programadas or 0) - refrigerio)
	presencia = minutes_span(real_entry, real_exit) if real_entry and real_exit else 0

	salidas_no_computables = 0
	if refrigerio_salida and refrigerio_retorno:
		salidas_no_computables = minutes_span(refrigerio_salida, refrigerio_retorno) or 0
	else:
		salidas_no_computables = refrigerio
	efectivas = max(0, presencia - salidas_no_computables)

	entry_start = parse_time(programmed_entry)
	entry_real = parse_time(real_entry)
	tardanza = 0
	if entry_start is not None and entry_real is not None:
		if entry_real < entry_start and parse_time(programmed_exit) is not None and parse_time(programmed_exit) < entry_start:
			entry_real += 1440
		tardanza = max(0, entry_real - entry_start)

	exit_start = parse_time(programmed_exit)
	exit_real = parse_time(real_exit)
	exceso = 0
	salida_anticipada = 0
	if exit_start is not None and exit_real is not None:
		if exit_real < exit_start and exit_start >= 1320:
			exit_real += 1440
		elif exit_real > exit_start and exit_real - exit_start > 720:
			exit_real -= 1440
		exceso = max(0, exit_real - exit_start)
		salida_anticipada = max(0, exit_start - exit_real)

	return {
		'programadas': programadas,
		'presencia': presencia,
		'efectivas': efectivas,
		'tardanza': tardanza,
		'tardanza_excede_tolerancia': tardanza > params['tolerancia_entrada'],
		'tolerancia_entrada': params['tolerancia_entrada'],
		'salida_anticipada': salida_anticipada,
		'exceso': overtime_status(exceso, params['sobretiempo'], sobretiempo_estado),
		'nocturnas': nocturnal_minutes(real_entry, real_exit) if real_entry and real_exit else 0,
		'saldo': efectivas - programadas,
		'refrigerio': refrigerio,
		'feriado': holiday_status(fecha, id_sede),
	}


def holiday_status(fecha, id_sede, id_area=None):
	records = db.session.scalars(select(FeriadoLaboral).where(
		FeriadoLaboral.fecha == fecha,
		FeriadoLaboral.activo.is_(True),
	)).all()
	if not records:
		return {'es_feriado': False, 'descansa': False, 'laborable': True}
	applicable = False
	for record in records:
		if record.id_sede not in (None, int(id_sede)):
			continue
		if record.id_area not in (None, int(id_area or 0)):
			continue
		applicable = True
	if not applicable:
		return {'es_feriado': True, 'descansa': False, 'laborable': True}
	area_name = ''
	if id_area:
		from database import Area
		area = db.session.get(Area, int(id_area))
		area_name = (area.nombre_area if area else '').casefold()
	if 'restaurante' in area_name:
		return {'es_feriado': True, 'descansa': False, 'laborable': True}
	return {'es_feriado': True, 'descansa': True, 'laborable': False}


def attendance_alerts(id_sede, fecha, ficha, tramos):
	alertas = []
	for tipo in ('entrada', 'refrigerio_salida', 'refrigerio_retorno', 'salida'):
		rows = [row for row in tramos if row.tipo == tipo]
		if len(rows) > 1:
			alertas.append({'code': 'duplicado', 'tipo': tipo, 'message': f'Marcacion duplicada: {tipo}'})
	if not tramos:
		alertas.append({'code': 'faltante', 'message': 'Marcacion incompleta: no hay marcas registradas'})
		return alertas
	for tipo in ('entrada', 'salida'):
		if not any(row.tipo == tipo for row in tramos):
			alertas.append({'code': 'incompleta', 'tipo': tipo, 'message': f'Falta marcacion de {tipo}'})
	return alertas


def normalize_turno_key(value):
	raw = str(value or '').strip().upper()
	if not raw or raw in {'ALL', 'TODOS', '0'}:
		return 'ALL'
	if raw == '1':
		return 'MANANA'
	if raw == '2':
		return 'NOCHE'
	return raw[:40]


def confirmation_json(row):
	if not row:
		return None
	return {
		'id_confirmacion': row.id_confirmacion,
		'id_sede': row.id_sede,
		'fecha': row.fecha.isoformat(),
		'id_turno': row.id_turno,
		'estado': row.estado,
		'bloqueada': row.estado == 'confirmada',
		'version': row.version,
		'confirmado_por': row.confirmado_por,
		'confirmado_en': row.confirmado_en.isoformat() if row.confirmado_en else None,
		'desbloqueado_por': row.desbloqueado_por,
		'desbloqueado_en': row.desbloqueado_en.isoformat() if row.desbloqueado_en else None,
		'motivo': row.motivo or '',
	}


def get_attendance_lock(id_sede, fecha, id_turno=None):
	fecha = fecha if isinstance(fecha, date) else date.fromisoformat(str(fecha))
	turno_key = normalize_turno_key(id_turno)
	candidates = ['ALL'] if turno_key == 'ALL' else [turno_key, 'ALL']
	return db.session.scalar(
		select(ConfirmacionAsistencia).where(
			ConfirmacionAsistencia.id_sede == int(id_sede),
			ConfirmacionAsistencia.fecha == fecha,
			ConfirmacionAsistencia.id_turno.in_(candidates),
			ConfirmacionAsistencia.estado == 'confirmada',
		).order_by(ConfirmacionAsistencia.id_turno.desc()).limit(1)
	)


def confirm_attendance(payload, user):
	if user.rol_nombre not in {'admin_sala', 'admin_general'} | GENERAL_ROLES:
		return jsonify(error='forbidden'), 403
	if not payload.get('fecha') or not payload.get('id_sede'):
		return jsonify(error='invalid_payload', message='Fecha y sede son obligatorias'), 400
	try:
		fecha = date.fromisoformat(str(payload['fecha']))
		id_sede = int(payload['id_sede'])
	except (TypeError, ValueError):
		return jsonify(error='invalid_payload', message='Fecha o sede inválida'), 400
	scope = assert_site(user, id_sede)
	if scope:
		return scope
	from reportes_cierre_service import period_is_closed
	if period_is_closed(id_sede, fecha):
		return jsonify(error='closed_period', message='El periodo está cerrado y bloqueado'), 409
	turno_key = normalize_turno_key(payload.get('id_turno'))
	motivo = str(payload.get('motivo') or '').strip()
	existing = db.session.scalar(select(ConfirmacionAsistencia).where(
		ConfirmacionAsistencia.id_sede == id_sede,
		ConfirmacionAsistencia.fecha == fecha,
		ConfirmacionAsistencia.id_turno == turno_key,
	))
	anterior = confirmation_json(existing) if existing else None
	if existing and existing.estado == 'confirmada':
		return jsonify(ok=True, already_confirmed=True, confirmacion=anterior)
	now = datetime.utcnow()
	if existing:
		existing.estado = 'confirmada'
		existing.version = int(existing.version or 1) + 1
		existing.confirmado_por = user.id_usuario
		existing.confirmado_en = now
		existing.motivo = motivo or existing.motivo
		row = existing
	else:
		row = ConfirmacionAsistencia(
			id_sede=id_sede,
			fecha=fecha,
			id_turno=turno_key,
			estado='confirmada',
			version=1,
			confirmado_por=user.id_usuario,
			confirmado_en=now,
			motivo=motivo or None,
		)
		db.session.add(row)
	db.session.flush()
	audit(user, 'confirmar_asistencia', 'confirmacion_asistencia', row.id_confirmacion,
	      anterior, confirmation_json(row), motivo or 'Confirmación de asistencia del día')
	db.session.commit()
	return jsonify(ok=True, confirmacion=confirmation_json(row))


def unlock_attendance(payload, user):
	if not is_general(user):
		return jsonify(
			error='forbidden_unlock_role',
			message='Solo RR. HH. o Administración General pueden desbloquear asistencias confirmadas.',
		), 403
	if not payload.get('fecha') or not payload.get('id_sede'):
		return jsonify(error='invalid_payload', message='Fecha y sede son obligatorias'), 400
	motivo = str(payload.get('motivo') or '').strip()
	if not motivo:
		return jsonify(error='reason_required', message='El motivo es obligatorio para desbloquear una asistencia confirmada.'), 400
	try:
		fecha = date.fromisoformat(str(payload['fecha']))
		id_sede = int(payload['id_sede'])
	except (TypeError, ValueError):
		return jsonify(error='invalid_payload', message='Fecha o sede inválida'), 400
	turno_key = normalize_turno_key(payload.get('id_turno'))
	row = get_attendance_lock(id_sede, fecha, turno_key)
	if not row:
		return jsonify(error='not_found', message='No hay una confirmación activa para esta fecha, sede y turno.'), 404
	anterior = confirmation_json(row)
	row.estado = 'desbloqueada'
	row.version = int(row.version or 1) + 1
	row.desbloqueado_por = user.id_usuario
	row.desbloqueado_en = datetime.utcnow()
	row.motivo = motivo
	db.session.flush()
	audit(user, 'desbloquear_asistencia', 'confirmacion_asistencia', row.id_confirmacion,
	      anterior, confirmation_json(row), motivo)
	db.session.commit()
	return jsonify(ok=True, confirmacion=confirmation_json(row))


def list_confirmations(payload, user):
	if user.rol_nombre not in {'admin_sala', 'admin_general'} | GENERAL_ROLES:
		return jsonify(error='forbidden'), 403
	try:
		fecha = date.fromisoformat(str(payload.get('fecha'))) if payload.get('fecha') else date.today()
		id_sede = int(payload['id_sede']) if payload.get('id_sede') else int(user.id_sede or 0)
	except (TypeError, ValueError):
		return jsonify(error='invalid_payload'), 400
	if not id_sede:
		return jsonify(confirmaciones=[], bloqueada=False, puede_desbloquear=is_general(user))
	scope = assert_site(user, id_sede)
	if scope:
		return scope
	rows = db.session.scalars(select(ConfirmacionAsistencia).where(
		ConfirmacionAsistencia.id_sede == id_sede,
		ConfirmacionAsistencia.fecha == fecha,
	)).all()
	lock = get_attendance_lock(id_sede, fecha, payload.get('id_turno'))
	return jsonify(
		fecha=fecha.isoformat(),
		id_sede=id_sede,
		id_turno=normalize_turno_key(payload.get('id_turno')),
		bloqueada=bool(lock),
		confirmacion=confirmation_json(lock),
		confirmaciones=[confirmation_json(r) for r in rows],
		puede_desbloquear=is_general(user),
	)


def attendance_roster(fecha, id_sede, data=None):
	"""Public roster for this site/day, with approved support only."""
	from personal_service import agenda_document, worker_ficha
	from database import SolicitudLaboral, Sede
	if data is None:
		_, data = agenda_document()
	day = fecha.isoformat()
	roster = []
	for worker in data.get('trabajadores', []):
		if worker.get('estado', 'activo') != 'activo':
			continue
		assignment = dict(worker)
		for change in sorted(data.get('historial', []), key=lambda c: c.get('fecha', '')):
			if str(change.get('trabajadorId')) == str(worker['id']) and change.get('tipo') == 'cambio_permanente' and change.get('fecha', '') <= day:
				assignment.update(change.get('datoNuevo') or {})
		origin = assignment.get('sedeId')
		destination = origin
		shift = assignment.get('turnoId')
		ficha = worker_ficha(worker)
		plan = next((p for p in data.get('planificacionDias', []) if str(p.get('trabajadorId')) == str(worker['id']) and p.get('fecha') == day), {})
		if plan.get('estado') == 'apoyo' and str(plan.get('estadoAprobacion', '')).lower() == 'aprobado':
			destination, shift = plan.get('sedeDestinoId'), plan.get('turnoId') or shift
		if ficha:
			support = SolicitudLaboral.query.filter_by(tipo='apoyo', estado='Aprobada', id_ficha_solicitante=ficha.id_ficha).filter(SolicitudLaboral.fecha_inicio <= fecha, SolicitudLaboral.fecha_fin >= fecha).first()
			if support:
				destination = support.id_sede_destino
		if str(destination) != str(id_sede):
			continue
		origin_site = db.session.get(Sede, origin) if origin else None
		roster.append({'trabajadorId': worker['id'], 'id_ficha': ficha.id_ficha if ficha else None,
			'dni': worker.get('dni', ''), 'nombre': worker.get('nombre', ''), 'apellido': worker.get('apellido', ''),
			'subareaId': worker.get('subareaId'), 'cargos': worker.get('cargos', []),
			'sedeId': destination, 'sedeOrigenId': origin, 'sedeOrigen': origin_site.nombre_sede if origin_site else '',
			'turnoId': shift, 'es_apoyo': str(destination) != str(origin), 'diaDescanso': assignment.get('diaDescanso'), 'estado': worker.get('estado', 'activo')})
	return roster


def post_manual(payload, user):
	if user.rol_nombre not in {'admin_sala', 'admin_general'} | GENERAL_ROLES:
		return jsonify(error='forbidden'), 403
	required = ('fecha', 'tipo', 'marca_timestamp', 'id_sede')
	if any(key not in payload for key in required):
		return jsonify(error='invalid_payload', message='Faltan campos de marcacion'), 400
	try:
		fecha = date.fromisoformat(str(payload['fecha']))
		marca = datetime.fromisoformat(str(payload['marca_timestamp']))
		id_sede = int(payload['id_sede'])
		tramo = int(payload.get('id_tramo') or 1)
		if tramo < 1 or (not payload.get('trabajadorId') and not payload.get('id_ficha')):
			raise ValueError
	except (ValueError, TypeError):
		return jsonify(error='invalid_payload', message='Fecha o timestamp invalido'), 400
	from reportes_cierre_service import period_is_closed
	if period_is_closed(id_sede, fecha):
		return jsonify(error='closed_period', message='El periodo esta cerrado y bloqueado'), 409
	scope = assert_site(user, id_sede)
	if scope:
		return scope
	roster = attendance_roster(fecha, id_sede)
	member = None
	if payload.get('trabajadorId'):
		member = next((w for w in roster if str(w['trabajadorId']) == str(payload['trabajadorId'])), None)
		if not member:
			return jsonify(error='forbidden_scope', message='El trabajador no está asignado a esta sede en esa fecha o su apoyo no está aprobado.'), 403
		from personal_service import agenda_document, worker_ficha
		_, data = agenda_document()
		worker = next(w for w in data['trabajadores'] if str(w['id']) == str(payload['trabajadorId']))
		try:
			ficha = worker_ficha(worker, create=True)
		except ValueError as exc:
			return jsonify(error='invalid_worker', message=str(exc)), 400
	else:
		try:
			ficha = db.session.get(FichaTrabajador, int(payload['id_ficha']))
		except (TypeError, ValueError):
			return jsonify(error='invalid_worker', message='Ficha inválida.'), 400
		member = next((w for w in roster if w['id_ficha'] == (ficha.id_ficha if ficha else None)), None)
		if not ficha or (ficha.id_sede != id_sede and not member):
			return jsonify(error='forbidden_scope', message='Sin asignación o apoyo aprobado en esta sede y fecha.'), 403
	if payload['tipo'] not in {'entrada', 'refrigerio_salida', 'refrigerio_retorno', 'salida'}:
		return jsonify(error='invalid_payload'), 400

	id_sede_destino = id_sede
	es_apoyo = bool(member and member['es_apoyo'])
	if es_apoyo:
		scope_destino = assert_site(user, id_sede_destino)
		if scope_destino:
			return scope_destino
	turno_key = normalize_turno_key(member['turnoId'] if member else ficha.id_turno)
	lock = get_attendance_lock(id_sede, fecha, turno_key) or (
		get_attendance_lock(id_sede_destino, fecha, turno_key) if id_sede_destino != id_sede else None
	)
	motivo = str(payload.get('motivo') or '').strip()
	if lock:
		if not is_general(user):
			return jsonify(
				error='attendance_confirmed_locked',
				message='La asistencia está confirmada y bloqueada. Solo RR. HH. o Admin General pueden editarla.',
			), 403
		if not motivo:
			return jsonify(
				error='reason_required',
				message='Debes indicar un motivo para registrar o editar una asistencia confirmada.',
			), 400
		lock.version = int(lock.version or 1) + 1
		lock.motivo = motivo
	tramo = int(payload.get('id_tramo') or 1)
	es_doblete = bool(payload.get('es_doblete'))
	existing = db.session.scalar(select(MarcacionAsistencia).where(
		MarcacionAsistencia.id_ficha == ficha.id_ficha,
		MarcacionAsistencia.fecha == fecha,
		MarcacionAsistencia.tipo == payload['tipo'],
		MarcacionAsistencia.id_tramo == tramo,
	))
	if existing:
		return jsonify(error='duplicate_mark', message='Marcacion duplicada'), 409

	row = MarcacionAsistencia(
		id_ficha=ficha.id_ficha,
		id_sede=id_sede,
		id_sede_destino=id_sede_destino,
		id_tramo=tramo,
		es_doblete=es_doblete,
		es_apoyo=es_apoyo,
		fecha=fecha,
		tipo=payload['tipo'],
		marca_timestamp=marca,
		origen='manual',
		codigo_externo=str(payload.get('codigo_externo') or uuid.uuid4().hex),
		timestamp_dispositivo=marca,
		creado_por=user.id_usuario,
	)
	db.session.add(row)
	db.session.flush()
	audit(user, 'editar_asistencia_confirmada' if lock else 'crear_marcacion_manual', 'marcacion_asistencia', row.id_marcacion,
	      {'confirmacion_version': lock.version - 1} if lock else None, {
		      'origen': row.origen,
		      'tipo': row.tipo,
		      'fecha': row.fecha.isoformat(),
		      'id_sede_destino': row.id_sede_destino,
		      'id_tramo': row.id_tramo,
		      'es_doblete': row.es_doblete,
		      'es_apoyo': row.es_apoyo,
		      'confirmacion_version': lock.version if lock else None,
	      }, motivo or payload.get('motivo'))
	db.session.commit()
	tramos = db.session.scalars(select(MarcacionAsistencia).where(
		MarcacionAsistencia.id_ficha == ficha.id_ficha,
		MarcacionAsistencia.fecha == fecha,
	)).all()
	return jsonify(ok=True, marcacion={
		'id_marcacion': row.id_marcacion,
		'origen': row.origen,
		'codigo_externo': row.codigo_externo,
		'id_dispositivo': row.id_dispositivo,
		'timestamp_dispositivo': row.timestamp_dispositivo.isoformat(),
		'id_sede_destino': row.id_sede_destino,
		'id_tramo': row.id_tramo,
		'es_doblete': row.es_doblete,
		'es_apoyo': row.es_apoyo,
	}, alertas=attendance_alerts(id_sede_destino, fecha, ficha, tramos))


def list_attendance(payload, user):
	if user.rol_nombre not in {'admin_sala', 'admin_general'} | GENERAL_ROLES:
		return jsonify(error='forbidden'), 403
	try:
		fecha = date.fromisoformat(str(payload.get('fecha'))) if payload.get('fecha') else date.today()
		id_sede = int(payload['id_sede']) if payload.get('id_sede') else user.id_sede
	except (ValueError, TypeError):
		return jsonify(error='invalid_payload', message='Fecha o sede inválida.'), 400
	scope = assert_site(user, id_sede)
	if scope:
		return scope
	query = db.session.scalars(select(MarcacionAsistencia).where(
		MarcacionAsistencia.fecha == fecha,
		(MarcacionAsistencia.id_sede == id_sede) | (MarcacionAsistencia.id_sede_destino == id_sede),
	).order_by(MarcacionAsistencia.id_ficha, MarcacionAsistencia.id_tramo, MarcacionAsistencia.marca_timestamp)).all()
	by_ficha = {}
	for row in query:
		by_ficha.setdefault(row.id_ficha, []).append(row)
	result = []
	for ficha_id, tramos in by_ficha.items():
		ficha = db.session.get(FichaTrabajador, ficha_id)
		entrada = next((r for r in tramos if r.tipo == 'entrada'), None)
		salida = next((r for r in reversed(tramos) if r.tipo == 'salida'), None)
		refrigerio_salida = next((r for r in tramos if r.tipo == 'refrigerio_salida'), None)
		refrigerio_retorno = next((r for r in tramos if r.tipo == 'refrigerio_retorno'), None)
		programmed = HoraPlanificadaDefaults(ficha_id, fecha)
		calculation = calculate_hours(
			fecha, id_sede,
			programmed.entry, programmed.exit,
			entrada.marca_timestamp.strftime('%H:%M') if entrada else None,
			salida.marca_timestamp.strftime('%H:%M') if salida else None,
			refrigerio_salida.marca_timestamp.strftime('%H:%M') if refrigerio_salida else None,
			refrigerio_retorno.marca_timestamp.strftime('%H:%M') if refrigerio_retorno else None,
		)
		row_lock = get_attendance_lock(id_sede, fecha, ficha.id_turno if ficha else None)
		result.append({
			'id_ficha': ficha_id,
			'dni': ficha.dni if ficha else '',
			'nombres': ficha.nombres if ficha else '',
			'apellidos': ficha.apellidos if ficha else '',
			'id_turno': ficha.id_turno if ficha else None,
			'id_subarea': ficha.id_subarea if ficha else None,
			'bloqueada': bool(row_lock),
			'tipos': [{
				'id_marcacion': r.id_marcacion,
				'tipo': r.tipo,
				'timestamp': r.marca_timestamp.isoformat(),
				'origen': r.origen,
				'id_dispositivo': r.id_dispositivo,
				'codigo_externo': r.codigo_externo,
				'timestamp_dispositivo': r.timestamp_dispositivo.isoformat() if r.timestamp_dispositivo else None,
				'id_sede_destino': r.id_sede_destino,
				'id_tramo': r.id_tramo,
				'es_doblete': r.es_doblete,
				'es_apoyo': r.es_apoyo,
			} for r in tramos],
			'calculo': calculation,
			'alertas': attendance_alerts(id_sede, fecha, ficha, tramos),
		})
	day_lock = get_attendance_lock(id_sede, fecha, payload.get('id_turno'))
	return jsonify(
		fecha=fecha.isoformat(),
		id_sede=id_sede,
		bloqueada=bool(day_lock),
		confirmacion=confirmation_json(day_lock),
		asistencia=result,
		plantilla=attendance_roster(fecha, id_sede),
	)


class HoraPlanificadaDefaults:
	def __init__(self, ficha_id, fecha):
		row = db.session.scalar(select(HorarioPlanificado).where(
			HorarioPlanificado.id_ficha == ficha_id,
			HorarioPlanificado.fecha == fecha,
		))
		if row:
			self.entry = row.hora_entrada
			self.exit = row.hora_salida
		else:
			self.entry = '12:00'
			self.exit = '20:45'


def incident_types():
	return sorted(INCIDENT_TYPES)


def create_incident(payload, file_storage, user, private_root):
	if user.rol_nombre not in {'admin_sala', 'admin_general'} | GENERAL_ROLES:
		return jsonify(error='forbidden'), 403
	required = ('id_ficha', 'fecha', 'tipo', 'responsable', 'estado')
	if any(key not in payload for key in required):
		return jsonify(error='invalid_payload'), 400
	if payload['tipo'] not in INCIDENT_TYPES:
		return jsonify(error='invalid_payload', message='Tipo de incidencia invalido'), 400
	try:
		fecha = date.fromisoformat(str(payload['fecha']))
	except ValueError:
		return jsonify(error='invalid_payload', message='Fecha invalida'), 400
	ficha = db.session.get(FichaTrabajador, int(payload['id_ficha']))
	if not ficha:
		return jsonify(error='not_found'), 404
	scope = assert_site(user, ficha.id_sede)
	if scope:
		return scope
	sensitive = payload['tipo'] in {'Descanso médico'}
	name = None
	path = None
	mime = None
	size = None
	if file_storage:
		name = (file_storage.filename or '').lower()
		mime = (file_storage.mimetype or '').lower()
		extension = os.path.splitext(name)[1]
		file_storage.stream.seek(0, os.SEEK_END)
		size = file_storage.stream.tell()
		file_storage.stream.seek(0)
		if mime not in ALLOWED_MIMES or extension not in {'.pdf', '.jpg', '.jpeg', '.png'}:
			return jsonify(error='invalid_file', message='Solo PDF, JPG o PNG'), 400
		if size > MAX_BYTES:
			return jsonify(error='invalid_file', message='El archivo excede 5 MB'), 400
		os.makedirs(private_root, exist_ok=True)
		safe_name = uuid.uuid4().hex + extension
		path = os.path.join(private_root, safe_name)
		file_storage.save(path)
	row = IncidenciaLaboral(
		id_ficha=ficha.id_ficha,
		id_sede=ficha.id_sede,
		fecha=fecha,
		tipo=payload['tipo'],
		motivo=str(payload.get('motivo') or '').strip(),
		responsable=str(payload['responsable']).strip(),
		estado=str(payload['estado']).strip() or 'pendiente',
		es_sensible=sensitive,
		nombre_archivo=os.path.basename(file_storage.filename) if file_storage else None,
		ruta_privada=path,
		mime=mime,
		tamano_bytes=size,
		creado_por=user.id_usuario,
	)
	db.session.add(row)
	db.session.flush()
	audit(user, 'crear_incidencia_laboral', 'incidencia_laboral', row.id_incidencia,
	      None, {'tipo': row.tipo, 'estado': row.estado, 'es_sensible': row.es_sensible},
	      payload.get('motivo'))
	db.session.commit()
	return jsonify(ok=True, id_incidencia=row.id_incidencia,
	               adjunto=bool(row.ruta_privada), es_sensible=row.es_sensible)


def list_incidents(payload, user):
	if user.rol_nombre not in {'admin_sala', 'admin_general'} | GENERAL_ROLES:
		return jsonify(error='forbidden'), 403
	query = IncidenciaLaboral.query
	if user.rol_nombre == 'admin_sala':
		query = query.filter_by(id_sede=user.id_sede)
	rows = query.order_by(IncidenciaLaboral.fecha.desc()).all()
	result = []
	for row in rows:
		if row.es_sensible and not is_general(user):
			result.append({
				'id_incidencia': row.id_incidencia,
				'id_ficha': row.id_ficha,
				'fecha': row.fecha.isoformat(),
				'tipo': row.tipo,
				'estado': row.estado,
				'adjunto_oculto': bool(row.ruta_privada),
			})
		else:
			result.append({
				'id_incidencia': row.id_incidencia,
				'id_ficha': row.id_ficha,
				'fecha': row.fecha.isoformat(),
				'tipo': row.tipo,
				'motivo': row.motivo,
				'responsable': row.responsable,
				'estado': row.estado,
				'nombre_archivo': row.nombre_archivo,
				'es_sensible': row.es_sensible,
			})
	return jsonify(incidencias=result)


def serve_incident(id_incidencia, user):
	row = db.session.get(IncidenciaLaboral, int(id_incidencia))
	if not row:
		return jsonify(error='not_found'), 404
	if not is_general(user):
		if user.rol_nombre != 'admin_sala' or row.id_sede != user.id_sede:
			return jsonify(error='forbidden_scope'), 403
		if row.es_sensible:
			return jsonify(error='sensitive_attachment_forbidden'), 403
	if not row.ruta_privada or not os.path.isfile(row.ruta_privada):
		return jsonify(error='file_not_found'), 404
	return send_file(row.ruta_privada, mimetype=row.mime, as_attachment=False,
	                 download_name=row.nombre_archivo)
